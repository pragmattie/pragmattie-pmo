"""API shapes of the ethics reviewer seat (item 8.4). Every review carries `simulated` and its
`label`: a simulated review is always "Simulated ethics review", and its actor is never a person.
Inputs refuse unknown fields."""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.ethics import MIN_OVERRULE
from app.models.intake import LONG_TEXT_MAX

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
LongText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LONG_TEXT_MAX)
]
Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=MIN_OVERRULE, max_length=LONG_TEXT_MAX),
]


class ObjectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    point: Text
    change: Text


class EthicsReviewIn(BaseModel):
    """A person's review: no objection, or objections, each with what to change."""

    model_config = ConfigDict(extra="forbid")

    outcome: Literal["no_objection", "objections"]
    objections: list[ObjectionIn] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _objections_match(self) -> Self:
        if (self.outcome == "objections") != bool(self.objections):
            raise ValueError("objections are given exactly when the outcome is objections")
        return self


class ObjectionAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: Literal["changed", "stands"]
    text: LongText


class OverruleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason


class HighImpactIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    high_impact: bool


class HighImpactOut(BaseModel):
    subject_type: str
    subject_id: int
    high_impact: bool


class ObjectionOut(BaseModel):
    key: str
    point: str
    change: str
    # `open`, `answered` (pass 1) or `overruled` (pass 2).
    state: str
    answer: str | None = None
    answer_text: str | None = None
    overrule_reason: str | None = None
    # The person who overruled it (item 11.5).
    overrule_actor_name: str | None = None


class ReviewOut(BaseModel):
    id: int
    pass_number: int
    # `simulated`, `person` or `sponsor` (in the reviewer's place).
    reviewer: str
    simulated: bool
    label: str
    actor_user_id: int | None
    actor_name: str
    outcome: str
    objections: list[ObjectionOut]
    inputs_hash: str
    created_at: datetime


class EthicsSeatOut(BaseModel):
    gate_id: str
    subject_type: str
    subject_id: int
    applies: bool
    status: str
    detail: str
    triggers: list[str]
    # The review the seat stands on is the simulated reviewer's.
    simulated: bool
    label: str | None
    reviews: list[ReviewOut]
    # Who records the next review: `ethics_reviewer`, `simulated` or `sponsor`; None when none
    # is needed.
    next_reviewer: str | None
