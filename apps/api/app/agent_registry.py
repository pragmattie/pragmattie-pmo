"""The agent registry and off switch (item 8.3): what agents run here, what each may do alone, who
owns it, what it has done, and how to stop it (R2, R4, R5).

- **Purpose and owner** come from the autonomy policy's `agents` section (`app.policy`); an agent
  the file doesn't give one to has None.
- **Mode:** `on`, `off_by_policy` (the file sets `enabled: false`) or `switched_off` (an admin
  switched it off here). The switch can only turn an agent off: `effective_autonomy` gives every
  caller of the orchestrator's rules the policy with each agent enabled only when the file *and*
  its switch say so, so a switched-off agent's steps go to their `who` on the next pass, exactly
  as when the file disables it.
- **Limits:** every step the code lets the agent take, with the step's mode, window and `who` as
  the file sets them, and the steps a person always decides (R1).
- **Run history** is read from the agent's own audit rows (R5): every row with its name is one
  run, `error` rows are failures, tokens and cost are their sums. Holds are the orchestrator's
  `hold` rows on a step the agent may take. Nothing is copied. Of the demo data's seeded history
  (item 8.6), only the latest seed run's rows count (`app.audit.current_history`).
- **A switch** updates the agent's row in `agent_switches` and adds one audit row (agent
  `agent_registry`) with the person, the reason, and before and after. It carries the mode the
  admin saw; when another admin has changed it since (or both make the agent's first switch at
  once, and the other's row lands first), it raises `SwitchConflict` and writes nothing.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from types import MappingProxyType

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import autonomy, decisions
from app.audit import current_history, next_attempt, record_decision
from app.autonomy import AutonomyPolicy
from app.config import Settings
from app.models import AgentSwitch, AuditDecision, User, utcnow

ON, OFF_BY_POLICY, SWITCHED_OFF = "on", "off_by_policy", "switched_off"
REGISTRY_AGENT = "agent_registry"
SUBJECT_TYPE = "agent"
ORCHESTRATOR = "orchestrator"
WINDOWS = (7, 30)
RECENT_RUNS = 20


class SwitchRefused(Exception):
    """The policy disables the agent, so the switch can't turn it on."""


class SwitchConflict(Exception):
    """The agent's mode isn't the one the admin saw: someone switched it in the meantime."""

    def __init__(self, current_mode: str, changed_by: str | None):
        super().__init__(current_mode)
        self.current_mode = current_mode
        self.changed_by = changed_by  # the person who switched it last, or None


def switches(db: Session) -> dict[str, AgentSwitch]:
    """Every agent's switch row, by name. An agent with no row is on."""
    return {row.name: row for row in db.scalars(select(AgentSwitch))}


def switched_on(db: Session) -> dict[str, bool]:
    rows = switches(db)
    return {name: rows[name].switched_on if name in rows else True for name in autonomy.AGENTS}


def effective_autonomy(db: Session, policy: AutonomyPolicy) -> AutonomyPolicy:
    """`policy` with each agent enabled only when the file enables it and no admin has switched
    it off. Everything that reads next steps (the orchestrator's pass, the inbox, the board, the
    portfolio) uses this, so the switch reads the same everywhere."""
    on = switched_on(db)
    enabled = {name: allowed and on.get(name, True) for name, allowed in policy.enabled.items()}
    return replace(policy, enabled=MappingProxyType(enabled))


def mode(policy: AutonomyPolicy, switch: AgentSwitch | None, name: str) -> str:
    if not policy.enabled[name]:
        return OFF_BY_POLICY
    if switch is not None and not switch.switched_on:
        return SWITCHED_OFF
    return ON


def model(settings: Settings, name: str) -> str | None:
    """The agent's model from settings; None for the simulated client, which follows rules."""
    value = getattr(settings, f"{name}_model", None)
    return value if isinstance(value, str) else None


def agent_steps(name: str) -> list[str]:
    """The steps the code lets `name` take, in step order."""
    return [step for step in autonomy.STEPS if name in autonomy.STEP_AGENTS[step]]


@dataclass
class Limit:
    step: str
    mode: str  # as the file sets it
    effective_mode: str  # after the file's and this page's switches
    window_minutes: int | None
    who: str


def limits(policy: AutonomyPolicy, name: str) -> list[Limit]:
    """`policy` should be the effective one, so `effective_mode` reflects the switch."""
    return [
        Limit(
            step=step,
            mode=policy.steps[step].mode,
            effective_mode=autonomy.effective_mode(policy, step),
            window_minutes=policy.steps[step].window_minutes,
            who=policy.steps[step].who,
        )
        for step in agent_steps(name)
    ]


def person_steps() -> list[str]:
    """The steps a person always decides, whatever the file says (R1), in step order."""
    return [step for step in autonomy.STEPS if step in autonomy.PERSON_STEPS]


# --- Run history


@dataclass
class Totals:
    days: int
    runs: int = 0
    failures: int = 0
    holds: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal("0")


def _since(now: datetime, days: int) -> datetime:
    return now - timedelta(days=days)


