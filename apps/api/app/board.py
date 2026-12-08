"""The portfolio board (item 6.4): every request and project as a card in a column by stage, with
what it is waiting on, computed fresh on each read from the existing tables. Nothing is stored.

- **Columns**, left to right: Requests (draft and submitted requests), Approval gate (a submitted
  request with every approval check met), Planning, Go-ahead gate (a planning project with every
  go-ahead check met), Delivery, Closure, Closed. An approved request is shown as the project its
  approval created. A project still at `intake` sits with the requests.
- **Stopped items** (declined or withdrawn requests, cancelled projects) are hidden unless asked
  for; then they sit in their stage's column, marked stopped, and count in no total.
- **What a card waits on** is the orchestrator's next steps (`orchestrator.next_steps`) for the
  card's request, or for its project and the project's risks, proposals and change requests: the
  same function the inbox reads, so the two never disagree. An agent step is "Agent drafting the
  plan"; a window step "Agent will submit the proposal at 14:20 UTC unless held"; a person step
  "Waiting on the sponsor: go-ahead gate". An agent step a person held, or that failed after its
  retries, has an open inbox item and waits on a person. A step the simulated client takes is
  labelled simulated, and so is a step the simulated ethics reviewer takes or whose objections it
  raised (item 8.4, "Simulated ethics review"), and every card whose client is simulated (item
  6.8: its contact email
  is in the demo domain), so the board always says when an answer came from the simulation.
- **Grouped lines** (item 7.9): lines with the same step, the same person or agent and the same
  holder are one line with a count and the subject ids it covers ("Waiting on the project
  manager: 5 risks to score"). The summary still counts each decision.
- **What moves the card** (item 7.9): a line whose step, once done, moves the card to another
  column is marked with that column and comes first. It follows the column rules below: a gate
  decision moves the card to the column of the stage its gate leads to, and on a planning card a
  step that works on the only go-ahead check still unmet moves it to the Go-ahead gate column.
- **The latest report** (item 7.5): a project card shows its latest published status report's
  overall rating and how many days ago it was published.
- **Money** is computed here: a plan total is its estimate lines plus contingency
  (`plans.compute_total`); the summary adds them up. Nothing is taken from the client.
- **A fixed number of statements** (item 9.7): every card's records, its next steps and its
  checks are read through one snapshot (`app.snapshot`) of all the board's requests and
  projects, one query per kind of record, so the board costs the same however large the
  portfolio is.

The board decides nothing and changes nothing (R1): each card links to the page where a person
acts.
"""

from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import delivery, ethics, orchestrator
from app.autonomy import PERSON, WINDOW, AutonomyPolicy
from app.gates import GO_AHEAD_CHECKS, PROJECT_CHECKS, REQUEST_CHECKS
from app.models import (
    ChangeRequest,
    Client,
    InboxItem,
    OrchestratorAction,
    PlanDeliverable,
    Project,
    ProjectPlan,
    ProjectProposal,
    ProjectRequest,
    Risk,
    StatusReport,
    User,
)
from app.models.portfolio import CANCELLED
from app.models.report import PUBLISHED
from app.orchestrator import (
    CHANGE_REQUEST,
    DELIVERABLE,
    PROJECT,
    PROPOSAL,
    REQUEST,
    RISK,
    STATUS_REPORT,
    NextStep,
)
from app.plans import compute_total
from app.policy import PolicyError, RiskPolicy, get_policies
from app.roles import Role
from app.snapshot import Snapshot

