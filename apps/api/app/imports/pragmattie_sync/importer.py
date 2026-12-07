"""The PragMattie Sync import (item 8.5): one read-only project made from v1's record.

`run` creates or refreshes the project "PragMattie Sync CRM rebuild" from the export and the
snapshot, in the caller's transaction:

- **The project**: no client (internal work), the demo sponsor user as its sponsor and the demo
  project manager as its project manager, `origin` `imported` and a fixed `import_key`. Its
  stage is the snapshot's: `closed` (status `complete`) when every milestone M0 to M7 is
  closed, otherwise `delivery`, or `planning` while nothing has started.
- **The plan**: one milestone per snapshot milestone M0 to M7, its target the milestone's due date
  (or, with none, the day it closed), reached on the day it closed; one deliverable per issue under
  it, `accepted` once the issue closed, with the close date in its description.
- **The gates**: each gate the stage has passed is recorded as passed by v1's record (a gate
  decision whose policy version is `v1-record` and with no decider: no person here decided it),
  not decided here. The go-ahead record anchors baseline 1, taken when the plan is first made,
  so later snapshots never move its dates.
- **Acceptance** (item 9.5): each deliverable v1 recorded as done gets one `accepted` answer from
  v1's record (`source` `v1_record`, no person), dated the day its issue closed, so the acceptance
  and closure views count it. It is written once and never changed.
- **Spend**: one entry per day that has implementer or reviewer runs, in USD. Each entry is the
  running total to that day (spend entries are figures to date), summed as `Decimal` and rounded to
  the cent once, so the newest entry equals the export's run costs to the cent. No person here
  entered them, so their `created_by` is empty and the delivery view shows them as v1's record.
  A day an earlier import wrote that the export no longer has gets a zero entry superseding it
  (item 9.5); then the days from the earliest dropped one are written again (or, with none after
  it, the export's last day), so the newest entry is still the export's total. Nothing is changed
  or deleted.
- **The closure report** (item 9.5): once the project is closed, one closure report from v1's
  record, written once: the figures read from the records (`app.closure.build_figures`), text on
  the milestones, deliverables, spend and gates, and `frozen_at` set. No lessons are recorded:
  v1 kept none, and the closure view says so (`app.closure.V1_LESSONS`).
- **Decisions**: each v1 decision row (risk tier, gate verdict, review, release; implementer runs
  are spend, not decisions), and each decided approval, is one `v1_governance` audit row
  keeping v1's time, actor and tier, matched by its v1 key, so it is never added twice. It names
  the project by `import_key`, so it follows the project through `--reset`.

Importing again changes nothing unless the inputs changed. `reset` deletes the project and
everything hung on it first, then makes it again; the audit rows stay (append-only) and are found
again by their v1 key. A run that changes anything adds one `v1_import` audit row saying what.
"""

import hashlib
import json
import re
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import closure
from app.audit import record_decision
from app.baselines import freeze
from app.decisions import V1_AGENT, V1_RECORD
from app.models import (
    AuditDecision,
    DeliverableAcceptance,
    GateDecision,
    PlanDeliverable,
    PlanMilestone,
    Project,
    ProjectPlan,
    ProjectSpend,
    User,
)
from app.models.audit import STATUSES as AUDIT_STATUSES
from app.models.audit import TRIGGERS
from app.models.delivery import ACCEPTED_ANSWER, ANSWER
from app.models.delivery import V1_RECORD as V1_RECORD_SOURCE
from app.models.plan import ACCEPTED, DESCRIPTION_MAX, NAME_MAX, NOT_STARTED
from app.models.portfolio import IMPORTED
from app.plans import new_plan
from app.policy import get_policies

HERE = Path(__file__).resolve().parent
EXPORT_FILE = "export.json"
SNAPSHOT_FILE = "milestones.json"
HOW_TO_MAKE = {
    EXPORT_FILE: "make it in v1 with `python -m sdlc.export_rebuild --out export.json` and copy "
    "it into this folder",
    SNAPSHOT_FILE: "make it with `python -m app.imports.pragmattie_sync.snapshot` (a person runs "
    "it, never CI)",
}

