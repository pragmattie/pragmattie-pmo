"""The decision log (item 8.2): one reader over every decision taken about a request or project.

Every decision a person or an agent takes is recorded where it happens: a row in the append-only
audit table, and for some, a row in the feature's own table too (a gate decision, a change
request's decision, a proposal event, a deliverable's answer, a published status report). This
module reads them where they are and maps each to one shape (`Decision`: when, kind, subject,
actor, actor kind, outcome, reason and source reference). Nothing is copied into a new table, and
nothing here writes.

- `AUDIT_RULES` maps each audit `agent` value, and each of its actions that is a decision, to a
  kind, plain words and an outcome. An action not listed (an edit, a refusal, a sign-in) is not a
  decision. `NOT_DECISIONS` names the audit agents none of whose rows are decisions, and why.
- `TABLES` says how each table is read: directly (the demo data records some decisions in a
  feature table with no audit row, so those are read from the table; a row the audit already
  records is skipped, so each decision appears once), through an audit agent, or not at all.
- A test fails when the code writes an audit agent value, or the models hold a table, that is not
  mapped here, so a new kind of decision can't be left out of the log by accident.

Who decided is a named person, an agent, the simulated client or the simulated ethics reviewer
(item 8.4, "Simulated ethics review", never a person), or "v1 governance" for decisions
imported from the earlier product (item 8.5, `app.imports.pragmattie_sync`). An imported decision
is a `v1_governance` audit row that keeps v1's time, actor and tier; it names its project by the
project's `import_key`, so it follows the project when a re-import replaces it. The demo data's
past decisions (item 8.6, `app.seed.history`) name their subject by its id, as a route's do, and
only the latest seed run's history rows are read (`app.audit.current_history`), so they name
the records as they are after the latest reset. Only decisions recorded as done (`ok`) count: a
refused attempt changed nothing.
"""

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import and_, false, or_, select
from sqlalchemy.orm import Session

from app.audit import current_history
from app.board import GATE_NAMES_BY_ID
from app.migrations_filter import table_name
from app.models import (
    AuditDecision,
    ChangeRequest,
    ClosureBenefit,
    ClosureReport,
    DeliverableAcceptance,
    GateDecision,
    Lesson,
    PlanDeliverable,
    Project,
    ProjectPlan,
    ProjectProposal,
    ProjectRequest,
    ProposalEvent,
    Risk,
    StatusReport,
    User,
)

PERSON, AGENT, SIMULATED, V1 = "person", "agent", "simulated", "v1"
ACTOR_KINDS = (PERSON, AGENT, SIMULATED, V1)
SIMULATED_SOURCE = "simulated"
SIMULATED_CLIENT = "Simulated client"
ETHICS_AGENT = "ethics_reviewer_agent"
SIMULATED_ETHICS = "Simulated ethics review"
V1_AGENT = "v1_governance"
V1_GOVERNANCE = "v1 governance"
# An imported project's gates are recorded as passed by v1's record, not decided here (item 8.5):
# their gate decision rows carry this in place of the gates file's digest.
V1_RECORD = "v1-record"
V1_GATE_WORDS = "Passed the {gate} in v1's record"

# Each kind of decision, in plain words (R12).
KINDS: dict[str, str] = {
    "request_decision": "Request approval or decline",
    "gate_decision": "Gate decision",
    "change_decision": "Change request decision",
    "proposal_approval": "Proposal approval",
    "proposal_sending": "Proposal sending",
    "client_answer": "Client's answer to the proposal",
    "risk_acceptance": "Risk acceptance",
    "risk_rejection": "Risk rejection",
    "risk_scoring": "Risk scoring",
    "risk_escalation": "Risk escalation",
    "report_publishing": "Status report publishing",
    "deliverable_acceptance": "Deliverable acceptance",
    "close_out_tick": "Close-out tick",
    "agent_draft": "Agent draft or suggestion",
    "agent_draft_review": "Agent draft accepted, edited or rejected",
    "agent_hold": "Agent step held",
    "ethics_review": "Ethics review",
    "ethics_objection": "Ethics objection answered or overruled",
    "high_impact_flag": "High-impact flag set or cleared",
    "v1_decision": "Decision by v1 governance",
}

SUBJECT_WORDS = {
    "request": "Request",
    "project": "Project",
    "risk": "Risk",
    "change_request": "Change request",
    "proposal": "Proposal",
    "status_report": "Status report",
    "plan_deliverable": "Deliverable",
    "deliverable": "Deliverable",
    "closure_report": "Closure report",
    "closure_benefit": "Benefit",
    "lesson": "Lesson",
    "project_plan": "Plan",
}
# The audit's names for a subject the log names otherwise.
SUBJECT_ALIASES = {"project_request": "request"}


@dataclass(frozen=True)
class Rule:
    """How one audit action reads in the log. `words` may name the `{gate}`; `when` narrows the
    rule to the rows it is true for (an edit that changed a risk's score, say)."""

    kind: str
    words: str
    outcome: str
    when: Callable[[AuditDecision], bool] | None = None


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int | None:
    """An id recorded as a number or a string of digits; None otherwise."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _scored(row: AuditDecision) -> bool:
    """A risk edit that changed its probability or impact: a person scored it."""
    before, after = _mapping(row.signals), _mapping(row.output)
    return bool(before) and any(before.get(k) != after.get(k) for k in ("probability", "impact"))


def _from_agent(row: AuditDecision) -> bool:
    """The subject was the agent's before this row: a suggested risk, a drafted lesson."""
    return _mapping(row.signals).get("source") == "agent"


