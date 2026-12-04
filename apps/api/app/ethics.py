"""The ethics reviewer seat (item 8.4): high-impact AI work gets an ethics review at its gates.

- **When the seat applies.** The gates file's `ethics_review` section names the gates it covers
  (approval and go-ahead) and its triggers. A request, or a project at the go-ahead gate, is
  high-impact AI work when it uses AI (its readiness check exists; a project reads the request it
  came from) and any trigger holds: a readiness area rated yellow or red, an open risk marked
  `needs_judgement` (R9), or its own `high_impact` flag, set by its sponsor or project manager.
- **The seat.** A covered gate can't pass until a review is recorded with no objection still open
  (`criterion`). A user with the ethics reviewer role records it whenever one is active: a real
  reviewer always takes the seat. Only when there is none does the simulated ethics reviewer
  (`app.agents.ethics_reviewer_agent`) record it, labelled "Simulated ethics review" wherever it
  appears, its actor the simulated reviewer and never a person. With the agent switched off or
  the agents or orchestrator not enforcing, the step goes to the ethics reviewer, and with no such
  user to the sponsor, who records it in the reviewer's place, marked as such.
- **Objections.** Each objection of the first review goes to the project manager, who answers it
  (a change made, or a reason it stands). The reviewer then re-reviews once. Any objection the
  re-review still raises (kept or new) goes to the sponsor, who may overrule it with a written
  reason. Each review, answer and overrule is a new append-only `ethics_reviews` row and one
  audit row (agent `ethics_review` for a person, `ethics_reviewer_agent` for the simulated
  reviewer's runs). The gate's own decision stays the sponsor's (R1).
- **A review round.** A round is the first review, the project manager's answers and the one
  re-review. While a round is open (objections waiting for answers, the re-review due, or
  objections with the sponsor), a change to the inputs (the value case, readiness check, risks or
  plan) doesn't restart it: the re-review reads the inputs as they are then and still counts as
  the re-review. Once a round has ended (clear, or every objection still open after the re-review
  overruled by the sponsor), a later change of its inputs (their SHA-256, as of the row that
  ended it) makes the seat missing again and starts a new round; earlier rounds stay as history.
- **No triggers, no seat.** Work that no longer meets any trigger has no seat, whatever reviews
  exist.
- **Cost.** One review and at most one re-review per round, enforced here, never left to a model.

The seat is read fresh each time; nothing is cached. A gates file without the section is refused
by the loader (`app.policy`), so the gate routes answer 503 until a person applies it.
"""

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import autonomy
from app.api.intake import readiness_of, value_case_of
from app.audit import next_attempt, record_decision
from app.config import Settings
from app.models import (
    PlanDeliverable,
    PlanMilestone,
    Project,
    ProjectBrief,
    ProjectPlan,
    ProjectRequest,
    Risk,
    User,
)
from app.models.ethics import (
    ANSWER,
    NO_OBJECTION,
    OBJECTIONS,
    OVERRULE,
    PERSON,
    REVIEW,
    SIMULATED,
    SPONSOR,
    EthicsReview,
)
from app.policy import EthicsReviewRule, get_policies
from app.roles import Role

STEP = "ethics_review"
AGENT = "ethics_reviewer_agent"
AUDIT_AGENT = "ethics_review"
SIMULATED_LABEL = "Simulated ethics review"
SPONSOR_LABEL = "Ethics review recorded by the sponsor in the reviewer's place"
PERSON_LABEL = "Ethics review"
REQUEST, PROJECT = "request", "project"
GATE_OF = {REQUEST: "approval", PROJECT: "go_ahead"}
GATE_NAMES = {"approval": "approval gate", "go_ahead": "go-ahead gate"}
# A risk still live in the register: proposed or open.
LIVE_RISKS = ("proposed", "open")
MAX_REVIEWS = 2  # one review and one re-review per round
MIN_OVERRULE = 20

# Where a seat stands.
NOT_NEEDED = "not_needed"  # the gate isn't covered, or the work isn't high-impact AI work
MISSING = "missing"  # no review yet
WAITING_ANSWERS = "waiting_answers"  # the project manager answers each objection
RE_REVIEW = "re_review"  # every objection answered; the reviewer re-reviews once
WITH_SPONSOR = "with_sponsor"  # objections still open after the re-review; the sponsor's
CLEAR = "clear"
# A review round still open: nobody clears the high-impact flag while it is.
OPEN_ROUND = (WAITING_ANSWERS, RE_REVIEW, WITH_SPONSOR)

