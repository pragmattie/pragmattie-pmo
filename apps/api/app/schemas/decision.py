"""API shapes of the decision log (item 8.2)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

from app.schemas.audit import CostStr
from app.schemas.common import Page


class DecisionRecordOut(BaseModel):
    """The record behind a decision: an agent's inputs, output, model, tokens and cost, or what a
    person's decision changed."""

    inputs: Any | None
    output: Any | None
    changes: Any | None
    model: str | None
    prompt_version: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: CostStr | None


class DecisionOut(BaseModel):
    when: datetime
    kind: str
    kind_title: str
    # What was decided, in plain words.
    summary: str
    subject_type: str
    subject_id: str
    subject_title: str
    project_id: int | None
    project_name: str | None
    request_id: int | None
    actor: str
    actor_kind: Literal["person", "agent", "simulated", "v1"]
    # The person's role (item 11.5); null for an agent, a simulated actor or v1.
    actor_role: str | None = None
    outcome: str
    reason: str | None
    # Where the decision is recorded: `audit:<row id>`.
    source_ref: str
    record: DecisionRecordOut


class ChoiceOut(BaseModel):
    id: str
    title: str


class ProjectChoiceOut(BaseModel):
    id: int
    name: str


class DecisionPageOut(Page[DecisionOut]):
    """One page of the log, with the values its filter lists offer: every kind, the outcomes, and
    the projects the reader may see."""

    kinds: list[ChoiceOut]
    outcomes: list[ChoiceOut]
    projects: list[ProjectChoiceOut]
    # The decision asked for with `ref`, when it is on this page; null when none was asked for
    # or it isn't in the reader's view under the current filters (then this is the first page).
    ref: str | None = None
    ref_found: bool = False