DRAFT = Rule("agent_draft", "Drafted for a person to review", "proposed")
REVIEW, TICK, ANSWER = "agent_draft_review", "close_out_tick", "deliverable_acceptance"

AUDIT_RULES: dict[str, dict[str, Rule]] = {
    # The approval gate decides a request (`REQUEST_WORDS`); the other gates a project.
    "gate": {
        "gate_pass": Rule("gate_decision", "Passed the {gate}", "passed"),
        "gate_return": Rule("gate_decision", "Returned at the {gate}", "returned"),
        "gate_decline": Rule("gate_decision", "Declined at the {gate}", "declined"),
    },
    "change": {
        "change_approved": Rule("change_decision", "Approved the change request", "approved"),
        "change_rejected": Rule("change_decision", "Rejected the change request", "rejected"),
    },
    "proposal": {
        "approve": Rule("proposal_approval", "Approved the proposal", "approved"),
        "return": Rule("proposal_approval", "Returned the proposal for changes", "returned"),
        "sent": Rule("proposal_sending", "Recorded the approved proposal as sent", "sent"),
        "answer": Rule("client_answer", "Recorded the client's answer", "answered"),
        "confirm": Rule(REVIEW, "Confirmed a drafted section of the proposal", "accepted"),
    },
    "risk_register": {
        "accept": Rule("risk_acceptance", "Accepted the risk", "accepted"),
        "reject": Rule("risk_rejection", "Rejected the proposed risk", "rejected"),
        "escalate": Rule("risk_escalation", "Escalated the risk", "escalated"),
        "update": Rule("risk_scoring", "Scored the risk", "scored", _scored),
        "open": Rule(REVIEW, "Opened the risk the agent suggested", "accepted", _from_agent),
    },
    "status_report": {
        "published": Rule("report_publishing", "Published the status report", "published"),
        "withdrawn": Rule("report_publishing", "Withdrew the status report", "withdrawn"),
        "section_confirmed": Rule(REVIEW, "Confirmed a drafted report section", "accepted"),
    },
    "closure": {
        "section_confirmed": Rule(TICK, "Confirmed a closure report section", "confirmed"),
        "benefit_measured": Rule(TICK, "Recorded a benefit's measure", "measured"),
        "lesson_confirmed": Rule(REVIEW, "Confirmed a suggested lesson", "accepted", _from_agent),
        "lesson_edited": Rule(REVIEW, "Edited a suggested lesson", "edited", _from_agent),
        "lesson_discarded": Rule(REVIEW, "Discarded a suggested lesson", "rejected", _from_agent),
    },
    "project": {
        "confirm": Rule(REVIEW, "Confirmed the planner's draft", "accepted"),
    },
    "delivery": {
        "deliverable_accepted": Rule(ANSWER, "Recorded the deliverable accepted", "accepted"),
        "deliverable_not_accepted": Rule(
            ANSWER, "Recorded the deliverable not accepted", "not_accepted"
        ),
    },
    "simulated_client": {
        "deliverable_accepted": Rule(ANSWER, "Accepted the deliverable", "accepted"),
        "deliverable_not_accepted": Rule(ANSWER, "Did not accept the deliverable", "not_accepted"),
    },
    "orchestrator": {
        "hold": Rule("agent_hold", "Held an agent's step", "held"),
    },
    # The ethics review seat (item 8.4): a person's review, answer or overrule; the simulated
    # ethics reviewer's reviews are its own agent's rows, labelled simulated.
    "ethics_review": {
        "review": Rule("ethics_review", "Recorded the ethics review at the {gate}", "reviewed"),
        "objection_answered": Rule(
            "ethics_objection", "Answered an ethics review objection", "answered"
        ),
        "objection_overruled": Rule(
            "ethics_objection", "Overruled an ethics review objection", "overruled"
        ),
        # Item 9.6: one action sets or clears the flag; a cleared one reads `HIGH_IMPACT_CLEARED`.
        "high_impact_set": Rule(
            "high_impact_flag", "Flagged the work high-impact before the {gate}", "flagged"
        ),
    },
    "ethics_reviewer_agent": {
        "review": Rule("ethics_review", "Simulated ethics review at the {gate}", "reviewed"),
    },
    # Imported from v1's record (item 8.5); the row's own `summary` and `outcome` say more.
    V1_AGENT: {
        "v1_decision": Rule("v1_decision", "Decided by v1 governance", "decided"),
        "v1_approval": Rule("v1_decision", "Approval decided in v1", "decided"),
    },
    "intake_agent": {"draft": DRAFT},
    "planner_agent": {"draft_plan": DRAFT},
    "proposal_agent": {"draft": DRAFT},
    "status_report_agent": {"draft": DRAFT},
    "closure_agent": {"draft": DRAFT},
    "risk_agent": {
        "suggest": Rule("agent_draft", "Suggested risks for the project", "proposed"),
        "score": Rule("risk_scoring", "Suggested a score for the risk", "proposed"),
    },
}

# Audit agents none of whose rows are a decision about a request or project.
NOT_DECISIONS: dict[str, str] = {
    "auth": "sign-ins, sign-outs and account changes, not about a request or project",
    "seed": "demo data runs",
    "intake": "a request's edits and moves; it is decided at the approval gate (agent `gate`)",
    "agent_registry": "an admin switching an agent off or on (item 8.3), not about a request or "
    "project; shown on the Agents page and in the audit log",
    "v1_import": "a person's run of the PragMattie Sync import (item 8.5); the decisions it brings "
    "are `v1_governance` rows",
}

# A high-impact flag cleared rather than set (item 9.6): its words and outcome.
HIGH_IMPACT_CLEARED = ("Cleared the high-impact flag before the {gate}", "cleared")