REQUESTS = "requests"
APPROVAL_GATE = "approval_gate"
PLANNING = "planning"
GO_AHEAD_GATE = "go_ahead_gate"
DELIVERY = "delivery"
CLOSURE = "closure"
CLOSED = "closed"
COLUMNS: dict[str, str] = {
    REQUESTS: "Requests",
    APPROVAL_GATE: "Approval gate",
    PLANNING: "Planning",
    GO_AHEAD_GATE: "Go-ahead gate",
    DELIVERY: "Delivery",
    CLOSURE: "Closure",
    CLOSED: "Closed",
}
STAGE_COLUMNS = {
    "intake": REQUESTS,
    "planning": PLANNING,
    "delivery": DELIVERY,
    "closure": CLOSURE,
    "closed": CLOSED,
}
# Request statuses a card shows for: an approved request is shown as its project.
LIVE_REQUESTS = ("draft", "submitted")
STOPPED_REQUESTS = ("declined", "withdrawn")
# The proposal statuses a card shows; a withdrawn proposal is passed over.
PROPOSAL_SHOWN = ("draft", "submitted", "approved", "sent", "accepted", "declined")

AGENT_HOLDER = "agent"
PERSON_HOLDER = "person"
SIMULATED_AGENT = "simulated_client"

# Each step in words: what an agent is doing, what it will do after a window, and what a person
# is asked for. `pass_gate` is named by its gate (`GATE_NAMES`).
STEP_WORDS: dict[str, tuple[str, str, str]] = {
    "draft_value_case": ("drafting the value case", "draft the value case", "value case"),
    "draft_readiness": (
        "drafting the readiness check",
        "draft the readiness check",
        "readiness check",
    ),
    "draft_plan": ("drafting the plan", "draft the plan", "plan"),
    "propose_risks": ("looking for risks", "look for risks", "risks to add"),
    "score_risk": ("scoring a risk", "score a risk", "risk to score"),
    "open_low_risk": ("opening a risk", "open a risk", "risk to open"),
    "draft_proposal": ("drafting the proposal", "draft the proposal", "proposal to write"),
    "submit_proposal": ("submitting the proposal", "submit the proposal", "proposal to submit"),
    "approve_proposal": ("approving the proposal", "approve the proposal", "proposal approval"),
    "send_proposal": ("sending the proposal", "send the proposal", "proposal to send"),
    "client_answer": ("answering the proposal", "answer the proposal", "client's answer"),
    "client_acceptance": (
        "answering for a deliverable",
        "answer for a deliverable",
        "deliverable acceptance",
    ),
    "accept_risk": ("deciding a risk", "decide a risk", "risk decision"),
    "pass_gate": ("deciding the gate", "decide the gate", "gate"),
    "decide_change_pm": ("deciding a change", "decide a change", "change request decision"),
    "decide_change_sponsor": ("deciding a change", "decide a change", "change request decision"),
    "draft_status_report": (
        "drafting the status report",
        "draft the status report",
        "status report to write",
    ),
    "publish_status_report": (
        "publishing the status report",
        "publish the status report",
        "status report to publish",
    ),
    "draft_closure_report": (
        "drafting the closure report",
        "draft the closure report",
        "closure report to write",
    ),
    "report_overdue_pm": ("", "", "status report overdue"),
    "report_overdue_sponsor": ("", "", "status report overdue"),
    "report_unread": ("", "", "status report to read"),
    "ethics_review": ("reviewing the ethics", "review the ethics", "ethics review"),
}
GATE_NAMES = {REQUEST: "approval gate", PROJECT: "go-ahead gate"}
# By the gate a `pass_gate` step names (items 7.6 and 7.7 add the acceptance and close-out
# gates).
GATE_NAMES_BY_ID = {
    "approval": "approval gate",
    "go_ahead": "go-ahead gate",
    "acceptance": "acceptance gate",
    "close_out": "close-out gate",
}

# Several of one step on a card, as one line: what a person is asked for, in the plural. A step
# not named here reads "<count> x <its words>".
PLURAL_WORDS: dict[str, str] = {
    "score_risk": "risks to score",
    "open_low_risk": "risks to open",
    "accept_risk": "risk decisions",
    "propose_risks": "projects to look at for risks",
    "draft_proposal": "proposals to write",
    "submit_proposal": "proposals to submit",
    "approve_proposal": "proposal approvals",
    "send_proposal": "proposals to send",
    "client_answer": "client answers",
    "client_acceptance": "deliverable acceptances",
    "decide_change_pm": "change request decisions",
    "decide_change_sponsor": "change request decisions",
    "draft_status_report": "status reports to write",
    "publish_status_report": "status reports to publish",
    "report_overdue_pm": "status reports overdue",
    "report_overdue_sponsor": "status reports overdue",
    "report_unread": "status reports to read",
    "ethics_review": "ethics reviews",
}