IMPORT_KEY = "pragmattie-sync-crm-rebuild"
IMPORT_AGENT = "v1_import"
NAME = "PragMattie Sync CRM rebuild"
# The demo users (app.seed): the project's manager and its sponsor. Neither decides its gates.
PM_EMAIL = "demo.project.manager@pragmattie.example"
SPONSOR_USER_EMAIL = "demo.sponsor@pragmattie.example"

MILESTONE = re.compile(r"^M([0-7])\b")
ISSUE_NAME = re.compile(r"^#(\d+) ")
SPEND_AGENTS = ("implementer", "reviewer")
# Implementer runs are spend only: the decisions are risk tier, gate verdict, review and release.
NOT_DECISIONS = ("implementer",)
CENT = Decimal("0.01")
DECISION_SUBJECT = "v1_decision"
APPROVAL_SUBJECT = "v1_approval"
# The gates each stage has passed, in order.
PASSED = {
    "planning": (),
    "delivery": ("go_ahead",),
    "closed": ("go_ahead", "acceptance", "close_out"),
}
GATE_REASON = (
    "Recorded as passed from v1's record of the PragMattie Sync rebuild, not decided here."
)
SCOPE = "The agentic rebuild of PragMattie Sync CRM: milestones M0 to M7 of {repository}."
REACHED_NOTE = "Closed in the rebuild repository."
SPEND_NOTE = "Agent run costs to date in USD from v1's record ({runs} runs this day)."
DROPPED_NOTE = "No agent run costs this day in v1's record any more: a later export dropped it."
ACCEPTANCE_NOTE = "From v1's record: accepted when the issue closed in the rebuild repository."
CLOSURE_FIGURES = (
    "milestones_reached",
    "milestones_total",
    "deliverables_accepted",
    "deliverables_in_baseline",
    "final_spend",
    "final_spend_as_of",
)


class ImportFailed(RuntimeError):
    """The inputs can't be imported; the message says why in plain words."""


# --- Reading the inputs


def _when(value: Any, what: str) -> datetime:
    """A naive UTC time from an ISO string (an offset or `Z` is converted)."""
    if not isinstance(value, str) or not value:
        raise ImportFailed(f"{what} is not a time")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ImportFailed(f"{what} is not an ISO time: {value!r}") from None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _maybe_when(value: Any, what: str) -> datetime | None:
    return None if value in (None, "") else _when(value, what)