# Outcomes a gate gives a request, in the request's words.
REQUEST_WORDS = {
    "gate_pass": ("Approved the request", "approved"),
    "gate_return": ("Returned the request to draft", "returned"),
    "gate_decline": ("Declined the request", "declined"),
}

# How each table is read. `direct`: read from the table, skipping rows the audit records; `audit
# <agent>`: its decisions are that agent's audit rows; `none`: it holds no decisions.
DIRECT = "direct"
_HOW_READ = {
    "pmo_audit": DIRECT,
    "gate_decisions": DIRECT,
    "change_requests": DIRECT,
    "proposal_events": DIRECT,
    "deliverable_acceptances": DIRECT,
    "status_reports": DIRECT,
    "risks": "audit risk_register",
    "closure_reports": "audit closure",
    "closure_benefits": "audit closure",
    "lessons": "audit closure",
    "project_plans": "audit project",
    "plan_milestones": "audit project",
    "plan_deliverables": "audit project",
    "plan_estimate_lines": "audit project",
    "project_proposals": "audit proposal",
    "proposal_versions": "audit proposal",
    "orchestrator_actions": "audit orchestrator",
    "project_baselines": "audit gate",
    "value_cases": "none: confirmed by a person before the approval gate decides the request",
    "readiness_checks": "none: recorded before the approval gate decides the request",
    "readiness_actions": "none: actions for the readiness check",
    "value_case_benefits": "none: part of the value case",
    "project_requests": "none: decided at the approval gate",
    "projects": "none",
    "clients": "none",
    "users": "none",
    "revoked_tokens": "none",
    "project_briefs": "none",
    "project_stakeholders": "none",
    "project_assumptions": "none",
    "project_spend": "none: figures, not decisions",
    "status_report_reads": "none: a sponsor opening a report",
    "inbox_items": "none: what waits on a person",
    "orchestrator_leases": "none",
    "agent_switches": "none: an agent's off switch; each change is an `agent_registry` audit row",
    "ethics_reviews": "audit ethics_review",
    "pmo_seed_runs": "none: which demo-data seed run is current; each run is a `seed` audit row",
}
TABLES: dict[str, str] = {table_name(name): how for name, how in _HOW_READ.items()}


@dataclass
class Decision:
    when: datetime
    kind: str
    summary: str
    subject_type: str
    subject_id: str
    actor: str
    actor_kind: str
    outcome: str
    reason: str | None
    source_ref: str
    project_id: int | None = None
    project_name: str | None = None
    request_id: int | None = None
    record: dict[str, Any] = field(default_factory=dict)
    # A person's role, from their user row (item 11.5); None for anyone else.
    actor_role: str | None = None
    # Not shown: the person to name, and the order among decisions taken in the same instant.
    actor_user_id: int | None = None
    rank: tuple[int, int] = (0, 0)
    # A proposal decision's event, which holds the reason the person gave.
    event_id: int | None = None
    # An imported decision's project, by its `import_key` (item 8.5).
    import_key: str | None = None

    @property
    def kind_title(self) -> str:
        return KINDS[self.kind]

    @property
    def subject_title(self) -> str:
        words = SUBJECT_WORDS.get(self.subject_type, self.subject_type.replace("_", " ").title())
        return f"{words} {self.subject_id}"


@dataclass(frozen=True)
class Filters:
    project_id: int | None = None
    kind: str | None = None
    who: str | None = None
    outcome: str | None = None
    date_from: date | None = None
    date_to: date | None = None


def outcomes() -> list[str]:
    """Every outcome a decision can have, sorted."""
    found = {r.outcome for rules in AUDIT_RULES.values() for r in rules.values()}
    found |= {outcome for _, outcome in REQUEST_WORDS.values()}
    found |= {"accepted", "declined", "not_accepted"}  # a client's answers
    found.add(HIGH_IMPACT_CLEARED[1])
    found |= set(V1_OUTCOMES)
    return sorted(found)


def outcome_title(outcome: str) -> str:
    return outcome.replace("_", " ").capitalize()


# --- Reading the audit


def _rule(row: AuditDecision) -> Rule | None:
    """The rule a done (`ok`) audit row is a decision under, or None."""
    action = _mapping(row.action_taken).get("action")
    if row.status != "ok" or not isinstance(action, str):
        return None
    rule = AUDIT_RULES.get(row.agent, {}).get(action)
    if rule is None or (rule.when is not None and not rule.when(row)):
        return None
    return rule


def _changes(before: Any, after: Any) -> dict[str, Any] | None:
    """What a person's decision changed: each top-level value that differs."""
    before, after = _mapping(before), _mapping(after)
    if not before and not after:
        return None
    keys = sorted(set(before) | set(after))
    return {
        k: {"from": before.get(k), "to": after.get(k)}
        for k in keys
        if before.get(k) != after.get(k)
    }


def _audit_record(row: AuditDecision, person: bool) -> dict[str, Any]:
    return {
        "inputs": row.signals,
        "output": row.output,
        "changes": _changes(row.signals, row.output) if person else None,
        "model": row.model,
        "prompt_version": row.prompt_version,
        "input_tokens": row.input_tokens,
        "output_tokens": row.output_tokens,
        "cost_usd": row.cost_usd,
    }


# The outcomes an imported v1 decision may give; any other is shown as `decided`.
V1_OUTCOMES = ("approved", "rejected", "passed", "decided")


