"""API shapes of stage gates and their decisions (items 4.4 and 5.4).

A request's `pass` names the project manager of the project it creates (item 4.6). A project's
gate (the go-ahead gate) takes the same decision without one, and shows the project's latest
baseline once passing the gate has made one.

A decision carries the person criteria's ticks and notes with it: nothing is saved before the
decision is sent, so a `GET` shows them unticked (`met` is null). Inputs refuse unknown fields.
"""

from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.gate import MIN_REASON, NOTE_MAX
from app.models.intake import LONG_TEXT_MAX
from app.schemas.common import MoneyStr
from app.schemas.ethics import EthicsSeatOut

Outcome = Literal["pass", "return", "decline"]
Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=MIN_REASON, max_length=LONG_TEXT_MAX),
]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NOTE_MAX)]
CriterionId = Annotated[str, StringConstraints(min_length=1, max_length=64)]
ObjectionKey = Annotated[str, StringConstraints(min_length=1, max_length=64)]
# An overrule's reason: its 20-character minimum (`ethics.MIN_OVERRULE`) is checked by the gate,
# so a short or missing one is a recorded refusal rather than a bare validation error.
OverruleReason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=LONG_TEXT_MAX)]


class PersonTick(BaseModel):
    """A person's answer to one person criterion. A tick needs a note saying why."""

    model_config = ConfigDict(extra="forbid")

    id: CriterionId
    met: bool
    note: Note | None = None

    @model_validator(mode="after")
    def _tick_has_a_note(self) -> Self:
        if self.met and self.note is None:
            raise ValueError("a ticked criterion needs a note")
        return self


class OverruleItem(BaseModel):
    """The sponsor overruling one ethics objection still open after the re-review, as part of a
    pass (item 11.6), with a reason of at least `ethics.MIN_OVERRULE` characters."""

    model_config = ConfigDict(extra="forbid")

    key: ObjectionKey
    reason: OverruleReason = ""


class ProjectGateDecisionIn(BaseModel):
    """A decision at a project's gate. `version` is the subject's version the client read; a
    stale one is a 409. A pass may carry `overrules`: one for each ethics objection open with
    the sponsor, applied in the same transaction as the decision (item 11.6)."""

    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    outcome: Outcome
    reason: Reason
    criteria: list[PersonTick] = Field(default_factory=list, max_length=20)
    overrules: list[OverruleItem] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _ids_unique(self) -> Self:
        ids = [tick.id for tick in self.criteria]
        if len(set(ids)) != len(ids):
            raise ValueError("each criterion may be answered once")
        keys = [item.key for item in self.overrules]
        if len(set(keys)) != len(keys):
            raise ValueError("each objection may be overruled once")
        return self

    @model_validator(mode="after")
    def _overrules_only_on_pass(self) -> Self:
        if self.overrules and self.outcome != "pass":
            keys = ", ".join(item.key for item in self.overrules)
            raise ValueError(f"only a pass overrules an objection; not on a {self.outcome}: {keys}")
        return self


class GateDecisionIn(ProjectGateDecisionIn):
    """A decision at a request's gate (the approval gate)."""

    # The project manager of the project a `pass` creates (item 4.6): needed for `pass`, refused
    # for `return` and `decline`, which create nothing.
    project_manager_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _project_manager_only_on_pass(self) -> Self:
        if self.outcome == "pass" and self.project_manager_id is None:
            raise ValueError("a pass names the project manager of the new project")
        if self.outcome != "pass" and self.project_manager_id is not None:
            raise ValueError("only a pass names a project manager")
        return self


class CriterionOut(BaseModel):
    """One criterion and its result: an automatic check's result now, or a person's tick (null
    until a decision records one)."""

    id: str
    text: str
    kind: Literal["check", "person"]
    check: str | None
    met: bool | None
    detail: str | None = None
    note: str | None = None


class GateInfo(BaseModel):
    id: str
    name: str
    from_stage: str
    to_stage: str
    applies_to: str
    deciders: list[str]


class GateDecisionOut(BaseModel):
    id: int
    gate_id: str
    outcome: str
    # None when v1's governance decided it (an imported project's gate, item 8.5): then
    # `decided_by_v1` is true and `decided_by_name` is "v1 governance".
    decided_by: int | None
    decided_by_name: str | None
    decided_by_v1: bool = False
    reason: str
    criteria: list[CriterionOut]
    policy_version: str
    created_at: datetime


class GateOutBase(BaseModel):
    gate: GateInfo
    criteria: list[CriterionOut]
    checks_met: bool  # every automatic check is met now
    # False on an imported project (item 11.2): its criteria aren't run, `criteria` is empty and
    # the latest decision is v1's record.
    criteria_checked: bool = True
    policy_version: str
    latest_decision: GateDecisionOut | None
    # The ethics review seat (item 8.4), on a gate the gates file covers; None elsewhere.
    ethics_review: EthicsSeatOut | None = None


class GateOut(GateOutBase):
    request_id: int
    request_version: int
    request_status: str
    requested_by: int
    project_id: int | None  # the project a pass made


class BaselineOut(BaseModel):
    """A frozen copy of the plan; `plan` keeps money as 2-decimal strings."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    number: int
    gate_decision_id: int | None
    change_request_id: int | None
    plan: dict[str, Any]
    total: MoneyStr
    created_at: datetime


class ProjectGateOut(GateOutBase):
    project_id: int
    project_version: int
    project_stage: str
    project_status: str
    pm_user_id: int | None
    baseline: BaselineOut | None  # the latest baseline, once there is one
