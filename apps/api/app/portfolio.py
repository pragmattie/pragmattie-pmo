"""The portfolio dashboard (item 8.1): every project past intake on one page, one row each, with
its health, budget, schedule, risk, next gate and report flags, computed on each read from the
existing tables. Nothing is stored, and nothing is worked out a second way: each figure comes from
the function the project's own pages and the board already use.

- **Rows** are grouped by stage (planning, delivery, closure, closed), then by name and id, so
  pages are stable. Cancelled projects are stopped: hidden unless asked for, and in no total.
- **Health** is the latest published status report's overall rating and its age in days, as the
  board shows it (`board.cards`). Only published reports count, for every role, so a sponsor's
  row never shows a draft.
- **Budget** is spend to date (`delivery.newest_spend`, the delivery page's current spend)
  against the latest baseline's total, as an amount and a percentage (`delivery.spent_pct`). A
  project with no baseline (before the go-ahead gate) has no budget figures.
- **Schedule** counts the milestones reached late or overdue against the latest baseline's
  targets (`delivery.baseline_targets`, `delivery.days_late`), as the delivery page measures them.
- **Risk** counts open risks in each band of the risk policy, and the open risks escalated to the
  sponsor (what the sponsor's escalations list shows).
- **Next gate** is the gate the project's stage leads to, and what it waits on: the card's
  waiting lines from the orchestrator's next steps (`orchestrator.next_steps` via `board.cards`),
  so the dashboard, the board and the inbox never disagree.
- **Flags** are the report flags (item 7.5): overdue and unread reports, from the same steps.
- **Needs attention**: red or amber health, any late milestone, any open High risk or escalation
  to the sponsor, or any flag.
- **Simulated** follows the board (item 6.4); **imported** marks the PragMattie Sync project.

The dashboard decides nothing and changes nothing (R1).
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import board, delivery
from app.autonomy import AutonomyPolicy
from app.baselines import latest_baseline
from app.models import Client, PlanMilestone, Project, ProjectPlan, Risk
from app.models.portfolio import CANCELLED
from app.orchestrator import PROJECT
from app.policy import RiskPolicy
from app.reports import AMBER, HIGH_BAND, RED
from app.roles import Role

STAGES = ("planning", "delivery", "closure", "closed")
# The gate each stage leads to; a closed project has none.
NEXT_GATE = {"planning": "go_ahead", "delivery": "acceptance", "closure": "close_out"}
FLAG_STEPS = ("report_overdue_pm", "report_overdue_sponsor", "report_unread")
NO_REPORT = "none"
HEALTH_CHOICES = ("green", "amber", "red", NO_REPORT)
# The PragMattie Sync project is imported from its own record (roadmap item 8.2); until that
# import writes its own marker, it is known by its seed key.
IMPORTED_SEED_KEYS = frozenset({"project-pragmattie-sync"})


@dataclass(frozen=True)
class Line:
    """One thing the next gate waits on, or one flag: a board waiting line in words."""

    step: str
    holder: str
    text: str
    count: int = 1


@dataclass
class Row:
    id: int
    name: str
    stage: str
    status: str
    stopped: bool
    client_id: int | None
    client_name: str | None
    simulated: bool
    imported: bool
    sponsor: str
    project_manager: str
    # Health: the latest published report's overall rating, when it was published, its age.
    report_rating: str | None
    report_published_at: datetime | None
    report_age_days: int | None
    # Budget: none of these before the first baseline.
    baseline_number: int | None = None
    baseline_total: Decimal | None = None
    spend_to_date: Decimal | None = None
    spent_pct: Decimal | None = None
    # Schedule: None with no baseline to measure against.
    late_milestones: int | None = None
    # Risk: open risks by band (highest first) and open escalations to the sponsor.
    risks: dict[str, int] = field(default_factory=dict)
    escalations: int = 0
    next_gate: str | None = None
    gate_waiting: list[Line] = field(default_factory=list)
    flags: list[Line] = field(default_factory=list)

    @property
    def attention(self) -> list[str]:
        """Why the row needs attention, in a fixed order; empty when it doesn't."""
        reasons = []
        if self.report_rating in (RED, AMBER):
            reasons.append("health")
        if self.late_milestones:
            reasons.append("schedule")
        if self.risks.get(HIGH_BAND) or self.escalations:
            reasons.append("risk")
        if self.flags:
            reasons.append("flags")
        return reasons


@dataclass(frozen=True)
class Filters:
    stage: str | None = None
    sponsor: str | None = None
    project_manager: str | None = None
    health: str | None = None  # one of HEALTH_CHOICES
    needs_attention: bool = False
    show_stopped: bool = False


@dataclass
class Totals:
    by_stage: dict[str, int]
    baseline_total: Decimal
    spend_to_date: Decimal
    red: int
    amber: int
    high_risks: int


@dataclass
class Dashboard:
    rows: list[Row]
    totals: Totals
    sponsors: list[str]
    project_managers: list[str]