# What moves a card (item 7.9), from the column rules above. A gate decision moves a card to the
# column of the stage its gate leads to: an approved request is shown as its project in
# planning, and the go-ahead, acceptance and close-out gates move a project to delivery, closure
# and closed.
GATE_LEADS_TO = {
    "approval": STAGE_COLUMNS["planning"],
    "go_ahead": STAGE_COLUMNS["delivery"],
    "acceptance": STAGE_COLUMNS["closure"],
    "close_out": STAGE_COLUMNS["closed"],
}
# A planning card moves to the Go-ahead gate column once every go-ahead check is met. The go-ahead
# check each step works on: done, a step whose check is the only one unmet moves the card. A test
# fails for a planning step that is neither here, a gate step nor on its list of steps that work
# on no go-ahead check (`tests/test_board.py`).
STEP_CHECKS = {
    "draft_plan": "plan_complete",
    "draft_proposal": "proposal_accepted",
    "submit_proposal": "proposal_accepted",
    "approve_proposal": "proposal_accepted",
    "send_proposal": "proposal_accepted",
    "client_answer": "proposal_accepted",
    "score_risk": "no_unreviewed_risks",
    "open_low_risk": "no_unreviewed_risks",
    "accept_risk": "escalations_settled",
}

WAITING_PERSON = "person"
WAITING_AGENT = "agent"


@dataclass(frozen=True)
class Waiting:
    """One thing a card is waiting on: an orchestrator next step, in words."""

    step: str
    subject_type: str
    subject_id: int
    holder: str  # AGENT_HOLDER or PERSON_HOLDER
    who: str  # the role for a person, the agent's name for an agent
    text: str
    due_at: datetime | None = None
    simulated: bool = False
    # The gate a `pass_gate` step asks for.
    gate: str | None = None
    # A grouped line (item 7.9): how many steps it stands for and their subjects, in order.
    count: int = 1
    subject_ids: tuple[int, ...] = ()
    # The column the card moves to once this step is done, if it moves.
    next_column: str | None = None

    @property
    def next_column_title(self) -> str | None:
        return COLUMNS[self.next_column] if self.next_column else None


@dataclass
class Card:
    kind: str  # REQUEST or PROJECT
    id: int
    column: str
    name: str
    client_id: int | None
    client_name: str | None
    project_manager: str | None
    health: str | None = None  # the project's status
    proposal_status: str | None = None
    top_risk_band: str | None = None
    open_risks: int = 0
    open_medium_high_risks: int = 0
    plan_total: Decimal | None = None
    top_budget: Decimal | None = None
    stopped: bool = False
    client_simulated: bool = False
    # The latest published status report (item 7.5): its overall rating, when it was published
    # and how many days old it is.
    report_rating: str | None = None
    report_published_at: datetime | None = None
    report_age_days: int | None = None
    waiting: list[Waiting] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.kind}-{self.id}"

    @property
    def held_by(self) -> str | None:
        """Who has the card: a person when any step waits on one, else an agent, else nobody."""
        holders = {w.holder for w in self.waiting}
        if PERSON_HOLDER in holders:
            return PERSON_HOLDER
        return AGENT_HOLDER if AGENT_HOLDER in holders else None

    @property
    def simulated(self) -> bool:
        return self.client_simulated or any(w.simulated for w in self.waiting)


@dataclass(frozen=True)
class Filters:
    client_id: int | None = None
    project_manager: str | None = None
    waiting: str | None = None  # WAITING_PERSON or WAITING_AGENT
    show_stopped: bool = False


@dataclass
class Summary:
    counts: dict[str, int]
    planning_value: Decimal
    delivery_value: Decimal
    open_medium_high_risks: int
    decisions_waiting: int
    stopped: int


