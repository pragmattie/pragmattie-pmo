"""The ethics reviewer seat's routes (item 8.4), for a request (approval gate) and a project
(go-ahead gate). The rules are in `app.ethics`; the gate routes refuse a pass while the seat
isn't clear (`app.api.gates`).

- `GET /requests/{id}/ethics-review` and `/projects/{id}/ethics-review` (`project:read`): the
  seat, each review labelled ("Simulated ethics review" for the simulated reviewer's) with its
  objections, answers and overrules.
- `POST .../ethics-review` (`gate:decide`): a person's review. An active ethics reviewer always
  may; the sponsor only in the reviewer's place, when there is no ethics reviewer and the
  simulated reviewer can't act (switched off, or the agents or orchestrator not enforcing), and
  then only the project's own sponsor (`sponsor_user_id`) for a project; a request names no
  sponsor, so any sponsor may there, never on a request they raised. The simulated reviewer has no
  route: the orchestrator runs it.
- `POST .../ethics-review/objections/{key}/answer` (`project:write`): the project manager's answer
  to an objection of the first review (the project's own project manager, for a project; the
  project manager who raised it, for a request).
- `POST .../ethics-review/objections/{key}/overrule` (`gate:decide`): the sponsor overrules an
  objection still open after the re-review, with a reason of at least 20 characters (only the
  project's own sponsor, for a project; any sponsor for a request, never on one they raised).
- `PUT /requests/{id}/high-impact` and `/projects/{id}/high-impact` (`high_impact:flag`, held by
  sponsors and project managers only, item 9.6): the `high_impact` flag, while the subject is
  still before its gate. A sponsor or project manager sets it (the project's own, for a project;
  for a request, only the one who raised it). Only the sponsor clears it (the project's
  `sponsor_user_id`; for a request, its `sponsor_user_id` if it names one who is still an active
  sponsor, else any user with the sponsor role), and nobody while a review round is open
  (objections waiting for answers, the re-review due, or objections with the sponsor): 409 with
  the reason.

Each change is one `ethics_reviews` row (append-only) and one audit row; each refused attempt is
one audit row (`status: rejected`) and changes nothing. A gates file without its
`ethics_review` section is refused by the loader, so these routes answer 503 until it is applied.
"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app import agent_registry, ethics
from app import policy as policies
from app.api.intake import _commit, _names, active_sponsor
from app.audit import next_attempt, record_decision, record_refusal
from app.authz import Action, require
from app.config import get_settings
from app.db import get_db
from app.ethics import PROJECT, REQUEST, EthicsError, Seat
from app.models import Project, ProjectRequest, User
from app.models.ethics import SIMULATED, SPONSOR
from app.policy import PolicyError
from app.roles import Role
from app.schemas.ethics import (
    EthicsReviewIn,
    EthicsSeatOut,
    HighImpactIn,
    HighImpactOut,
    ObjectionAnswerIn,
    ObjectionOut,
    OverruleIn,
    ReviewOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ethics review"])

UNAVAILABLE = (
    "the ethics review isn't available yet: a person needs to apply the gates policy file with "
    "its ethics_review section"
)
NOT_FOUND = {REQUEST: "request not found", PROJECT: "project not found"}
NOT_A_REVIEWER = (
    "only an ethics reviewer records the ethics review; the sponsor does in their place only when "
    "there is no ethics reviewer and the simulated reviewer can't act"
)
NOT_THE_PM = "only the project manager answers an objection"
NOT_THE_SPONSOR = "only this project's sponsor overrules an objection"
NOT_THIS_SPONSOR = "only this project's sponsor records the ethics review in the reviewer's place"
OWN_REQUEST = "you cannot review or overrule on a request you raised"
NOT_THE_REQUESTER = "only the project manager who raised this request answers an objection"
NOT_FLAGGER = "only the sponsor or project manager sets the high-impact flag"
NOT_REQUEST_FLAGGER = "only the person who raised this request sets the high-impact flag"
NOT_CLEARER = "only the sponsor clears the high-impact flag"
NOT_REQUEST_CLEARER = "only this request's sponsor clears the high-impact flag"
ROUND_OPEN = "the high-impact flag can't be cleared while an ethics review round is open: {detail}"
FLAG_CLOSED = "the high-impact flag is set only before the gate is decided"
SIMULATED_ACTOR = "Simulated ethics reviewer"


def _rules():
    try:
        rules = ethics.rule()
    except PolicyError:
        logger.exception("gates policy failed to load")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE) from None
    if rules is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE)
    return rules


def _row(db: Session, subject_type: str, subject_id: int, *, lock: bool = False) -> Any:
    model = ProjectRequest if subject_type == REQUEST else Project
    row = db.get(model, subject_id, with_for_update=lock, populate_existing=lock)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND[subject_type])
    return row


def simulated_can_act(db: Session) -> bool:
    """Whether the simulated reviewer may act now (the Agents page's switches applied)."""
    try:
        policy = agent_registry.effective_autonomy(db, policies.get_autonomy())
    except PolicyError:
        return False
    return ethics.simulated_can_act(policy, get_settings())


def next_reviewer(db: Session, seat: Seat) -> str | None:
    if not seat.needs_review:
        return None
    if ethics.reviewers_on_staff(db):
        return Role.ETHICS_REVIEWER.value
    return SIMULATED if simulated_can_act(db) else Role.SPONSOR.value


def seat_out(db: Session, seat: Seat) -> EthicsSeatOut:
    actor_ids = {r.actor_user_id for r in [*seat.history, *seat.overrules] if r.actor_user_id}
    names = _names(db, User, actor_ids, User.display_name)
    reviews = []
    for review in seat.history:
        answers = {a.objection_key: a for a in seat.answers if a.review_id == review.id}
        overrules = {o.objection_key: o for o in seat.overrules if o.review_id == review.id}
        objections = []
        for item in review.objections or []:
            answer, overrule = answers.get(item["key"]), overrules.get(item["key"])
            state = "overruled" if overrule else ("answered" if answer else "open")
            objections.append(
                ObjectionOut(
                    **item,
                    state=state,
                    answer=answer.answer if answer else None,
                    answer_text=answer.text if answer else None,
                    overrule_reason=overrule.text if overrule else None,
                    overrule_actor_name=names.get(overrule.actor_user_id, "a person")
                    if overrule
                    else None,
                )
            )
        simulated = review.reviewer == SIMULATED
        reviews.append(
            ReviewOut(
                id=review.id,
                pass_number=review.pass_number,
                reviewer=review.reviewer,
                simulated=simulated,
                label=ethics.label(review),
                actor_user_id=review.actor_user_id,
                actor_name=SIMULATED_ACTOR
                if simulated
                else names.get(review.actor_user_id, "a person"),
                outcome=review.outcome,
                objections=objections,
                inputs_hash=review.inputs_hash,
                created_at=review.created_at,
            )
        )
    latest = seat.latest
    return EthicsSeatOut(
        gate_id=seat.gate_id,
        subject_type=seat.subject_type,
        subject_id=seat.subject_id,
        applies=seat.applies,
        status=seat.status,
        detail=seat.detail,
        triggers=seat.triggers,
        simulated=seat.simulated,
        label=ethics.label(latest) if latest is not None else None,
        reviews=reviews,
        next_reviewer=next_reviewer(db, seat),
    )


def _refuse(
    db: Session, seat: Seat, user: User, action: str, refusal: str, code: int, message: str
) -> HTTPException:
    """Record and commit a refused attempt, and give the error to raise."""
    db.rollback()
    record_refusal(
        db,
        agent=ethics.AUDIT_AGENT,
        subject_type=seat.subject_type,
        subject_id=str(seat.subject_id),
        version=1,
        actor_user_id=user.id,
        output={"status": seat.status},
        action_taken={
            "action": f"{action}_refused",
            "gate": seat.gate_id,
            "refusal": refusal,
            "actor_role": user.role,
        },
    )
    _commit(db)
    return HTTPException(code, message)


def _is_subject_sponsor(subject_type: str, row: Any, user: User) -> bool:
    """Whether the user is this subject's sponsor: for a project, the user it names as its
    sponsor (a project naming none has no sponsor who may); for a request, any user with the
    sponsor role (who didn't raise it: checked by the caller). Clearing the high-impact flag
    narrows a request to its own sponsor: `_may_clear`."""
    if user.role != Role.SPONSOR:
        return False
    return subject_type != PROJECT or row.sponsor_user_id == user.id


def _named_clearer(db: Session, subject_type: str, row: Any) -> int | None:
    """The request's named sponsor, while they are still an active sponsor (item 9.6). When the
    request names none, or they have left or changed role, None: any sponsor clears it, so a
    request is never left with nobody able to."""
    if subject_type != REQUEST:
        return None
    sponsor = active_sponsor(db, row.sponsor_user_id)
    return sponsor.id if sponsor else None


def _may_clear(db: Session, subject_type: str, row: Any, user: User) -> bool:
    """Whether the user may clear the high-impact flag: the subject's sponsor, and for a request
    that names an active sponsor (item 9.6), only that one."""
    if not _is_subject_sponsor(subject_type, row, user):
        return False
    return _named_clearer(db, subject_type, row) in (None, user.id)


def _locked_seat(db: Session, subject_type: str, subject_id: int) -> tuple[Any, Seat]:
    rules = _rules()
    db.rollback()  # end the guard's read so the lock sees the latest rows (MySQL)
    row = _row(db, subject_type, subject_id, lock=True)
    return row, ethics.seat(db, subject_type, row, rules)


def _apply(db: Session, seat: Seat, user: User, action: str, change) -> None:
    try:
        change()
    except EthicsError as exc:
        raise _refuse(db, seat, user, action, exc.refusal, exc.code, exc.message) from None
    _commit(db)


def _get(subject_type: str, subject_id: int, db: Session) -> EthicsSeatOut:
    rules = _rules()
    row = _row(db, subject_type, subject_id)
    return seat_out(db, ethics.seat(db, subject_type, row, rules))


def _review(
    subject_type: str, subject_id: int, body: EthicsReviewIn, user: User, db: Session
) -> EthicsSeatOut:
    row, seat = _locked_seat(db, subject_type, subject_id)
    kind = ethics.reviewer_kind(db, user, simulated_can_act(db))
    if kind is None:
        raise _refuse(db, seat, user, "review", "not_a_reviewer", 403, NOT_A_REVIEWER)
    if kind == SPONSOR and not _is_subject_sponsor(subject_type, row, user):
        raise _refuse(db, seat, user, "review", "not_the_sponsor", 403, NOT_THIS_SPONSOR)
    request = ethics.request_of(db, subject_type, row)
    if kind != "person" and request is not None and request.requested_by == user.id:
        raise _refuse(db, seat, user, "review", "own_submission", 403, OWN_REQUEST)
    objections = [o.model_dump() for o in body.objections]
    _apply(
        db,
        seat,
        user,
        "review",
        lambda: ethics.record_review(
            db, seat, reviewer=kind, actor_user_id=user.id, objections=objections
        ),
    )
    return _get(subject_type, subject_id, db)


def _answer(
    subject_type: str, subject_id: int, key: str, body: ObjectionAnswerIn, user: User, db: Session
) -> EthicsSeatOut:
    row, seat = _locked_seat(db, subject_type, subject_id)
    is_pm = user.role == Role.PROJECT_MANAGER
    if subject_type == REQUEST and not (is_pm and row.requested_by == user.id):
        # Only the requester's side answers on a request: the one who raised it.
        raise _refuse(db, seat, user, "answer", "not_the_requester", 403, NOT_THE_REQUESTER)
    if subject_type == PROJECT and row.pm_user_id is not None:
        is_pm = is_pm and row.pm_user_id == user.id
    if not is_pm:
        raise _refuse(db, seat, user, "answer", "not_the_project_manager", 403, NOT_THE_PM)
    _apply(
        db,
        seat,
        user,
        "answer",
        lambda: ethics.record_answer(db, seat, user, key, body.answer, body.text),
    )
    return _get(subject_type, subject_id, db)


def _overrule(
    subject_type: str, subject_id: int, key: str, body: OverruleIn, user: User, db: Session
) -> EthicsSeatOut:
    row, seat = _locked_seat(db, subject_type, subject_id)
    if not _is_subject_sponsor(subject_type, row, user):
        raise _refuse(db, seat, user, "overrule", "not_the_sponsor", 403, NOT_THE_SPONSOR)
    request = ethics.request_of(db, subject_type, row)
    if request is not None and request.requested_by == user.id:
        raise _refuse(db, seat, user, "overrule", "own_submission", 403, OWN_REQUEST)
    _apply(
        db, seat, user, "overrule", lambda: ethics.record_overrule(db, seat, user, key, body.reason)
    )
    return _get(subject_type, subject_id, db)


def _high_impact(
    subject_type: str, subject_id: int, body: HighImpactIn, user: User, db: Session
) -> HighImpactOut:
    row, seat = _locked_seat(db, subject_type, subject_id)
    flagger = user.role in (Role.SPONSOR, Role.PROJECT_MANAGER)
    if not body.high_impact:
        # Only the sponsor clears the flag: the project's own; for a request, the one it names, or
        # any sponsor when it names none or the one it names is no longer an active sponsor.
        if not _may_clear(db, subject_type, row, user):
            named = _named_clearer(db, subject_type, row) is not None
            message = NOT_REQUEST_CLEARER if named else NOT_CLEARER
            raise _refuse(db, seat, user, "high_impact", "not_the_sponsor", 403, message)
    elif subject_type == REQUEST:
        # Only the requester's side sets it on a request: the one who raised it.
        if not (flagger and row.requested_by == user.id):
            raise _refuse(
                db, seat, user, "high_impact", "not_the_requester", 403, NOT_REQUEST_FLAGGER
            )
    else:
        named = {row.sponsor_user_id, row.pm_user_id} - {None}
        if not (flagger and (not named or user.id in named)):
            raise _refuse(db, seat, user, "high_impact", "not_a_flagger", 403, NOT_FLAGGER)
    if subject_type == PROJECT:
        open_ = row.stage == "planning"
    else:
        open_ = row.status in ("draft", "submitted")
    if not open_:
        raise _refuse(db, seat, user, "high_impact", "gate_decided", 409, FLAG_CLOSED)
    if not body.high_impact and seat.status in ethics.OPEN_ROUND:
        # Clearing the flag mid-round would drop the seat, and its objections with it.
        message = ROUND_OPEN.format(detail=seat.detail)
        raise _refuse(db, seat, user, "high_impact", "round_open", 409, message)
    before = row.high_impact
    row.high_impact = body.high_impact
    db.flush()
    record_decision(
        db,
        agent=ethics.AUDIT_AGENT,
        trigger="human",
        subject_type=subject_type,
        subject_id=str(subject_id),
        version=1,
        attempt=next_attempt(
            db,
            agent=ethics.AUDIT_AGENT,
            subject_type=subject_type,
            subject_id=str(subject_id),
            version=1,
        ),
        status="ok",
        actor_user_id=user.id,
        signals={"high_impact": before},
        output={"high_impact": body.high_impact},
        action_taken={"action": "high_impact_set", "gate": seat.gate_id},
    )
    _commit(db)
    return HighImpactOut(
        subject_type=subject_type, subject_id=subject_id, high_impact=body.high_impact
    )


Reader = Annotated[User, Depends(require(Action.PROJECT_READ))]
Decider = Annotated[User, Depends(require(Action.GATE_DECIDE))]
Writer = Annotated[User, Depends(require(Action.PROJECT_WRITE))]
Flagger = Annotated[User, Depends(require(Action.HIGH_IMPACT_FLAG))]
Db = Annotated[Session, Depends(get_db)]


@router.get("/requests/{subject_id}/ethics-review", response_model=EthicsSeatOut)
def get_request_seat(subject_id: int, _user: Reader, db: Db) -> EthicsSeatOut:
    return _get(REQUEST, subject_id, db)


@router.get("/projects/{subject_id}/ethics-review", response_model=EthicsSeatOut)
def get_project_seat(subject_id: int, _user: Reader, db: Db) -> EthicsSeatOut:
    return _get(PROJECT, subject_id, db)


@router.post("/requests/{subject_id}/ethics-review", response_model=EthicsSeatOut)
def review_request(subject_id: int, body: EthicsReviewIn, user: Decider, db: Db) -> EthicsSeatOut:
    return _review(REQUEST, subject_id, body, user, db)


@router.post("/projects/{subject_id}/ethics-review", response_model=EthicsSeatOut)
def review_project(subject_id: int, body: EthicsReviewIn, user: Decider, db: Db) -> EthicsSeatOut:
    return _review(PROJECT, subject_id, body, user, db)


@router.post(
    "/requests/{subject_id}/ethics-review/objections/{key}/answer", response_model=EthicsSeatOut
)
def answer_request_objection(
    subject_id: int, key: str, body: ObjectionAnswerIn, user: Writer, db: Db
) -> EthicsSeatOut:
    return _answer(REQUEST, subject_id, key, body, user, db)


@router.post(
    "/projects/{subject_id}/ethics-review/objections/{key}/answer", response_model=EthicsSeatOut
)
def answer_project_objection(
    subject_id: int, key: str, body: ObjectionAnswerIn, user: Writer, db: Db
) -> EthicsSeatOut:
    return _answer(PROJECT, subject_id, key, body, user, db)


@router.post(
    "/requests/{subject_id}/ethics-review/objections/{key}/overrule", response_model=EthicsSeatOut
)
def overrule_request_objection(
    subject_id: int, key: str, body: OverruleIn, user: Decider, db: Db
) -> EthicsSeatOut:
    return _overrule(REQUEST, subject_id, key, body, user, db)


@router.post(
    "/projects/{subject_id}/ethics-review/objections/{key}/overrule", response_model=EthicsSeatOut
)
def overrule_project_objection(
    subject_id: int, key: str, body: OverruleIn, user: Decider, db: Db
) -> EthicsSeatOut:
    return _overrule(PROJECT, subject_id, key, body, user, db)


@router.put("/requests/{subject_id}/high-impact", response_model=HighImpactOut)
def set_request_high_impact(
    subject_id: int, body: HighImpactIn, user: Flagger, db: Db
) -> HighImpactOut:
    return _high_impact(REQUEST, subject_id, body, user, db)


@router.put("/projects/{subject_id}/high-impact", response_model=HighImpactOut)
def set_project_high_impact(
    subject_id: int, body: HighImpactIn, user: Flagger, db: Db
) -> HighImpactOut:
    return _high_impact(PROJECT, subject_id, body, user, db)