def _cost(value: Any) -> Decimal | None:
    """A run cost, a number or a numeric string, as an exact Decimal; None when absent."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        cost = Decimal(str(value))
    except InvalidOperation:
        raise ImportFailed(f"a run cost is not a number: {value!r}") from None
    if not cost.is_finite() or cost < 0:
        raise ImportFailed(f"a run cost is not a positive number: {value!r}")
    return cost


def _text(value: Any, limit: int) -> str | None:
    return str(value)[:limit] if value not in (None, "") else None


def read_inputs(folder: Path | None = None) -> tuple[dict[str, Any], dict[str, Any], str]:
    """The export, the snapshot and a digest of both, from `folder` (this folder, `HERE`, when
    none is given). A missing file stops the import with a plain message saying which and how to
    make it."""
    folder = HERE if folder is None else folder
    found, digest = [], hashlib.sha256()
    for name in (EXPORT_FILE, SNAPSHOT_FILE):
        path = folder / name
        if not path.is_file():
            raise ImportFailed(f"{name} is missing from {folder}: {HOW_TO_MAKE[name]}.")
        raw = path.read_bytes()
        digest.update(raw)
        try:
            data = json.loads(raw)
        except ValueError:
            raise ImportFailed(f"{name} is not valid JSON") from None
        if not isinstance(data, dict):
            raise ImportFailed(f"{name} does not hold a JSON object")
        found.append(data)
    return found[0], found[1], digest.hexdigest()


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    state: str
    labels: tuple[str, ...]
    closed_at: datetime | None


@dataclass
class Milestone:
    position: int  # 0 to 7
    title: str
    state: str
    due_on: datetime | None
    created_at: datetime | None
    closed_at: datetime | None
    issues: list[Issue] = field(default_factory=list)

    @property
    def target(self) -> date | None:
        when = self.due_on or self.closed_at
        if when is None:
            closed = [i.closed_at for i in self.issues if i.closed_at is not None]
            when = max(closed) if closed else None
        return when.date() if when is not None else None


def milestones_of(snapshot: dict[str, Any]) -> list[Milestone]:
    """The snapshot's milestones M0 to M7 in order, each with its issues by number."""
    found: dict[str, Milestone] = {}
    for raw in snapshot.get("milestones") or []:
        title = str(raw.get("title") or "")
        match = MILESTONE.match(title)
        if match is None:
            continue
        found[title] = Milestone(
            position=int(match.group(1)),
            title=title[:NAME_MAX],
            state=str(raw.get("state") or "open"),
            due_on=_maybe_when(raw.get("due_on"), f"milestone {title} due_on"),
            created_at=_maybe_when(raw.get("created_at"), f"milestone {title} created_at"),
            closed_at=_maybe_when(raw.get("closed_at"), f"milestone {title} closed_at"),
        )
    if not found:
        raise ImportFailed(f"{SNAPSHOT_FILE} has no milestones M0 to M7")
    for raw in snapshot.get("issues") or []:
        milestone = found.get(str(raw.get("milestone") or ""))
        if milestone is None:
            continue
        number = raw.get("number")
        if not isinstance(number, int) or isinstance(number, bool):
            raise ImportFailed(f"an issue in {SNAPSHOT_FILE} has no number")
        state = str(raw.get("state") or "open")
        closed_at = _maybe_when(raw.get("closed_at"), f"issue {number} closed_at")
        milestone.issues.append(
            Issue(
                number=number,
                title=str(raw.get("title") or ""),
                state=state,
                labels=tuple(str(label) for label in raw.get("labels") or []),
                closed_at=closed_at if state == "closed" else None,
            )
        )
    ordered = sorted(found.values(), key=lambda m: (m.position, m.title))
    for milestone in ordered:
        milestone.issues.sort(key=lambda i: i.number)
        if milestone.target is None:
            raise ImportFailed(f"milestone {milestone.title} has no due date and nothing closed")
    return ordered


def stage_of(milestones: list[Milestone], decisions: list[dict[str, Any]]) -> tuple[str, str]:
    """(stage, status): closed when every milestone is closed, in delivery once anything has
    started, in planning otherwise."""
    if all(m.state == "closed" for m in milestones):
        return "closed", "complete"
    started = decisions or any(m.state == "closed" or m.issues for m in milestones)
    return ("delivery", "on_track") if started else ("planning", "on_track")


def daily_spend(decisions: list[dict[str, Any]]) -> list[tuple[date, Decimal, int]]:
    """(day, total to that day rounded to the cent, runs that day) for each day with a priced
    implementer or reviewer run, oldest first."""
    by_day: dict[date, tuple[Decimal, int]] = {}
    for row in decisions:
        if row.get("agent") not in SPEND_AGENTS:
            continue
        cost = _cost((row.get("output") or {}).get("cost_usd"))
        if cost is None:
            continue
        day = _when(row.get("created_at"), f"decision {row.get('id')} created_at").date()
        total, runs = by_day.get(day, (Decimal("0"), 0))
        by_day[day] = (total + cost, runs + 1)
    running, out = Decimal("0"), []
    for day in sorted(by_day):
        running += by_day[day][0]
        out.append((day, running.quantize(CENT, rounding=ROUND_HALF_UP), by_day[day][1]))
    return out


# --- Writing