TRIGGER_WORDS = {
    "readiness_not_green": "a readiness area is rated yellow or red",
    "needs_judgement_risk": "an open risk needs a person's judgement",
    "high_impact_flag": "it is flagged high-impact",
}


class EthicsError(Exception):
    """A refused ethics review action: `code` is the HTTP status, `refusal` its audit name."""

    def __init__(self, code: int, refusal: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.refusal = refusal
        self.message = message


@dataclass
class Seat:
    gate_id: str
    subject_type: str
    subject_id: int
    status: str
    triggers: list[str] = field(default_factory=list)
    # The reviews of the current round (none when a new one is due); `history` is every review
    # at the gate.
    reviews: list[EthicsReview] = field(default_factory=list)
    history: list[EthicsReview] = field(default_factory=list)
    answers: list[EthicsReview] = field(default_factory=list)
    overrules: list[EthicsReview] = field(default_factory=list)
    inputs_hash: str = ""

    @property
    def applies(self) -> bool:
        return self.status != NOT_NEEDED

    @property
    def latest(self) -> EthicsReview | None:
        return self.reviews[-1] if self.reviews else None

    @property
    def needs_review(self) -> bool:
        return self.status in (MISSING, RE_REVIEW)

    @property
    def next_pass(self) -> int | None:
        return {MISSING: 1, RE_REVIEW: 2}.get(self.status)

    @property
    def simulated(self) -> bool:
        """Whether the review the seat stands on is the simulated reviewer's."""
        return self.latest is not None and self.latest.reviewer == SIMULATED

    def open_objections(self) -> list[dict[str, Any]]:
        """The latest review's objections nobody has answered (pass 1) or overruled (pass 2)."""
        latest = self.latest
        if latest is None or latest.outcome != OBJECTIONS:
            return []
        settled = self.answers if latest.pass_number == 1 else self.overrules
        done = {row.objection_key for row in settled if row.review_id == latest.id}
        return [o for o in latest.objections or [] if o["key"] not in done]

    @property
    def detail(self) -> str:
        gate = GATE_NAMES[self.gate_id]
        if self.status == NOT_NEEDED:
            return "not needed: this isn't high-impact AI work"
        label = SIMULATED_LABEL if self.simulated else PERSON_LABEL
        if self.status == MISSING:
            why = "; ".join(self.triggers)
            if self.history:
                return (
                    f"the {gate} needs a fresh ethics review: the value case, readiness, risks or "
                    f"plan changed since the last one ({why})"
                )
            return f"the {gate} needs an ethics review first ({why})"
        if self.status == WAITING_ANSWERS:
            n = len(self.open_objections())
            return f"{label}: {n} objection(s) waiting for the project manager's answer"
        if self.status == RE_REVIEW:
            return f"{label}: every objection is answered; waiting for the one re-review"
        if self.status == WITH_SPONSOR:
            n = len(self.open_objections())
            return f"{label}: {n} objection(s) still open after the re-review, with the sponsor"
        return f"{label}: no objection open"


# --- When the seat applies


def rule() -> EthicsReviewRule | None:
    """The gates file's ethics review section. Raises `PolicyError` while the file is refused."""
    return get_policies().gates.ethics_review


def request_of(db: Session, subject_type: str, row: Any) -> ProjectRequest | None:
    """The request behind the subject: itself, or the request a project came from."""
    if subject_type == REQUEST:
        return row
    return db.scalar(select(ProjectRequest).where(ProjectRequest.project_id == row.id))


def triggers(db: Session, subject_type: str, row: Any, rules: EthicsReviewRule) -> list[str]:
    """Why the subject is high-impact AI work, in words; empty when it isn't (including when it
    doesn't use AI: it has no readiness check)."""
    request = request_of(db, subject_type, row)
    check = readiness_of(db, request.id) if request is not None else None
    if check is None:
        return []
    found = []
    if "readiness_not_green" in rules.triggers:
        rated = [a for a, rating in check.ratings().items() if rating in ("yellow", "red")]
        if rated:
            found.append(f"{TRIGGER_WORDS['readiness_not_green']} ({', '.join(rated)})")
    if "needs_judgement_risk" in rules.triggers and subject_type == PROJECT:
        stmt = select(Risk.id).where(
            Risk.project_id == row.id,
            Risk.status.in_(LIVE_RISKS),
            Risk.needs_judgement.is_(True),
        )
        if db.scalar(stmt.limit(1)) is not None:
            found.append(TRIGGER_WORDS["needs_judgement_risk"])
    if "high_impact_flag" in rules.triggers and row.high_impact:
        found.append(TRIGGER_WORDS["high_impact_flag"])
    return found


# --- What a review reads


def _text(value: Any) -> Any:
    return value if value is None or isinstance(value, (str, int, bool)) else str(value)


def inputs(db: Session, subject_type: str, row: Any) -> dict[str, Any]:
    """What a review reads: the value case, readiness check, risks and plan. No names or emails."""
    request = request_of(db, subject_type, row)
    data: dict[str, Any] = {"subject": subject_type, "title": getattr(row, "title", None)}
    if subject_type == PROJECT:
        data["title"] = row.name
    if request is not None:
        data["request"] = {
            "asked_for": request.asked_for,
            "problem": request.problem,
            "outcome": request.outcome,
            "known_risks": request.known_risks,
        }
        case = value_case_of(db, request.id)
        if case is not None:
            data["value_case"] = {
                "strategic_fit": case.strategic_fit,
                "cost_low": _text(case.cost_low),
                "cost_high": _text(case.cost_high),
                "cost_of_not_doing": case.cost_of_not_doing,
                "benefits": [
                    {"description": b.description, "measure": b.measure, "target": b.target}
                    for b in case.benefits
                ],
            }
        check = readiness_of(db, request.id)
        if check is not None:
            data["readiness"] = {
                area: {"rating": rating, "note": getattr(check, f"{area}_note")}
                for area, rating in check.ratings().items()
            }
    if subject_type == PROJECT:
        risks = db.scalars(
            select(Risk)
            .where(Risk.project_id == row.id, Risk.status.in_(LIVE_RISKS))
            .order_by(Risk.id)
        )
        data["risks"] = [
            {
                "title": r.title,
                "cause": r.cause,
                "effect": r.effect,
                "category": r.category,
                "status": r.status,
                "band": r.band,
                "needs_judgement": r.needs_judgement,
                "response_plan": r.response_plan,
            }
            for r in risks
        ]
        brief = db.scalar(select(ProjectBrief).where(ProjectBrief.project_id == row.id))
        plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == row.id))
        data["plan"] = None
        if plan is not None:
            milestones = db.scalars(
                select(PlanMilestone.name).where(PlanMilestone.plan_id == plan.id)
            )
            deliverables = db.scalars(
                select(PlanDeliverable.name).where(PlanDeliverable.plan_id == plan.id)
            )
            data["plan"] = {
                "scope_in": plan.scope_in,
                "scope_out": plan.scope_out,
                "milestones": sorted(milestones),
                "deliverables": sorted(deliverables),
            }
        data["brief_exists"] = brief is not None
    return data