def _actor(row: AuditDecision) -> tuple[str, str]:
    """Who took the decision on an audit row, and what kind of actor: (name, kind). A person's
    name is filled in later from `actor_user_id`."""
    action = _mapping(row.action_taken)
    if action.get("source") == SIMULATED_SOURCE or row.agent == "simulated_client":
        return SIMULATED_CLIENT, SIMULATED
    if row.agent == ETHICS_AGENT:  # item 8.4: never a person
        return SIMULATED_ETHICS, SIMULATED
    if row.agent == V1_AGENT:  # item 8.5: v1's own actor is in the summary and the record
        return V1_GOVERNANCE, V1
    if row.actor_user_id is not None:
        return "", PERSON
    by = action.get("by")
    name = by if isinstance(by, str) and by else row.agent
    return name.replace("_", " ").capitalize(), AGENT


def _audit_reason(row: AuditDecision) -> str | None:
    action, output = _mapping(row.action_taken), _mapping(row.output)
    for value in (
        action.get("reason"),
        _mapping(output.get("acceptance")).get("note"),
        output.get("withdrawn_reason"),
    ):
        if isinstance(value, str) and value:
            return value
    return None


def _project_hint(row: AuditDecision, subject_type: str) -> int | None:
    """The project an audit row names itself, if it does."""
    action = _mapping(row.action_taken)
    for value in (
        action.get("project_id"),
        _mapping(action.get("created")).get("project_id"),
        _mapping(row.output).get("project_id"),
        _mapping(row.signals).get("project_id"),
    ):
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    if subject_type == "project" and row.subject_id.isdigit():
        return int(row.subject_id)
    return None


def _from_audit_row(row: AuditDecision, rule: Rule) -> Decision:
    action = _mapping(row.action_taken).get("action")
    subject_type = SUBJECT_ALIASES.get(row.subject_type, row.subject_type)
    words, outcome, kind = rule.words, rule.outcome, rule.kind
    if row.agent == "gate" and subject_type == "request" and action in REQUEST_WORDS:
        kind = "request_decision"
        words, outcome = REQUEST_WORDS[action]
    if kind == "high_impact_flag" and _mapping(row.output).get("high_impact") is False:
        words, outcome = HIGH_IMPACT_CLEARED
    if kind == "client_answer":
        answered = _mapping(row.action_taken).get("to")
        outcome = answered if isinstance(answered, str) and answered else outcome
    gate = _mapping(row.action_taken).get("gate")
    words = words.format(gate=GATE_NAMES_BY_ID.get(gate, "gate") if isinstance(gate, str) else "")
    if kind == "ethics_review":
        said = _mapping(row.action_taken).get("outcome")
        words += ": objections raised" if said == "objections" else ": no objection"
    import_key = None
    if row.agent == V1_AGENT:
        action_taken = _mapping(row.action_taken)
        said, summary = action_taken.get("outcome"), action_taken.get("summary")
        outcome = said if said in V1_OUTCOMES else outcome
        words = summary if isinstance(summary, str) and summary else words
        key = action_taken.get("import_key")
        import_key = key if isinstance(key, str) else None
    name, actor_kind = _actor(row)
    numbered = subject_type == "request" and row.subject_id.isdigit()
    return Decision(
        when=row.created_at,
        kind=kind,
        summary=words,
        subject_type=subject_type,
        subject_id=row.subject_id,
        actor=name,
        actor_kind=actor_kind,
        outcome=outcome,
        reason=_audit_reason(row),
        source_ref=f"audit:{row.id}",
        project_id=_project_hint(row, subject_type),
        request_id=int(row.subject_id) if numbered else None,
        record=_audit_record(row, actor_kind == PERSON),
        actor_user_id=row.actor_user_id if actor_kind == PERSON else None,
        rank=(0, row.id),
        event_id=_int(_mapping(row.action_taken).get("event_id")),
        import_key=import_key,
    )


def from_audit(row: AuditDecision) -> Decision | None:
    """The decision an audit row records in the log, or None when it isn't one. The Agents page
    (item 8.3) uses it to link an agent's run to its entry."""
    rule = _rule(row)
    return _from_audit_row(row, rule) if rule is not None else None


@dataclass
class _Recorded:
    """The feature-table rows the audit already records, so they are read once."""

    gate_decisions: set[int] = field(default_factory=set)
    changes: set[int] = field(default_factory=set)
    events: set[int] = field(default_factory=set)
    acceptances: set[int] = field(default_factory=set)
    published: set[int] = field(default_factory=set)


def _note_recorded(row: AuditDecision, recorded: _Recorded) -> None:
    action = _mapping(row.action_taken)
    name = action.get("action")

    def add(into: set[int], value: Any) -> None:
        found = _int(value)
        if found is not None:
            into.add(found)

    if row.agent == "gate":
        add(recorded.gate_decisions, action.get("decision_id"))
    elif row.agent == "change" and name in ("change_approved", "change_rejected"):
        add(recorded.changes, row.subject_id)
    elif row.agent == "proposal":
        add(recorded.events, action.get("event_id"))
    elif name in ("deliverable_accepted", "deliverable_not_accepted"):
        add(recorded.acceptances, _mapping(_mapping(row.output).get("acceptance")).get("id"))
    elif row.agent == "status_report" and name == "published":
        add(recorded.published, row.subject_id)


@dataclass
class _Query:
    """One read of the log: the filters, the projects it may show (None for all), and the filter
    keeping the current seed run's history rows (worked out once)."""

    db: Session
    filters: Filters
    allowed: set[int] | None
    history: Any


@dataclass
class _Entry:
    """A decision found, before it is built: what orders it, and how to build it. Only the
    entries on the page are built."""

    when: datetime
    rank: tuple[int, int]
    ref: str  # the decision's `source_ref`
    make: Callable[[], Decision]