@dataclass
class Counts:
    project_created: bool = False
    project_updated: bool = False
    milestones: int = 0
    deliverables: int = 0
    deliverables_updated: int = 0
    gates: int = 0
    baselines: int = 0
    acceptances: int = 0
    spend_entries: int = 0
    spend_days_dropped: int = 0
    closure_report: bool = False
    decisions: int = 0

    @property
    def changed(self) -> bool:
        return any(asdict(self).values())


@dataclass
class Result:
    project_id: int
    stage: str
    counts: Counts
    decisions_linked: int
    spend_total: Decimal | None


def find_project(db: Session) -> Project | None:
    return db.scalar(select(Project).where(Project.import_key == IMPORT_KEY))


def _person(db: Session, email: str) -> User:
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        raise ImportFailed(f"the demo user {email} is missing: run `python -m app.seed` first")
    return user


def _set(row: Any, **values: Any) -> bool:
    """Set each value that differs; whether any did."""
    changed = False
    for name, value in values.items():
        if getattr(row, name) != value:
            setattr(row, name, value)
            changed = True
    return changed


def clear_project(db: Session, project: Project) -> None:
    """Delete the imported project and everything hung on it; the audit rows stay."""
    from app.seed import _clear_projects  # the seed's reset clears a project's rows the same way

    _clear_projects(db, [project.id])
    db.execute(delete(Project).where(Project.id == project.id))
    db.flush()


def _project(
    db: Session, stage: str, status: str, created: datetime, pm: User, sponsor: User
) -> tuple[Project, bool, bool]:
    values = {
        "name": NAME,
        "client_id": None,
        "stage": stage,
        "status": status,
        "sponsor": sponsor.display_name,
        "sponsor_email": sponsor.email,
        "sponsor_user_id": sponsor.id,
        "pm": pm.display_name,
        "pm_email": pm.email,
        "pm_user_id": pm.id,
        "origin": IMPORTED,
    }
    project = find_project(db)
    if project is None:
        project = Project(import_key=IMPORT_KEY, created_at=created, **values)
        db.add(project)
        db.flush()
        return project, True, False
    return project, False, _set(project, **values)


def _deliverable_description(issue: Issue) -> str:
    parts = [f"Issue #{issue.number} in the rebuild repository."]
    if issue.labels:
        parts.append(f"Labels: {', '.join(issue.labels)}.")
    if issue.closed_at is not None:
        parts.append(f"Accepted on {issue.closed_at.date().isoformat()}, when the issue closed.")
    return " ".join(parts)[:DESCRIPTION_MAX]


def _plan(
    db: Session, project: Project, milestones: list[Milestone], repository: str, pm: User
) -> tuple[ProjectPlan, Counts]:
    """The plan's milestones and deliverables, made or brought up to date, with progress."""
    counts = Counts()
    plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == project.id))
    if plan is None:
        plan = new_plan(project.id, None)
        plan.scope_in = SCOPE.format(repository=repository)
        db.add(plan)
        db.flush()
    have = {
        m.name: m for m in db.scalars(select(PlanMilestone).where(PlanMilestone.plan_id == plan.id))
    }
    rows: dict[str, PlanMilestone] = {}
    for milestone in milestones:
        row = have.get(milestone.title)
        if row is None:
            # The target is set once, from the first snapshot that has the milestone.
            row = PlanMilestone(
                plan_id=plan.id,
                name=milestone.title,
                target_date=milestone.target,
                owner_user_id=pm.id,
                description=f"Milestone {milestone.title} of the rebuild repository.",
            )
            db.add(row)
            counts.milestones += 1
        rows[milestone.title] = row
    db.flush()
    deliverables = {}
    for row in db.scalars(select(PlanDeliverable).where(PlanDeliverable.plan_id == plan.id)):
        match = ISSUE_NAME.match(row.name)
        if match:
            deliverables[int(match.group(1))] = row
    for milestone in milestones:
        for issue in milestone.issues:
            values = {
                "name": f"#{issue.number} {issue.title}"[:NAME_MAX],
                "description": _deliverable_description(issue),
                "milestone_id": rows[milestone.title].id,
            }
            row = deliverables.get(issue.number)
            if row is None:
                db.add(PlanDeliverable(plan_id=plan.id, **values))
                counts.deliverables += 1
            elif _set(row, **values):
                counts.deliverables_updated += 1
    db.flush()
    return plan, counts


