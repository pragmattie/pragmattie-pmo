"""API shapes for the portfolio board (item 6.4)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.schemas.common import MoneyStr


class WaitingOut(BaseModel):
    step: str
    subject_type: str
    subject_id: int
    # `agent`: an agent has it (now, or after a window a person may hold). `person`: a person.
    holder: Literal["agent", "person"]
    # The role a person step waits on, or the agent's name.
    who: str
    text: str
    due_at: datetime | None
    simulated: bool
    # A grouped line (item 7.9): how many steps it stands for and the subject ids it covers, in
    # order. `subject_id` is the first of them.
    count: int
    subject_ids: list[int]
    # The column the card moves to once this step is done (`go_ahead_gate`), and its title.
    next_column: str | None
    next_column_title: str | None


class CardOut(BaseModel):
    # `request-12` or `project-7`: stable across reads, so the page can tell a card that moved.
    key: str
    kind: Literal["request", "project"]
    id: int
    column: str
    name: str
    client_id: int | None
    client_name: str | None
    project_manager: str | None
    health: str | None
    proposal_status: str | None
    top_risk_band: str | None
    open_risks: int
    plan_total: MoneyStr | None
    top_budget: MoneyStr | None
    stopped: bool
    held_by: Literal["agent", "person"] | None
    # The simulated client takes one of its steps, or the card's client is simulated (item 6.8).
    simulated: bool
    client_simulated: bool
    # The latest published status report (item 7.5): overall rating, when, and its age in days.
    report_rating: Literal["green", "amber", "red"] | None
    report_published_at: datetime | None
    report_age_days: int | None
    waiting: list[WaitingOut]


class ColumnOut(BaseModel):
    id: str
    title: str
    cards: list[CardOut]


class SummaryOut(BaseModel):
    counts: dict[str, int]
    planning_value: MoneyStr
    delivery_value: MoneyStr
    open_medium_high_risks: int
    decisions_waiting: int
    stopped: int


class ClientChoiceOut(BaseModel):
    id: int
    name: str


class BoardOut(BaseModel):
    columns: list[ColumnOut]
    summary: SummaryOut
    clients: list[ClientChoiceOut]
    project_managers: list[str]