@dataclass
class Board:
    columns: dict[str, list[Card]]
    summary: Summary
    clients: list[tuple[int, str]]
    project_managers: list[str]


# --- Words for a step


def _role(role: str) -> str:
    return role.replace("_", " ")


def _person_label(step: NextStep) -> str:
    if step.step == "pass_gate":
        return GATE_NAMES_BY_ID.get(step.gate or "", GATE_NAMES[step.subject_type])
    return STEP_WORDS[step.step][2]


def _actor(agent: str) -> str:
    """Who an agent step's line names: a simulated actor by its own label, any other "Agent"."""
    return {SIMULATED_AGENT: "Simulated client", ethics.AGENT: ethics.SIMULATED_LABEL}.get(
        agent, "Agent"
    )


def waiting_for(
    policy: AutonomyPolicy,
    step: NextStep,
    item: InboxItem | None,
    action: OrchestratorAction | None,
) -> Waiting:
    """`step` in words. `item` is its open inbox item and `action` its pending action, if any."""
    base = {
        "step": step.step,
        "subject_type": step.subject_type,
        "subject_id": step.subject_id,
        "subject_ids": (step.subject_id,),
        "gate": step.gate,
    }
    # A person step; or an agent step a person held, or that failed after its retries (its item
    # stays open). A hand-off item (the agent couldn't act) gives way once the agent can.
    if step.mode == PERSON or (item is not None and not item.handoff):
        who = orchestrator.person_who(policy, step)
        label = _person_label(step)
        if step.simulated:  # objections the simulated ethics reviewer raised (item 8.4)
            label = f"{label} ({ethics.SIMULATED_LABEL})"
        text = f"Waiting on the {_role(who)}: {label}"
        return Waiting(**base, holder=PERSON_HOLDER, who=who, text=text, simulated=step.simulated)
    agent = step.waits_on
    simulated = agent in (SIMULATED_AGENT, ethics.AGENT)
    actor = _actor(agent)
    doing, will_do, _ = STEP_WORDS[step.step]
    if step.mode == WINDOW:
        due = action.due_at if action is not None else None
        when = f" at {due:%H:%M} UTC" if due is not None else ""
        text = f"{actor} will {will_do}{when} unless held"
        return Waiting(
            **base, holder=AGENT_HOLDER, who=agent, text=text, due_at=due, simulated=simulated
        )
    text = f"{actor} {doing}"
    if agent == ethics.AGENT:
        text = f"{ethics.SIMULATED_LABEL} in progress"
    return Waiting(**base, holder=AGENT_HOLDER, who=agent, text=text, simulated=simulated)


def _plural(line: Waiting, count: int) -> str:
    if line.step in PLURAL_WORDS:
        return f"{count} {PLURAL_WORDS[line.step]}"
    if line.step == "pass_gate":
        words = GATE_NAMES_BY_ID.get(line.gate or "", "gate")
    else:
        words = STEP_WORDS[line.step][2]
    return f"{count} x {words}"


def grouped(lines: list[Waiting]) -> list[Waiting]:
    """`lines` with every run of the same step, person or agent and holder as one line, in the
    order each first appears. A single line is unchanged."""
    groups: dict[tuple, list[Waiting]] = {}
    for line in lines:
        key = (line.step, line.subject_type, line.holder, line.who, line.next_column)
        groups.setdefault(key, []).append(line)
    found = []
    for same in groups.values():
        first = same[0]
        if len(same) == 1:
            found.append(first)
            continue
        count = len(same)
        ids = tuple(i for line in same for i in line.subject_ids)
        what = _plural(first, count)
        dues = [line.due_at for line in same if line.due_at is not None]
        due = min(dues) if dues else None
        simulated = any(line.simulated for line in same)
        if first.holder == PERSON_HOLDER:
            text = f"Waiting on the {_role(first.who)}: {what}"
            if simulated and first.step == ethics.STEP:
                # Objections the simulated ethics reviewer raised keep its label (item 8.4).
                text = f"{text} ({ethics.SIMULATED_LABEL})"
        else:
            actor = _actor(first.who)
            if any(line.text.endswith("unless held") for line in same):
                when = f" from {due:%H:%M} UTC" if due is not None else ""
                text = f"{actor} will act on {what}{when} unless held"
            else:
                text = f"{actor} working on {what}"
        found.append(
            replace(
                first,
                text=text,
                due_at=due,
                count=count,
                subject_ids=ids,
                simulated=simulated,
            )
        )
    return found