def _progress(db: Session, plan: ProjectPlan, milestones: list[Milestone], counts: Counts) -> None:
    """Each milestone reached on the day it closed; each closed issue's deliverable accepted."""
    rows = {
        m.name: m for m in db.scalars(select(PlanMilestone).where(PlanMilestone.plan_id == plan.id))
    }
    deliverables = {}
    for row in db.scalars(select(PlanDeliverable).where(PlanDeliverable.plan_id == plan.id)):
        match = ISSUE_NAME.match(row.name)
        if match:
            deliverables[int(match.group(1))] = row
    for milestone in milestones:
        reached = (
            milestone.closed_at.date()
            if milestone.state == "closed" and milestone.closed_at
            else None
        )
        note = REACHED_NOTE if reached else None
        if _set(rows[milestone.title], reached_on=reached, reached_note=note):
            counts.project_updated = True
        for issue in milestone.issues:
            status = ACCEPTED if issue.closed_at is not None else NOT_STARTED
            if _set(deliverables[issue.number], status=status):
                counts.deliverables_updated += 1
    db.flush()


def _gate_times(milestones: list[Milestone], created: datetime) -> dict[str, datetime]:
    closed = [m.closed_at for m in milestones if m.closed_at is not None]
    finished = max(closed) if closed else created
    return {"go_ahead": created, "acceptance": finished, "close_out": finished}


def check_gates(stage: str) -> None:
    """Stop the import, before anything is written, when the gates file lacks a gate the stage
    has passed: the record would otherwise be missing a gate with nothing to say so."""
    known = get_policies().gates.gates
    for gate_id in PASSED[stage]:
        if gate_id not in known:
            raise ImportFailed(
                f"The gates file has no gate '{gate_id}', which the project's {stage} stage has "
                "passed, so the import can't record it. Add the gate or check the gates file."
            )


def _gates(
    db: Session,
    project: Project,
    plan: ProjectPlan,
    stage: str,
    times: dict[str, datetime],
    counts: Counts,
) -> None:
    """Record each gate the stage has passed, as passed by v1's record with no person as its
    decider, and baseline 1 from the go-ahead record. `run` has already checked that the gates
    file has every one (`check_gates`)."""
    have = set(
        db.scalars(
            select(GateDecision.gate_id).where(
                GateDecision.subject_type == "project", GateDecision.subject_id == project.id
            )
        )
    )
    for gate_id in PASSED[stage]:
        if gate_id in have:
            continue
        decision = GateDecision(
            gate_id=gate_id,
            subject_type="project",
            subject_id=project.id,
            outcome="pass",
            decided_by=None,  # v1's governance decided it, not a person here
            reason=GATE_REASON,
            criteria=[],
            policy_version=V1_RECORD,
            created_at=times[gate_id],
        )
        db.add(decision)
        db.flush()
        counts.gates += 1
        if gate_id == "go_ahead":
            baseline = freeze(db, plan, decision.id)
            baseline.created_at = times[gate_id]
            counts.baselines += 1
    db.flush()


def _spend_entry(
    project: Project, day: date, amount: Decimal, note: str, current: ProjectSpend | None
) -> ProjectSpend:
    return ProjectSpend(
        project_id=project.id,
        amount=amount,
        as_of=day,
        note=note,
        supersedes_id=current.id if current is not None else None,
        created_by=None,
        created_at=datetime.combine(day, datetime.max.time()).replace(microsecond=0),
    )