def _allowed(filters: Filters, projects: Collection[int] | None) -> set[int] | None:
    """The projects the log may show: the scope and the project filter together."""
    if projects is None:
        return None if filters.project_id is None else {filters.project_id}
    own = set(projects)
    return own if filters.project_id is None else own & {filters.project_id}


def _dates(column: Any, filters: Filters) -> list[Any]:
    """The date range as conditions on `column` (`date_to` inclusive)."""
    found = []
    if filters.date_from is not None:
        found.append(column >= datetime.combine(filters.date_from, time()))
    if filters.date_to is not None:
        found.append(column < datetime.combine(filters.date_to + timedelta(days=1), time()))
    return found


def _may_give(agent: str, action: str, rule: Rule, filters: Filters) -> bool:
    """Whether an audit action can give a decision of the filtered kind and outcome."""
    kinds, outcomes = {rule.kind}, {rule.outcome}
    if agent == "gate" and action in REQUEST_WORDS:
        kinds.add("request_decision")
        outcomes.add(REQUEST_WORDS[action][1])
    if agent == V1_AGENT:
        outcomes |= set(V1_OUTCOMES)
    if rule.kind == "high_impact_flag":
        outcomes.add(HIGH_IMPACT_CLEARED[1])
    any_outcome = rule.kind == "client_answer"  # the client's answer is its own outcome
    return (filters.kind is None or filters.kind in kinds) and (
        filters.outcome is None or any_outcome or filters.outcome in outcomes
    )


def _audit(q: _Query) -> list[_Entry]:
    """The audit's decisions. Kind, outcome and dates narrow the rows read, by agent and action;
    the rest is read from the row: its rule's `when`, who decided, and its project (from the row
    or its subject), so those filter here, and each matching row is built to be counted."""
    wanted: dict[str, list[str]] = {}
    for agent, rules in AUDIT_RULES.items():
        for action, rule in rules.items():
            if _may_give(agent, action, rule, q.filters):
                wanted.setdefault(agent, []).append(action)
    if not wanted:
        return []
    action = AuditDecision.action_taken["action"].as_string()
    stmt = select(AuditDecision).where(
        AuditDecision.status == "ok",
        or_(*(and_(AuditDecision.agent == a, action.in_(acts)) for a, acts in wanted.items())),
        q.history,
        *_dates(AuditDecision.created_at, q.filters),
    )
    found = [d for row in q.db.scalars(stmt) if (d := from_audit(row)) is not None]
    if q.allowed is not None:
        _fill_projects(q.db, found)
    return [
        _Entry(d.when, d.rank, d.source_ref, lambda d=d: d)
        for d in found
        if _matches(d, q.filters, q.allowed)
    ]


def _recorded(q: _Query, agents: tuple[str, ...], subjects: Iterable[int]) -> _Recorded:
    """The feature-table rows the audit already records, among those about `subjects`. Each
    writer's audit row names the table row's subject (the gate decision's request or project,
    the change request, the proposal, the deliverable, the report), so only those are read."""
    recorded = _Recorded()
    ids = sorted({str(s) for s in subjects})
    if not ids:
        return recorded
    stmt = select(
        AuditDecision.agent,
        AuditDecision.subject_id,
        AuditDecision.action_taken,
        AuditDecision.output,
    ).where(
        AuditDecision.agent.in_(agents),
        AuditDecision.status == "ok",
        AuditDecision.subject_id.in_(ids),
        q.history,
    )
    for row in q.db.execute(stmt):
        _note_recorded(row, recorded)
    return recorded


# --- Reading the feature tables (decisions with no audit row, such as the demo data's)
#
# Each table's filter is exact in SQL (project, kind, outcome, who and dates), so only matching
# rows are read. A row the audit records is then dropped, and the rest are counted unbuilt.


def _raw_outcomes(given: dict[str, str], wanted: str) -> set[str]:
    """The stored outcomes that read as `wanted`: those mapped to it, and itself when unmapped."""
    found = {raw for raw, outcome in given.items() if outcome == wanted}
    return found | ({wanted} if wanted not in given else set())


def _who_of(user_column: Any, source_column: Any, who: str) -> Any:
    """A person's or the simulated client's row, as `_person` reads it."""
    simulated = or_(source_column == SIMULATED_SOURCE, user_column.is_(None))
    return {SIMULATED: simulated, PERSON: ~simulated}.get(who, false())


def _person(user_id: int | None, source: str | None = None) -> tuple[str, str, int | None]:
    if source == SIMULATED_SOURCE or user_id is None:
        return SIMULATED_CLIENT, SIMULATED, None
    return "", PERSON, user_id


REQUEST_OUTCOMES = {action.removeprefix("gate_"): out for action, (_, out) in REQUEST_WORDS.items()}
GATE_OUTCOMES = {
    action.removeprefix("gate_"): r.outcome for action, r in AUDIT_RULES["gate"].items()
}