def _moves(snap: Snapshot, card: Card, project: Project | None) -> None:
    """Mark each line whose step, once done, moves `card` to another column, by the column
    rules, and put those lines first; the others keep their order."""
    unmet: list[str] = []
    if project is not None and card.column == PLANNING:
        unmet = [name for name in GO_AHEAD_CHECKS if not PROJECT_CHECKS[name](snap, project).met]
    marked = []
    for line in card.waiting:
        to = None
        if line.step == "pass_gate" and line.gate in GATE_LEADS_TO:
            to = GATE_LEADS_TO[line.gate]
        elif len(unmet) == 1 and STEP_CHECKS.get(line.step) == unmet[0]:
            to = GO_AHEAD_GATE
        marked.append(replace(line, next_column=to) if to and to != card.column else line)
    card.waiting = sorted(marked, key=lambda line: line.next_column is None)


# --- The cards


def _approval_checks_met(snap: Snapshot, request: ProjectRequest) -> bool:
    """Every automatic check the approval gate names, or every request check while the gates
    file isn't applied (as the inbox does)."""
    names = list(REQUEST_CHECKS)
    try:
        gate = get_policies().gates.gates.get("approval")
    except PolicyError:
        gate = None
    if gate is not None:
        names = [c.check for c in gate.criteria if c.check in REQUEST_CHECKS]
    return all(REQUEST_CHECKS[name](snap, request).met for name in names)


def _band_ranks(risk_rules: RiskPolicy) -> dict[str, int]:
    return {band.name: rank for rank, band in enumerate(risk_rules.priority_bands)}


def _risk_fields(snap: Snapshot, card: Card, ranks: dict[str, int]) -> None:
    bands = [risk.band for risk in snap.risks(card.id) if risk.status == "open"]
    ranked = [(ranks.get(band, -1), band) for band in bands]
    card.open_risks = len(ranked)
    # Medium and High: every band above the lowest one the risk policy sets.
    card.open_medium_high_risks = sum(1 for rank, _ in ranked if rank > 0)
    scored = [(rank, band) for rank, band in ranked if band is not None]
    card.top_risk_band = max(scored)[1] if scored else None


def _plan_total(snap: Snapshot, project_id: int) -> Decimal | None:
    plan = snap.plan(project_id)
    if plan is None:
        return None
    amounts = [line.amount for line in snap.estimate_lines(plan.id)]
    return compute_total(amounts, plan.contingency_pct)


def _project_card(
    snap: Snapshot, project: Project, clients: dict[int, str], ranks: dict[str, int], gate: bool
) -> Card:
    column = STAGE_COLUMNS.get(project.stage, REQUESTS)
    if column == PLANNING and gate:
        column = GO_AHEAD_GATE
    card = Card(
        kind=PROJECT,
        id=project.id,
        column=column,
        name=project.name,
        client_id=project.client_id,
        client_name=clients.get(project.client_id) if project.client_id else None,
        project_manager=project.pm,
        health=project.status,
        stopped=project.status == CANCELLED,
    )
    # The newest proposal shown (a withdrawn one is passed over).
    shown = [p.status for p in snap.proposals(project.id) if p.status in PROPOSAL_SHOWN]
    card.proposal_status = shown[-1] if shown else None
    _risk_fields(snap, card, ranks)
    card.plan_total = _plan_total(snap, project.id)
    brief = snap.brief(project.id)
    card.top_budget = brief.budget_high if brief is not None else None
    _report_fields(snap, card)
    return card