def _spend(
    db: Session, project: Project, days: list[tuple[date, Decimal, int]], counts: Counts
) -> None:
    """Add the day entries that are missing or differ, oldest first. Once one differs, every
    later day is written again, so the newest entry is always the export's total. A day an
    earlier import wrote that the export no longer has is superseded by a zero entry first, and
    the days from it on are written again after it; when the export has no day after it, its last
    day is written again, so the total isn't left at zero. No person here entered them, so
    `created_by` is empty: they are v1's record."""
    newest: dict[date, ProjectSpend] = {}
    stmt = select(ProjectSpend).where(ProjectSpend.project_id == project.id)
    for row in db.scalars(stmt.order_by(ProjectSpend.id)):
        newest[row.as_of] = row
    exported = {day for day, _, _ in days}
    dropped = sorted(d for d, row in newest.items() if d not in exported and row.amount != 0)
    for day in dropped:
        db.add(_spend_entry(project, day, Decimal("0.00"), DROPPED_NOTE, newest[day]))
    counts.spend_days_dropped = len(dropped)
    added, rewriting = 0, False
    for day, total, runs in days:
        current = newest.get(day)
        unchanged = current is not None and current.amount == total
        if not rewriting and unchanged and not (dropped and day > dropped[0]):
            continue
        rewriting = True
        db.add(_spend_entry(project, day, total, SPEND_NOTE.format(runs=runs), current))
        added += 1
    if dropped and not added and days:
        day, total, runs = days[-1]
        db.add(_spend_entry(project, day, total, SPEND_NOTE.format(runs=runs), newest[day]))
        added += 1
    counts.spend_entries = added
    db.flush()


def _acceptances(
    db: Session, project: Project, plan: ProjectPlan, milestones: list[Milestone], counts: Counts
) -> None:
    """One `accepted` answer from v1's record for each deliverable v1 recorded as done that has
    no acceptance row yet, dated the day its issue closed. No person here recorded it."""
    deliverables = {}
    for row in db.scalars(select(PlanDeliverable).where(PlanDeliverable.plan_id == plan.id)):
        match = ISSUE_NAME.match(row.name)
        if match:
            deliverables[int(match.group(1))] = row
    have = set(
        db.scalars(
            select(DeliverableAcceptance.deliverable_id).where(
                DeliverableAcceptance.project_id == project.id
            )
        )
    )
    for milestone in milestones:
        for issue in milestone.issues:
            row = deliverables[issue.number]
            if issue.closed_at is None or row.status != ACCEPTED or row.id in have:
                continue
            db.add(
                DeliverableAcceptance(
                    project_id=project.id,
                    deliverable_id=row.id,
                    deliverable_name=row.name,
                    round=1,
                    kind=ANSWER,
                    answer=ACCEPTED_ANSWER,
                    answered_on=issue.closed_at.date(),
                    note=ACCEPTANCE_NOTE,
                    source=V1_RECORD_SOURCE,
                    recorded_by=None,
                    created_at=issue.closed_at,
                )
            )
            counts.acceptances += 1
    db.flush()


def _figure(figures: list[dict[str, Any]], key: str) -> Any:
    return next((f["value"] for f in figures if f["key"] == key), None)


def closure_sections(figures: list[dict[str, Any]]) -> dict[str, str]:
    """The closure report's text from v1's record. Every number in it is one of the report's
    figures, so the checker flags nothing."""
    value = {key: _figure(figures, key) for key in CLOSURE_FIGURES}
    spend = (
        f"Agent run costs to date were ${value['final_spend']} as of "
        f"{value['final_spend_as_of']}, from v1's run costs."
        if value["final_spend"] is not None
        else "v1's record has no agent run costs."
    )
    return {
        "delivered": (
            f"From v1's record of the PragMattie Sync rebuild. {value['milestones_reached']} of "
            f"{value['milestones_total']} milestones were reached, each on the day it closed in "
            f"the rebuild repository, and {value['deliverables_accepted']} of "
            f"{value['deliverables_in_baseline']} deliverables were accepted when their issues "
            f"closed. {spend}"
        ),
        "value_case": (
            "From v1's record: the rebuild has no value case here, so there is nothing to "
            "compare it with."
        ),
        "remaining": (
            "Nothing remains in v1's record. The go-ahead, acceptance and close-out gates were "
            "passed by v1's record, not decided here. Lessons were not recorded in v1."
        ),
    }