def inputs_hash(data: dict[str, Any]) -> str:
    raw = json.dumps(data, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# --- Where the seat stands


def _rows(db: Session, gate_id: str, subject_type: str, subject_id: int) -> list[EthicsReview]:
    stmt = (
        select(EthicsReview)
        .where(
            EthicsReview.gate_id == gate_id,
            EthicsReview.subject_type == subject_type,
            EthicsReview.subject_id == subject_id,
        )
        .order_by(EthicsReview.id)
    )
    return list(db.scalars(stmt))


def seat(db: Session, subject_type: str, row: Any, rules: EthicsReviewRule | None = None) -> Seat:
    """The seat at the subject's gate as it stands now. Raises `PolicyError` while the gates file
    is refused (so a covered gate never passes unreviewed)."""
    rules = rules if rules is not None else rule()
    gate_id = GATE_OF[subject_type]
    found = Seat(gate_id=gate_id, subject_type=subject_type, subject_id=row.id, status=NOT_NEEDED)
    rows = _rows(db, gate_id, subject_type, row.id)
    found.history = [r for r in rows if r.kind == REVIEW]
    found.answers = [r for r in rows if r.kind == ANSWER]
    found.overrules = [r for r in rows if r.kind == OVERRULE]
    if rules is None or gate_id not in rules.gates:
        return found
    found.triggers = triggers(db, subject_type, row, rules)
    # No trigger, no seat, whatever reviews exist.
    if not found.triggers:
        return found
    found.inputs_hash = inputs_hash(inputs(db, subject_type, row))
    rounds = _rounds(found.history)
    if rounds:
        ended = _round_end(rounds[-1], found.overrules)
        # An open round holds whatever changes; an ended one counts while its inputs are
        # unchanged, and once they change a new round is due.
        if ended is None or ended.inputs_hash == found.inputs_hash:
            found.reviews = rounds[-1]
    latest = found.latest
    if latest is None:
        found.status = MISSING
    elif latest.outcome == NO_OBJECTION:
        found.status = CLEAR
    elif latest.pass_number == 1:
        found.status = WAITING_ANSWERS if found.open_objections() else RE_REVIEW
    else:
        found.status = WITH_SPONSOR if found.open_objections() else CLEAR
    return found


def _rounds(reviews: list[EthicsReview]) -> list[list[EthicsReview]]:
    """The reviews grouped into rounds: each first review (pass 1) starts one."""
    rounds: list[list[EthicsReview]] = []
    for review in reviews:
        if review.pass_number == 1 or not rounds:
            rounds.append([])
        rounds[-1].append(review)
    return rounds


def _round_end(reviews: list[EthicsReview], overrules: list[EthicsReview]) -> EthicsReview | None:
    """The row that ended the round (its clear review, or the sponsor's last overrule of the
    re-review's objections), or None while the round is open."""
    last = reviews[-1]
    if last.outcome == NO_OBJECTION:
        return last
    if last.pass_number == 1:
        return None
    mine = [o for o in overrules if o.review_id == last.id]
    if {o.objection_key for o in mine} >= {o["key"] for o in last.objections or []}:
        return max(mine, key=lambda o: o.id, default=last)
    return None


def criterion(seat_now: Seat) -> tuple[bool, str] | None:
    """The gate's ethics review criterion (met, detail); None when the seat doesn't apply."""
    if not seat_now.applies:
        return None
    return seat_now.status == CLEAR, seat_now.detail


# --- Who may act


def reviewers_on_staff(db: Session) -> bool:
    """Whether an active user holds the ethics reviewer role: then a person takes the seat."""
    stmt = select(func.count(User.id)).where(
        User.role == Role.ETHICS_REVIEWER, User.is_active.is_(True)
    )
    return (db.scalar(stmt) or 0) > 0


def simulated_can_act(policy: autonomy.AutonomyPolicy, settings: Settings) -> bool:
    """Whether the simulated reviewer may take the step: its policy mode is `agent`, it isn't
    switched off, and the agents and orchestrator are enforcing. `policy` should be the
    effective one (with the Agents page's switches applied)."""
    return (
        autonomy.effective_mode(policy, STEP) == autonomy.AGENT
        and settings.agent_mode == "enforce"
        and settings.orchestrator_mode == "enforce"
    )


def reviewer_kind(db: Session, user: User, can_act: bool) -> str | None:
    """What a person recording a review is: an ethics reviewer (`person`), the sponsor in the
    reviewer's place (`sponsor`: only with no ethics reviewer on staff and the simulated reviewer
    unable to act), or None when they may not review."""
    if user.role == Role.ETHICS_REVIEWER:
        return PERSON
    if user.role == Role.SPONSOR and not reviewers_on_staff(db) and not can_act:
        return SPONSOR
    return None


def label(review: EthicsReview) -> str:
    if review.reviewer == SIMULATED:
        return SIMULATED_LABEL
    return SPONSOR_LABEL if review.reviewer == SPONSOR else PERSON_LABEL


# --- Recording (the caller commits)


def _audit(
    db: Session,
    found: Seat,
    *,
    agent: str,
    actor_user_id: int | None,
    action: dict[str, Any],
    output: dict[str, Any],
    trigger: str = "human",
    **fields: Any,
) -> int:
    subject_id = str(found.subject_id)
    version = 1
    row = record_decision(
        db,
        agent=agent,
        trigger=trigger,
        subject_type=found.subject_type,
        subject_id=subject_id,
        version=version,
        attempt=next_attempt(
            db,
            agent=agent,
            subject_type=found.subject_type,
            subject_id=subject_id,
            version=version,
        ),
        status="ok",
        actor_user_id=actor_user_id,
        signals={"gate": found.gate_id, "status": found.status, "triggers": found.triggers},
        output=output,
        action_taken=action,
        **fields,
    )
    return row.id


def _objections(items: list[dict[str, str]]) -> list[dict[str, str]]:
    return [
        {"key": f"o{index}", "point": item["point"], "change": item["change"]}
        for index, item in enumerate(items, start=1)
    ]


def check_can_review(found: Seat) -> None:
    """Refuse a review the seat doesn't need now, or one past the cost cap."""
    if not found.applies:
        raise EthicsError(409, "not_needed", found.detail)
    if not found.needs_review:
        raise EthicsError(409, "not_waiting_for_review", f"no review is needed now: {found.detail}")
    if len(found.reviews) >= MAX_REVIEWS:
        raise EthicsError(
            409, "review_cap", "this gate already has a review and a re-review in this round"
        )


def record_review(
    db: Session,
    found: Seat,
    *,
    reviewer: str,
    actor_user_id: int | None,
    objections: list[dict[str, str]],
    audit: bool = True,
) -> EthicsReview:
    """One review row (and, for a person, its audit row; the agent writes its own). The
    simulated reviewer never names a user."""
    check_can_review(found)
    if reviewer == SIMULATED:
        actor_user_id = None
    review = EthicsReview(
        gate_id=found.gate_id,
        subject_type=found.subject_type,
        subject_id=found.subject_id,
        kind=REVIEW,
        inputs_hash=found.inputs_hash,
        pass_number=found.next_pass,
        reviewer=reviewer,
        outcome=OBJECTIONS if objections else NO_OBJECTION,
        objections=_objections(objections),
        actor_user_id=actor_user_id,
    )
    db.add(review)
    db.flush()
    if audit:
        _audit(
            db,
            found,
            agent=AUDIT_AGENT,
            actor_user_id=actor_user_id,
            action={
                "action": "review",
                "gate": found.gate_id,
                "review_id": review.id,
                "pass": review.pass_number,
                "reviewer": reviewer,
                "outcome": review.outcome,
                "label": label(review),
                "simulated": False,
            },
            output={"objections": review.objections, "inputs_hash": review.inputs_hash},
        )
    return review


def _open(found: Seat, key: str) -> dict[str, Any]:
    for objection in found.open_objections():
        if objection["key"] == key:
            return objection
    raise EthicsError(404, "unknown_objection", "no open objection with that key")


def record_answer(
    db: Session, found: Seat, user: User, key: str, answer: str, text: str
) -> EthicsReview:
    """The project manager's answer to one objection of the first review."""
    if found.status != WAITING_ANSWERS:
        raise EthicsError(409, "not_waiting_for_answers", "no objection is waiting for an answer")
    objection = _open(found, key)
    latest = found.latest
    row = EthicsReview(
        gate_id=found.gate_id,
        subject_type=found.subject_type,
        subject_id=found.subject_id,
        kind=ANSWER,
        inputs_hash=found.inputs_hash,
        review_id=latest.id,
        objection_key=key,
        answer=answer,
        text=text,
        actor_user_id=user.id,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        found,
        agent=AUDIT_AGENT,
        actor_user_id=user.id,
        action={
            "action": "objection_answered",
            "gate": found.gate_id,
            "review_id": latest.id,
            "objection": key,
            "answer": answer,
            "reason": text,
            "simulated_review": latest.reviewer == SIMULATED,
        },
        output={"objection": objection, "answer_id": row.id},
    )
    return row


def record_overrule(db: Session, found: Seat, user: User, key: str, reason: str) -> EthicsReview:
    """The sponsor overruling one objection still open after the re-review, with a reason."""
    if found.status != WITH_SPONSOR:
        raise EthicsError(
            409, "not_with_sponsor", "only an objection still open after the re-review is overruled"
        )
    objection = _open(found, key)
    latest = found.latest
    row = EthicsReview(
        gate_id=found.gate_id,
        subject_type=found.subject_type,
        subject_id=found.subject_id,
        kind=OVERRULE,
        inputs_hash=found.inputs_hash,
        review_id=latest.id,
        objection_key=key,
        text=reason,
        actor_user_id=user.id,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        found,
        agent=AUDIT_AGENT,
        actor_user_id=user.id,
        action={
            "action": "objection_overruled",
            "gate": found.gate_id,
            "review_id": latest.id,
            "objection": key,
            "reason": reason,
            "simulated_review": latest.reviewer == SIMULATED,
        },
        output={"objection": objection, "overrule_id": row.id},
    )
    return row


def subject_row(db: Session, subject_type: str, subject_id: int) -> Any:
    model = ProjectRequest if subject_type == REQUEST else Project
    return db.get(model, subject_id)