def _report_fields(snap: Snapshot, card: Card) -> None:
    """The latest published report: the newest period's, the newest of its reports."""
    published = [r for r in snap.reports(card.id) if r.status == PUBLISHED]
    report = max(published, key=lambda r: (r.period_end, r.id), default=None)
    if report is None or report.published_at is None:
        return
    card.report_rating = report.ratings["overall"]["rating"]
    card.report_published_at = report.published_at
    card.report_age_days = (delivery.today() - report.published_at.date()).days


def _request_card(
    snap: Snapshot, request: ProjectRequest, clients: dict[int, str], raisers: dict[int, str]
) -> Card:
    column = REQUESTS
    if request.status == "submitted" and _approval_checks_met(snap, request):
        column = APPROVAL_GATE
    return Card(
        kind=REQUEST,
        id=request.id,
        column=column,
        name=request.title,
        client_id=request.client_id,
        client_name=clients.get(request.client_id) if request.client_id else None,
        # A request has no project yet: the project manager who raised it will run it.
        project_manager=raisers.get(request.requested_by),
        top_budget=request.budget_high,
        stopped=request.status in STOPPED_REQUESTS,
    )


def _owner_projects(db: Session, steps: list[NextStep]) -> dict[tuple[str, int], int]:
    """The project each risk, proposal, status report, change request and deliverable step
    belongs to."""
    owners: dict[tuple[str, int], int] = {}
    for subject_type, model in (
        (RISK, Risk),
        (PROPOSAL, ProjectProposal),
        (STATUS_REPORT, StatusReport),
    ):
        ids = {s.subject_id for s in steps if s.subject_type == subject_type}
        if ids:
            rows = db.execute(select(model.id, model.project_id).where(model.id.in_(ids)))
            owners.update({(subject_type, row.id): row.project_id for row in rows})
    ids = {s.subject_id for s in steps if s.subject_type == CHANGE_REQUEST}
    if ids:
        rows = db.execute(
            select(ChangeRequest.id, ChangeRequest.project_id).where(ChangeRequest.id.in_(ids))
        )
        owners.update({(CHANGE_REQUEST, row.id): row.project_id for row in rows})
    ids = {s.subject_id for s in steps if s.subject_type == DELIVERABLE}
    if ids:
        rows = db.execute(
            select(PlanDeliverable.id, ProjectPlan.project_id)
            .join(ProjectPlan, ProjectPlan.id == PlanDeliverable.plan_id)
            .where(PlanDeliverable.id.in_(ids))
        )
        owners.update({(DELIVERABLE, row.id): row.project_id for row in rows})
    return owners


def _card_key(step: NextStep, owners: dict[tuple[str, int], int]) -> str | None:
    if step.subject_type in (REQUEST, PROJECT):
        return f"{step.subject_type}-{step.subject_id}"
    project_id = owners.get((step.subject_type, step.subject_id))
    return f"{PROJECT}-{project_id}" if project_id is not None else None