def _budget(db: Session, row: Row) -> None:
    baseline = latest_baseline(db, row.id)
    if baseline is None:
        return
    row.baseline_number, row.baseline_total = baseline.number, baseline.total
    spend = delivery.newest_spend(db, row.id)
    row.spend_to_date = spend.amount if spend else None
    row.spent_pct = delivery.spent_pct(row.spend_to_date, baseline.total)
    targets = delivery.baseline_targets(baseline)
    plan_id = db.scalar(select(ProjectPlan.id).where(ProjectPlan.project_id == row.id))
    milestones = (
        db.execute(
            select(PlanMilestone.id, PlanMilestone.reached_on).where(
                PlanMilestone.plan_id == plan_id
            )
        ).all()
        if plan_id is not None
        else []
    )
    on = delivery.today()
    row.late_milestones = sum(
        1 for m in milestones if (delivery.days_late(targets.get(m.id), m.reached_on, on) or 0) > 0
    )


def _risks(db: Session, row: Row, bands: list[str]) -> None:
    found = db.execute(
        select(Risk.band, Risk.escalated_to).where(Risk.project_id == row.id, Risk.status == "open")
    ).all()
    row.risks = {band: sum(1 for r in found if r.band == band) for band in bands}
    row.escalations = sum(1 for r in found if r.escalated_to == Role.SPONSOR)


def _lines(card: board.Card | None) -> tuple[list[Line], list[Line]]:
    """The card's waiting lines: those the next gate waits on, and the report flags."""
    gate, flags = [], []
    for w in card.waiting if card else []:
        line = Line(step=w.step, holder=w.holder, text=w.text, count=w.count)
        (flags if w.step in FLAG_STEPS else gate).append(line)
    return gate, flags


def rows(
    db: Session,
    policy: AutonomyPolicy,
    *,
    agent_mode: str,
    risk_rules: RiskPolicy,
    show_stopped: bool = False,
) -> list[Row]:
    """Every project past intake, by stage, name and id. Raises `PolicyError` when the autonomy
    or risk policy can't be loaded."""
    cards = {
        c.id: c
        for c in board.cards(
            db, policy, agent_mode=agent_mode, risk_rules=risk_rules, show_stopped=show_stopped
        )
        if c.kind == PROJECT
    }
    bands = [band.name for band in reversed(risk_rules.priority_bands)]
    clients = {c.id: c.name for c in db.scalars(select(Client))}
    stmt = select(Project).where(Project.stage.in_(STAGES))
    if not show_stopped:
        stmt = stmt.where(Project.status != CANCELLED)
    found = []
    for project in db.scalars(stmt):
        card = cards.get(project.id)
        row = Row(
            id=project.id,
            name=project.name,
            stage=project.stage,
            status=project.status,
            stopped=project.status == CANCELLED,
            client_id=project.client_id,
            client_name=clients.get(project.client_id) if project.client_id else None,
            simulated=bool(card and card.simulated),
            imported=project.seed_key in IMPORTED_SEED_KEYS,
            sponsor=project.sponsor,
            project_manager=project.pm,
            report_rating=card.report_rating if card else None,
            report_published_at=card.report_published_at if card else None,
            report_age_days=card.report_age_days if card else None,
            next_gate=NEXT_GATE.get(project.stage),
        )
        _budget(db, row)
        _risks(db, row, bands)
        row.gate_waiting, row.flags = _lines(card)
        found.append(row)
    return sorted(found, key=lambda r: (STAGES.index(r.stage), r.name, r.id))


def _matches(row: Row, filters: Filters) -> bool:
    if filters.stage is not None and row.stage != filters.stage:
        return False
    if filters.sponsor is not None and row.sponsor != filters.sponsor:
        return False
    if filters.project_manager is not None and row.project_manager != filters.project_manager:
        return False
    if filters.health is not None and (row.report_rating or NO_REPORT) != filters.health:
        return False
    return not (filters.needs_attention and not row.attention)


def _sum(values: list[Decimal | None]) -> Decimal:
    return sum((v for v in values if v is not None), Decimal("0.00"))


def totals(shown: list[Row]) -> Totals:
    """The shown rows added up, stopped projects left out."""
    live = [r for r in shown if not r.stopped]
    return Totals(
        by_stage={stage: sum(1 for r in live if r.stage == stage) for stage in STAGES},
        baseline_total=_sum([r.baseline_total for r in live]),
        spend_to_date=_sum([r.spend_to_date for r in live]),
        red=sum(1 for r in live if r.report_rating == RED),
        amber=sum(1 for r in live if r.report_rating == AMBER),
        high_risks=sum(r.risks.get(HIGH_BAND, 0) for r in live),
    )


def dashboard(
    db: Session,
    policy: AutonomyPolicy,
    filters: Filters,
    *,
    agent_mode: str,
    risk_rules: RiskPolicy,
) -> Dashboard:
    """The dashboard under `filters`. The sponsor and project manager choices come from every
    row, so a filter never hides its own options."""
    every = rows(
        db, policy, agent_mode=agent_mode, risk_rules=risk_rules, show_stopped=filters.show_stopped
    )
    shown = [r for r in every if _matches(r, filters)]
    return Dashboard(
        rows=shown,
        totals=totals(shown),
        sponsors=sorted({r.sponsor for r in every}),
        project_managers=sorted({r.project_manager for r in every}),
    )