def _gate_decisions(q: _Query) -> list[_Entry]:
    f, row = q.filters, GateDecision
    request = row.subject_type == "request"
    where = _dates(row.created_at, f)
    if f.kind is not None:
        kinds = {"request_decision": request, "gate_decision": ~request}
        if f.kind not in kinds:
            return []
        where.append(kinds[f.kind])
    if f.outcome is not None:
        where.append(
            or_(
                and_(request, row.outcome.in_(_raw_outcomes(REQUEST_OUTCOMES, f.outcome))),
                and_(~request, row.outcome.in_(_raw_outcomes(GATE_OUTCOMES, f.outcome))),
            )
        )
    if f.who is not None:
        v1 = row.policy_version == V1_RECORD
        where.append({V1: v1, PERSON: ~v1}.get(f.who, false()))
    if q.allowed is not None:
        # A gate decides a request or a project; a request's project is the request's.
        requests = select(ProjectRequest.id).where(ProjectRequest.project_id.in_(q.allowed))
        where.append(
            or_(
                and_(row.subject_type == "project", row.subject_id.in_(q.allowed)),
                and_(request, row.subject_id.in_(requests)),
            )
        )
    rows = list(q.db.scalars(select(row).where(*where)))
    recorded = _recorded(q, ("gate",), (r.subject_id for r in rows)).gate_decisions
    return [
        _Entry(r.created_at, (1, r.id), f"gate_decisions:{r.id}", lambda r=r: _gate_decision(r))
        for r in rows
        if r.id not in recorded
    ]


def _gate_decision(row: GateDecision) -> Decision:
    action = f"gate_{row.outcome}"
    if row.subject_type == "request":
        kind = "request_decision"
        words, outcome = REQUEST_WORDS.get(action, ("Decided the request", row.outcome))
    else:
        kind = "gate_decision"
        rule = AUDIT_RULES["gate"].get(action)
        words = rule.words if rule else "Decided at the {gate}"
        if row.policy_version == V1_RECORD:
            words = V1_GATE_WORDS
        words = words.format(gate=GATE_NAMES_BY_ID.get(row.gate_id, "gate"))
        outcome = rule.outcome if rule else row.outcome
    v1 = row.policy_version == V1_RECORD
    return Decision(
        when=row.created_at,
        kind=kind,
        summary=words,
        subject_type=row.subject_type,
        subject_id=str(row.subject_id),
        actor=V1_GOVERNANCE if v1 else "",
        actor_kind=V1 if v1 else PERSON,
        outcome=outcome,
        reason=row.reason,
        source_ref=f"gate_decisions:{row.id}",
        project_id=row.subject_id if row.subject_type == "project" else None,
        request_id=row.subject_id if row.subject_type == "request" else None,
        record=_table_record({"criteria": row.criteria}),
        actor_user_id=None if v1 else row.decided_by,
        rank=(1, row.id),
    )


CHANGE_STATUSES = ("approved", "rejected")


def _change_decisions(q: _Query) -> list[_Entry]:
    f, row = q.filters, ChangeRequest
    if f.kind not in (None, "change_decision") or f.who not in (None, PERSON):
        return []
    statuses = CHANGE_STATUSES if f.outcome is None else {f.outcome} & set(CHANGE_STATUSES)
    where = [
        row.decided_by.is_not(None),
        row.decided_at.is_not(None),
        row.status.in_(statuses),
        *_dates(row.decided_at, f),
    ]
    if q.allowed is not None:
        where.append(row.project_id.in_(q.allowed))
    rows = list(q.db.scalars(select(row).where(*where))) if statuses else []
    recorded = _recorded(q, ("change",), (r.id for r in rows)).changes
    return [
        _Entry(r.decided_at, (2, r.id), f"change_requests:{r.id}", lambda r=r: _change_decision(r))
        for r in rows
        if r.id not in recorded
    ]


def _change_decision(row: ChangeRequest) -> Decision:
    rule = AUDIT_RULES["change"][f"change_{row.status}"]
    return Decision(
        when=row.decided_at,
        kind=rule.kind,
        summary=rule.words,
        subject_type="change_request",
        subject_id=str(row.id),
        actor="",
        actor_kind=PERSON,
        outcome=rule.outcome,
        reason=row.decision_reason,
        source_ref=f"change_requests:{row.id}",
        project_id=row.project_id,
        record=_table_record({"title": row.title, "changes": row.changes}),
        actor_user_id=row.decided_by,
        rank=(2, row.id),
    )


EVENT_KINDS = ("approve", "return", "sent", "answer")


def _proposal_events(q: _Query) -> list[_Entry]:
    f, event = q.filters, ProposalEvent
    rules = AUDIT_RULES["proposal"]
    kinds = [k for k in EVENT_KINDS if f.kind in (None, rules[k].kind)]
    where = [event.kind.in_(kinds), *_dates(event.created_at, f)]
    if f.outcome is not None:
        # The client's answer reads as the answer given, or `answered` when none is recorded.
        unanswered = or_(event.answer.is_(None), event.answer == "")
        answered = event.answer == f.outcome
        if f.outcome == rules["answer"].outcome:
            answered = or_(answered, unanswered)
        fixed = [k for k in EVENT_KINDS if k != "answer" and rules[k].outcome == f.outcome]
        where.append(or_(event.kind.in_(fixed), and_(event.kind == "answer", answered)))
    if f.who is not None:
        where.append(_who_of(event.actor_user_id, event.source, f.who))
    if q.allowed is not None:
        where.append(ProjectProposal.project_id.in_(q.allowed))
    stmt = (
        select(event, ProjectProposal.project_id)
        .join(ProjectProposal, ProjectProposal.id == event.proposal_id)
        .where(*where)
    )
    rows = q.db.execute(stmt).all() if kinds else []
    recorded = _recorded(q, ("proposal",), (e.proposal_id for e, _ in rows)).events
    return [
        _Entry(
            e.created_at,
            (3, e.id),
            f"proposal_events:{e.id}",
            lambda e=e, p=p: _proposal_event(e, p),
        )
        for e, p in rows
        if e.id not in recorded
    ]


