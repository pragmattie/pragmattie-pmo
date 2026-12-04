"""API shapes of clients and projects, and of the portfolio dashboard (item 8.1)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.schemas.common import MoneyStr, Page


class ClientOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    industry: str | None
    website: str | None
    contact_name: str | None
    contact_email: str | None
    # Derived from the contact email (item 6.8); never taken from a request.
    simulated: bool
    created_at: datetime


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    client_id: int | None
    name: str
    stage: str
    sponsor: str
    sponsor_email: str | None
    pm: str
    pm_email: str | None
    status: str
    # `native`, or `imported` from another product's record: then read-only (item 8.5).
    origin: str = "native"
    created_at: datetime


# --- The portfolio dashboard (item 8.1)


class LineOut(BaseModel):
    # An orchestrator next step in words, as the board shows it.
    step: str
    holder: Literal["agent", "person"]
    text: str
    count: int


class PortfolioRowOut(BaseModel):
    id: int
    name: str
    stage: Literal["planning", "delivery", "closure", "closed"]
    status: str
    stopped: bool
    client_id: int | None
    client_name: str | None
    # The client is simulated (as on the board), or the project was imported.
    simulated: bool
    imported: bool
    sponsor: str
    project_manager: str
    # Health: the latest published status report; all three empty with none.
    report_rating: Literal["green", "amber", "red"] | None
    report_published_at: datetime | None
    report_age_days: int | None
    # Budget against the latest baseline; all empty before the first one.
    baseline_number: int | None
    baseline_total: MoneyStr | None
    spend_to_date: MoneyStr | None
    # Spend as a share of the baseline total, in percent, as a 2-decimal string.
    spent_pct: MoneyStr | None
    # Milestones reached late or overdue against the latest baseline; empty with no baseline.
    late_milestones: int | None
    # Open risks by band, highest first, and open escalations to the sponsor.
    risks: dict[str, int]
    escalations: int
    # The gate the project's stage leads to (`go_ahead`, `acceptance`, `close_out`) and its name.
    next_gate: str | None
    next_gate_name: str | None
    gate_waiting: list[LineOut]
    # Report flags (item 7.5): overdue and unread status reports.
    flags: list[LineOut]
    # Why the row needs attention: `health`, `schedule`, `risk`, `flags`; empty when it doesn't.
    attention: list[str]


class PortfolioTotalsOut(BaseModel):
    # Over every row under the filters (not only this page), stopped projects left out.
    by_stage: dict[str, int]
    baseline_total: MoneyStr
    spend_to_date: MoneyStr
    red: int
    amber: int
    high_risks: int


class PortfolioSummaryOut(Page[PortfolioRowOut]):
    totals: PortfolioTotalsOut
    sponsors: list[str]
    project_managers: list[str]