def cards(
    db: Session,
    policy: AutonomyPolicy,
    *,
    agent_mode: str,
    risk_rules: RiskPolicy,
    show_stopped: bool = False,
) -> list[Card]:
    """Every card, requests then projects, each by id. Raises `PolicyError` when the autonomy or
    risk policy can't be loaded."""
    request_statuses = LIVE_REQUESTS + (STOPPED_REQUESTS if show_stopped else ())
    requests = list(
        db.scalars(
            select(ProjectRequest)
            .where(ProjectRequest.status.in_(request_statuses))
            .order_by(ProjectRequest.id)
        )
    )
    projects_stmt = select(Project).order_by(Project.id)
    if not show_stopped:
        projects_stmt = projects_stmt.where(Project.status != CANCELLED)
    projects = list(db.scalars(projects_stmt))
    # One snapshot for every card and every next step (item 9.7).
    snap = Snapshot(db, requests, projects)
    steps = orchestrator.next_steps(
        db, policy, agent_mode=agent_mode, risk_rules=risk_rules, snap=snap
    )
    items = {
        i.open_key: i
        for i in db.scalars(select(InboxItem).where(InboxItem.status == "open"))
        if i.open_key
    }
    actions = {
        a.open_key: a
        for a in db.scalars(
            select(OrchestratorAction).where(OrchestratorAction.status == "pending")
        )
        if a.open_key
    }
    owners = _owner_projects(db, steps)
    waiting: dict[str, list[Waiting]] = {}
    for step in steps:
        key = _card_key(step, owners)
        if key is not None:
            entry = waiting_for(policy, step, items.get(step.key), actions.get(step.key))
            waiting.setdefault(key, []).append(entry)

    clients = {row.id: row.name for row in db.execute(select(Client.id, Client.name))}
    ranks = _band_ranks(risk_rules)
    raiser_ids = {r.requested_by for r in requests}
    raisers = {
        row.id: row.display_name
        for row in db.execute(
            select(User.id, User.display_name).where(
                User.id.in_(raiser_ids), User.role == Role.PROJECT_MANAGER
            )
        )
    }
    found = [_request_card(snap, r, clients, raisers) for r in requests]
    by_card: dict[str, Project] = {}
    for project in projects:
        by_card[f"{PROJECT}-{project.id}"] = project
        # The go-ahead column is the orchestrator's own rule: a planning project whose next steps
        # include its gate has every go-ahead check met. (A project in delivery at the acceptance
        # gate stays in the Delivery column.)
        at_gate = any(
            w.step == "pass_gate" and w.subject_type == PROJECT
            for w in waiting.get(f"{PROJECT}-{project.id}", [])
        )
        found.append(_project_card(snap, project, clients, ranks, at_gate))
    simulated = set(db.scalars(select(Client.id).where(Client.simulated.is_(True))))
    for card in found:
        card.waiting = waiting.get(card.key, [])
        _moves(snap, card, by_card.get(card.key))
        card.waiting = grouped(card.waiting)
        card.client_simulated = card.client_id in simulated
    return found


# --- The board


def _matches(card: Card, filters: Filters) -> bool:
    if filters.client_id is not None and card.client_id != filters.client_id:
        return False
    if filters.project_manager is not None and card.project_manager != filters.project_manager:
        return False
    # The waiting filter follows `held_by`: a card waiting on a person and an agent is person-held.
    if filters.waiting == WAITING_PERSON and card.held_by != PERSON_HOLDER:
        return False
    if filters.waiting == WAITING_AGENT and card.held_by != AGENT_HOLDER:
        return False
    return True


def _sum(values: list[Decimal | None]) -> Decimal:
    return sum((v for v in values if v is not None), Decimal("0.00"))


def summarise(shown: list[Card]) -> Summary:
    """Counts per column over every shown card; the values and risks over live cards only."""
    live = [c for c in shown if not c.stopped]
    return Summary(
        counts={column: sum(1 for c in shown if c.column == column) for column in COLUMNS},
        planning_value=_sum([c.plan_total for c in live if c.column in (PLANNING, GO_AHEAD_GATE)]),
        delivery_value=_sum([c.plan_total for c in live if c.column == DELIVERY]),
        open_medium_high_risks=sum(c.open_medium_high_risks for c in live),
        decisions_waiting=sum(
            w.count for c in live for w in c.waiting if w.holder == PERSON_HOLDER
        ),
        stopped=len(shown) - len(live),
    )


def board(
    db: Session,
    policy: AutonomyPolicy,
    filters: Filters,
    *,
    agent_mode: str,
    risk_rules: RiskPolicy,
) -> Board:
    """The board under `filters`. The client and project manager choices come from every card,
    so a filter never hides its own options."""
    every = cards(
        db, policy, agent_mode=agent_mode, risk_rules=risk_rules, show_stopped=filters.show_stopped
    )
    shown = [c for c in every if _matches(c, filters)]
    columns: dict[str, list[Card]] = {column: [] for column in COLUMNS}
    for card in shown:
        columns[card.column].append(card)
    clients = sorted(
        {(c.client_id, c.client_name) for c in every if c.client_id is not None and c.client_name},
        key=lambda pair: (pair[1], pair[0]),
    )
    managers = sorted({c.project_manager for c in every if c.project_manager})
    return Board(columns, summarise(shown), clients, managers)