def totals(db: Session, name: str, days: int, now: datetime | None = None) -> Totals:
    """The agent's audit rows in the last `days` days, summed."""
    since = _since(now or utcnow(), days)
    mine = (AuditDecision.agent == name, AuditDecision.created_at >= since, current_history(db))
    runs, failures, tokens_in, tokens_out, cost = db.execute(
        select(
            func.count(AuditDecision.id),
            func.coalesce(func.sum(case((AuditDecision.status == "error", 1), else_=0)), 0),
            func.coalesce(func.sum(AuditDecision.input_tokens), 0),
            func.coalesce(func.sum(AuditDecision.output_tokens), 0),
            func.coalesce(func.sum(AuditDecision.cost_usd), 0),
        ).where(*mine)
    ).one()
    return Totals(
        days=days,
        runs=runs,
        failures=int(failures),
        holds=holds(db, name, since),
        input_tokens=int(tokens_in),
        output_tokens=int(tokens_out),
        cost_usd=Decimal(str(cost)),
    )


def holds(db: Session, name: str, since: datetime) -> int:
    """A person's holds on the agent's steps since `since`: the orchestrator's `hold` rows,
    counted in the query."""
    steps = agent_steps(name)
    if not steps:
        return 0
    stmt = select(func.count(AuditDecision.id)).where(
        AuditDecision.agent == ORCHESTRATOR,
        AuditDecision.status == "ok",
        AuditDecision.created_at >= since,
        AuditDecision.action_taken["action"].as_string() == "hold",
        AuditDecision.signals["step"].as_string().in_(steps),
        current_history(db),
    )
    return db.scalar(stmt) or 0


@dataclass
class Run:
    id: int
    when: datetime
    status: str
    action: str | None
    subject_type: str
    subject_id: str
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: Decimal | None
    # The run's entry in the decision log, when it is a decision there.
    decision_ref: str | None
    project_id: int | None


def recent_runs(db: Session, name: str, limit: int = RECENT_RUNS) -> list[Run]:
    stmt = (
        select(AuditDecision)
        .where(AuditDecision.agent == name, current_history(db))
        .order_by(AuditDecision.created_at.desc(), AuditDecision.id.desc())
        .limit(limit)
    )
    found = []
    for row in db.scalars(stmt):
        decision = decisions.from_audit(row)
        action = row.action_taken.get("action") if isinstance(row.action_taken, dict) else None
        found.append(
            Run(
                id=row.id,
                when=row.created_at,
                status=row.status,
                action=action if isinstance(action, str) else None,
                subject_type=row.subject_type,
                subject_id=row.subject_id,
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
                cost_usd=row.cost_usd,
                decision_ref=decision.source_ref if decision else None,
                project_id=decision.project_id if decision else None,
            )
        )
    return found


# --- The switch


def switch(
    db: Session,
    policy: AutonomyPolicy,
    name: str,
    *,
    on: bool,
    reason: str,
    user: User,
    expected_mode: str,
) -> AgentSwitch:
    """Switch `name` off or on again, with the admin's reason, and record it. The caller has
    checked the permission and the reason's length, and commits. Raises `SwitchRefused` when
    turning on an agent the policy disables, and `SwitchConflict` when the agent's mode isn't
    `expected_mode` (the one the admin saw); either way nothing is written."""
    if on and not policy.enabled[name]:
        raise SwitchRefused(name)
    row = _locked(db, name)
    before = mode(policy, row, name)
    if before != expected_mode:
        raise _conflict(db, policy, name, row)
    now = utcnow()
    if row is None:
        # The agent's first switch: there was no row to lock, so another admin's first switch
        # may insert at the same time. The unique name lets one in; the other is a conflict.
        try:
            with db.begin_nested():
                row = AgentSwitch(
                    name=name, switched_on=on, reason=reason, changed_by=user.id, changed_at=now
                )
                db.add(row)
                db.flush()
        except IntegrityError:
            raise _conflict(db, policy, name, _latest(db, name)) from None
    row.switched_on = on
    row.reason = reason
    row.changed_by = user.id
    row.changed_at = now
    db.flush()
    after = mode(policy, row, name)
    record_decision(
        db,
        agent=REGISTRY_AGENT,
        trigger="human",
        subject_type=SUBJECT_TYPE,
        subject_id=name,
        version=1,
        attempt=next_attempt(
            db, agent=REGISTRY_AGENT, subject_type=SUBJECT_TYPE, subject_id=name, version=1
        ),
        status="ok",
        actor_user_id=user.id,
        signals={"mode": before, "policy_digest": policy.digest},
        output={"mode": after},
        action_taken={"action": "switch_on" if on else "switch_off", "reason": reason},
    )
    return row


def _locked(db: Session, name: str) -> AgentSwitch | None:
    """The agent's switch row, locked and read fresh, or None when it has none. The row is
    looked for first without a lock, so a missing row takes no gap lock (on MySQL two such locks
    would deadlock two first switches rather than let the unique name pick one)."""
    found = db.scalar(select(AgentSwitch.id).where(AgentSwitch.name == name))
    return None if found is None else _latest(db, name)


def _latest(db: Session, name: str) -> AgentSwitch | None:
    """The agent's switch row as last committed, locked. A locking read, so on MySQL it sees a
    row another transaction committed after this one's snapshot."""
    return db.scalar(
        select(AgentSwitch)
        .where(AgentSwitch.name == name)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _conflict(
    db: Session, policy: AutonomyPolicy, name: str, row: AgentSwitch | None
) -> SwitchConflict:
    by = db.get(User, row.changed_by) if row is not None else None
    return SwitchConflict(mode(policy, row, name), by.display_name if by else None)