def _closure_report(db: Session, project: Project, stage: str, counts: Counts) -> None:
    """The closed project's closure report from v1's record, written once and frozen."""
    if stage != "closed" or closure.report_of(db, project.id) is not None:
        return
    report = closure.new_report(db, project, created_by=None)
    report.sections = closure_sections(report.figures)
    closure.run_check(report)
    report.frozen_at = report.figures_at
    db.flush()
    counts.closure_report = True


def _summary(row: dict[str, Any]) -> str:
    agent = str(row.get("agent") or "v1").replace("_", " ")
    subject = f"{row.get('subject_type') or 'subject'} {row.get('subject_id') or ''}".strip()
    words = f"{agent.capitalize()} on {subject.replace('_', ' ')} in v1"
    return f"{words}, tier {row['tier']}" if row.get("tier") else words


def _v1_rows(export: dict[str, Any]) -> Iterable[tuple[str, str, dict[str, Any]]]:
    """(subject type, v1 key, values) for each v1 decision and decided approval, oldest first.
    Implementer runs are left out: they feed the spend entries only."""
    decisions = sorted(
        (r for r in export.get("decisions") or [] if r.get("agent") not in NOT_DECISIONS),
        key=lambda r: (
            _when(r.get("created_at"), f"decision {r.get('id')} created_at"),
            str(r.get("id")),
        ),
    )
    for row in decisions:
        if row.get("id") in (None, ""):
            raise ImportFailed(f"a decision in {EXPORT_FILE} has no id")
        cost = (
            _cost((row.get("output") or {}).get("cost_usd"))
            if isinstance(row.get("output"), dict)
            else None
        )
        v1 = {
            k: row.get(k)
            for k in (
                "agent_version",
                "prompt_hash",
                "subject_type",
                "subject_id",
                "head_sha",
                "attempt",
                "trigger",
                "inputs_digest",
                "raw_score",
                "adjustment",
                "final_score",
                "signals",
                "status",
            )
        }
        yield (
            DECISION_SUBJECT,
            str(row["id"]),
            {
                "trigger": row.get("trigger") if row.get("trigger") in TRIGGERS else "agent",
                "status": row.get("status") if row.get("status") in AUDIT_STATUSES else "ok",
                "tier": _text(row.get("tier"), 8),
                "signals": {"v1": v1},
                "output": row.get("output"),
                "action_taken": {
                    "action": "v1_decision",
                    "import_key": IMPORT_KEY,
                    "v1_id": row["id"],
                    "actor": row.get("agent"),
                    "summary": _summary(row),
                    "outcome": "decided",
                    "v1_action_taken": row.get("action_taken"),
                },
                "human_override": row.get("human_override"),
                "model": _text(row.get("model_id"), 100),
                "prompt_version": _text(row.get("prompt_version"), 64),
                "input_tokens": row.get("input_tokens")
                if isinstance(row.get("input_tokens"), int)
                else None,
                "output_tokens": row.get("output_tokens")
                if isinstance(row.get("output_tokens"), int)
                else None,
                "cost_usd": cost,
                "error": _text(row.get("error"), 10_000),
                "created_at": _when(row.get("created_at"), f"decision {row['id']} created_at"),
                "v1_supersedes": row.get("supersedes_id"),
            },
        )
    for row in export.get("approvals") or []:
        decided = _maybe_when(row.get("decided_at"), f"approval of {row.get('pr')} decided_at")
        if decided is None:
            continue  # still waiting in v1: not a decision
        requested = _when(row.get("requested_at"), f"approval of {row.get('pr')} requested_at")
        status = str(row.get("status") or "")
        key = f"pr-{row.get('pr')}-{requested.isoformat()}"[:64]
        tier = f", tier {row['tier']}" if row.get("tier") else ""
        pr = row.get("pr")
        yield (
            APPROVAL_SUBJECT,
            key,
            {
                "trigger": "human",
                "status": "ok",
                "tier": _text(row.get("tier"), 8),
                "signals": {"v1": {"simulated": True, "requested_at": requested.isoformat()}},
                "output": {"status": status, "note": row.get("note")},
                "action_taken": {
                    "action": "v1_approval",
                    "import_key": IMPORT_KEY,
                    "actor": row.get("approver_id"),
                    "pr": row.get("pr"),
                    "summary": f"Simulated approval of pull request {pr}: {status}{tier}",
                    "outcome": status if status in ("approved", "rejected") else "decided",
                    "reason": row.get("reason"),
                },
                "created_at": decided,
            },
        )