def _proposal_event(event: ProposalEvent, project_id: int) -> Decision:
    rule = AUDIT_RULES["proposal"][event.kind]
    name, actor_kind, user_id = _person(event.actor_user_id, event.source)
    outcome = event.answer if event.kind == "answer" and event.answer else rule.outcome
    return Decision(
        when=event.created_at,
        kind=rule.kind,
        summary=rule.words,
        subject_type="proposal",
        subject_id=str(event.proposal_id),
        actor=name,
        actor_kind=actor_kind,
        outcome=outcome,
        reason=event.reason or event.note,
        source_ref=f"proposal_events:{event.id}",
        project_id=project_id,
        record=_table_record(
            {"sent_to": event.sent_to, "sent_on": event.sent_on, "means": event.means}
        ),
        actor_user_id=user_id,
        rank=(3, event.id),
    )


def _acceptances(q: _Query) -> list[_Entry]:
    f, row = q.filters, DeliverableAcceptance
    if f.kind not in (None, ANSWER):
        return []
    where = [row.kind == "answer", *_dates(row.created_at, f)]
    if f.outcome is not None:
        accepted = row.answer == "accepted"
        not_accepted = or_(row.answer.is_(None), row.answer != "accepted")
        where.append({"accepted": accepted, "not_accepted": not_accepted}.get(f.outcome, false()))
    if f.who is not None:
        where.append(_who_of(row.recorded_by, row.source, f.who))
    if q.allowed is not None:
        where.append(row.project_id.in_(q.allowed))
    rows = list(q.db.scalars(select(row).where(*where)))
    agents = ("delivery", "simulated_client")
    recorded = _recorded(q, agents, (r.deliverable_id for r in rows)).acceptances
    return [
        _Entry(
            r.created_at, (4, r.id), f"deliverable_acceptances:{r.id}", lambda r=r: _acceptance(r)
        )
        for r in rows
        if r.id not in recorded
    ]


def _acceptance(row: DeliverableAcceptance) -> Decision:
    accepted = row.answer == "accepted"
    name, actor_kind, user_id = _person(row.recorded_by, row.source)
    agent = "simulated_client" if actor_kind == SIMULATED else "delivery"
    action = "deliverable_accepted" if accepted else "deliverable_not_accepted"
    rule = AUDIT_RULES[agent][action]
    return Decision(
        when=row.created_at,
        kind=rule.kind,
        summary=rule.words,
        subject_type="plan_deliverable",
        subject_id=str(row.deliverable_id),
        actor=name,
        actor_kind=actor_kind,
        outcome=rule.outcome,
        reason=row.note,
        source_ref=f"deliverable_acceptances:{row.id}",
        project_id=row.project_id,
        record=_table_record(
            {"deliverable": row.deliverable_name, "round": row.round, "missing": row.missing}
        ),
        actor_user_id=user_id,
        rank=(4, row.id),
    )


def _published_reports(q: _Query) -> list[_Entry]:
    f, row = q.filters, StatusReport
    rule = AUDIT_RULES["status_report"]["published"]
    if f.kind not in (None, rule.kind) or f.outcome not in (None, rule.outcome):
        return []
    if f.who not in (None, PERSON):
        return []
    where = [row.published_by.is_not(None), row.published_at.is_not(None)]
    where += _dates(row.published_at, f)
    if q.allowed is not None:
        where.append(row.project_id.in_(q.allowed))
    rows = list(q.db.scalars(select(row).where(*where)))
    recorded = _recorded(q, ("status_report",), (r.id for r in rows)).published
    return [
        _Entry(
            r.published_at, (5, r.id), f"status_reports:{r.id}", lambda r=r: _published_report(r)
        )
        for r in rows
        if r.id not in recorded
    ]


def _published_report(row: StatusReport) -> Decision:
    rule = AUDIT_RULES["status_report"]["published"]
    return Decision(
        when=row.published_at,
        kind=rule.kind,
        summary=rule.words,
        subject_type="status_report",
        subject_id=str(row.id),
        actor="",
        actor_kind=PERSON,
        outcome=rule.outcome,
        reason=None,
        source_ref=f"status_reports:{row.id}",
        project_id=row.project_id,
        record=_table_record({"period_start": row.period_start, "period_end": row.period_end}),
        actor_user_id=row.published_by,
        rank=(5, row.id),
    )


def _table_record(output: dict[str, Any]) -> dict[str, Any]:
    shown = {k: v.isoformat() if isinstance(v, date) else v for k, v in output.items()}
    return {
        "inputs": None,
        "output": shown,
        "changes": None,
        "model": None,
        "prompt_version": None,
        "input_tokens": None,
        "output_tokens": None,
        "cost_usd": None,
    }


# --- Names and projects

# The table holding each subject that names its project, for a decision that doesn't say. A
# deliverable names it through its plan.
PROJECT_OF = {
    "request": ProjectRequest,
    "risk": Risk,
    "status_report": StatusReport,
    "proposal": ProjectProposal,
    "change_request": ChangeRequest,
    "closure_report": ClosureReport,
    "closure_benefit": ClosureBenefit,
    "lesson": Lesson,
    "project_plan": ProjectPlan,
    "deliverable": PlanDeliverable,
}


def _owners_stmt(subject_type: str, ids: set[int]):
    model = PROJECT_OF[subject_type]
    if model is PlanDeliverable:
        stmt = select(model.id, ProjectPlan.project_id).join(
            ProjectPlan, model.plan_id == ProjectPlan.id
        )
    else:
        stmt = select(model.id, model.project_id)
    return stmt.where(model.id.in_(ids))