def _decisions(db: Session, export: dict[str, Any]) -> tuple[int, int]:
    """(added, linked): each v1 decision as a `v1_governance` audit row, matched by v1 key."""
    have = {
        (subject_type, subject_id): row_id
        for row_id, subject_type, subject_id in db.execute(
            select(AuditDecision.id, AuditDecision.subject_type, AuditDecision.subject_id).where(
                AuditDecision.agent == V1_AGENT
            )
        ).all()
    }
    added, linked = 0, 0
    for subject_type, key, values in _v1_rows(export):
        linked += 1
        if (subject_type, key) in have:
            continue
        supersedes = values.pop("v1_supersedes", None)
        # Built directly, not through `record_decision`: the row keeps v1's own time.
        row = AuditDecision(
            agent=V1_AGENT,
            subject_type=subject_type,
            subject_id=key,
            supersedes_id=have.get((DECISION_SUBJECT, str(supersedes))) if supersedes else None,
            **values,
        )
        db.add(row)
        db.flush()
        have[(subject_type, key)] = row.id
        added += 1
    return added, linked


def run(db: Session, *, folder: Path | None = None, reset: bool = False) -> Result:
    """Create or refresh the imported project from the files in `folder` (`HERE` when none is
    given); with `reset`, delete it first. The caller commits; nothing is written if the inputs
    can't be read."""
    export, snapshot, digest = read_inputs(folder)
    milestones = milestones_of(snapshot)
    decisions = list(export.get("decisions") or [])
    days = daily_spend(decisions)
    stage, status = stage_of(milestones, decisions)
    check_gates(stage)
    created = min(
        (m.created_at for m in milestones if m.created_at is not None),
        default=_when(snapshot.get("taken_at"), f"{SNAPSHOT_FILE} taken_at"),
    )
    pm, sponsor_user = _person(db, PM_EMAIL), _person(db, SPONSOR_USER_EMAIL)
    repository = str(snapshot.get("repository") or export.get("repository") or "")

    existing = find_project(db)
    if reset and existing is not None:
        clear_project(db, existing)
    project, made, updated = _project(db, stage, status, created, pm, sponsor_user)
    plan, counts = _plan(db, project, milestones, repository, pm)
    counts.project_created, counts.project_updated = made, updated
    _gates(db, project, plan, stage, _gate_times(milestones, created), counts)
    _progress(db, plan, milestones, counts)
    _acceptances(db, project, plan, milestones, counts)
    _spend(db, project, days, counts)
    _closure_report(db, project, stage, counts)
    counts.decisions, linked = _decisions(db, export)
    if counts.changed or reset:
        record_decision(
            db,
            agent=IMPORT_AGENT,
            trigger="human",
            subject_type="import",
            subject_id=uuid.uuid4().hex,
            status="ok",
            signals={
                "command": f"python -m app.imports.pragmattie_sync{' --reset' if reset else ''}",
                "inputs_sha256": digest,
                "exported_at": export.get("exported_at"),
                "repository": repository,
            },
            action_taken={
                "action": "reset_import" if reset else "import",
                "project_id": project.id,
                "stage": stage,
                "made": asdict(counts),
                "decisions_linked": linked,
            },
        )
    return Result(project.id, stage, counts, linked, days[-1][1] if days else None)