def _fill_projects(db: Session, found: list[Decision]) -> None:
    """Each decision's project: from its subject when it doesn't name one, and an imported
    decision's from its `import_key`."""
    wanted: dict[str, set[int]] = {}
    for d in found:
        if d.project_id is None and d.subject_type in PROJECT_OF and d.subject_id.isdigit():
            wanted.setdefault(d.subject_type, set()).add(int(d.subject_id))
    owners: dict[tuple[str, int], int | None] = {}
    for subject_type, ids in wanted.items():
        rows = db.execute(_owners_stmt(subject_type, ids)).all()
        owners.update({(subject_type, id_): project for id_, project in rows})
    for d in found:
        if d.project_id is None and d.subject_id.isdigit():
            d.project_id = owners.get((d.subject_type, int(d.subject_id)))
    keys = {d.import_key for d in found if d.import_key is not None}
    if keys:
        stmt = select(Project.import_key, Project.id).where(Project.import_key.in_(keys))
        imported = dict(db.execute(stmt).all())
        for d in found:
            if d.import_key is not None:
                d.project_id = imported.get(d.import_key)


def _fill_in(db: Session, found: list[Decision]) -> None:
    """Each decision's project, project name and person's name and role."""
    _fill_projects(db, found)
    project_ids = {d.project_id for d in found if d.project_id is not None}
    names: dict[int, str] = {}
    if project_ids:
        stmt = select(Project.id, Project.name).where(Project.id.in_(project_ids))
        names = dict(db.execute(stmt).all())
    user_ids = {d.actor_user_id for d in found if d.actor_user_id is not None}
    people: dict[int, tuple[str, str]] = {}
    if user_ids:
        stmt = select(User.id, User.display_name, User.role).where(User.id.in_(user_ids))
        people = {id_: (name, role) for id_, name, role in db.execute(stmt).all()}
    event_ids = {d.event_id for d in found if d.event_id is not None and d.reason is None}
    reasons: dict[int, str | None] = {}
    if event_ids:
        stmt = select(ProposalEvent.id, ProposalEvent.reason, ProposalEvent.note).where(
            ProposalEvent.id.in_(event_ids)
        )
        reasons = {id_: reason or note for id_, reason, note in db.execute(stmt).all()}
    for d in found:
        d.project_name = names.get(d.project_id) if d.project_id is not None else None
        if d.actor_kind == PERSON:
            name, d.actor_role = people.get(d.actor_user_id, (None, None))
            d.actor = name or f"Person {d.actor_user_id}"
        if d.reason is None and d.event_id is not None:
            d.reason = reasons.get(d.event_id)


# --- The log


def _matches(d: Decision, filters: Filters, projects: Collection[int] | None) -> bool:
    if projects is not None and d.project_id not in projects:
        return False
    if filters.project_id is not None and d.project_id != filters.project_id:
        return False
    if filters.kind is not None and d.kind != filters.kind:
        return False
    if filters.who is not None and d.actor_kind != filters.who:
        return False
    if filters.outcome is not None and d.outcome != filters.outcome:
        return False
    if filters.date_from is not None and d.when < datetime.combine(filters.date_from, time()):
        return False
    end = filters.date_to
    return end is None or d.when < datetime.combine(end + timedelta(days=1), time())


SOURCES = (
    _audit,
    _gate_decisions,
    _change_decisions,
    _proposal_events,
    _acceptances,
    _published_reports,
)


def _entries(
    db: Session, filters: Filters | None, projects: Collection[int] | None
) -> list[_Entry]:
    """Every decision matching `filters`, newest first (ties in a stable order), unbuilt. Each
    source reads only its matching rows; the merge and the order are here."""
    filters = filters or Filters()
    q = _Query(db, filters, _allowed(filters, projects), current_history(db))
    found = [entry for source in SOURCES for entry in source(q)]
    found.sort(key=lambda e: (e.when, e.rank), reverse=True)
    return found


def page(
    db: Session,
    filters: Filters | None = None,
    projects: Collection[int] | None = None,
    *,
    limit: int,
    offset: int = 0,
) -> tuple[list[Decision], int]:
    """One page of the decisions `read` gives, and how many there are in all. Only the page's
    decisions are built and named."""
    found = _entries(db, filters, projects)
    return _page(db, found, offset, limit), len(found)


def page_at(
    db: Session,
    ref: str,
    filters: Filters | None = None,
    projects: Collection[int] | None = None,
    *,
    limit: int,
) -> tuple[list[Decision], int, int | None]:
    """The page holding the decision `ref` (a `source_ref`) under `filters` and `projects`, how
    many decisions there are, and the page's offset. When `ref` isn't among them (unknown, out
    of scope or filtered out) the first page, and None for the offset."""
    found = _entries(db, filters, projects)
    index = next((i for i, entry in enumerate(found) if entry.ref == ref), None)
    offset = None if index is None else (index // limit) * limit
    return _page(db, found, offset or 0, limit), len(found), offset


def _page(db: Session, found: list[_Entry], offset: int, limit: int) -> list[Decision]:
    shown = [entry.make() for entry in found[offset : offset + limit]]
    _fill_in(db, shown)
    return shown


def read(
    db: Session, filters: Filters | None = None, projects: Collection[int] | None = None
) -> list[Decision]:
    """Every decision matching `filters`, newest first (ties in a stable order). `projects`
    limits the log to those projects' decisions (a sponsor's or project manager's own); None
    reads them all."""
    shown = [entry.make() for entry in _entries(db, filters, projects)]
    _fill_in(db, shown)
    return shown


def own_projects(db: Session, user: User) -> set[int]:
    """The projects whose sponsor or project manager `user` is."""
    stmt = select(Project.id).where(
        (Project.sponsor_user_id == user.id) | (Project.pm_user_id == user.id)
    )
    return set(db.scalars(stmt))
