"""API shape of the agent registry (item 8.3): each agent's purpose, owner, model, mode, limits
and run history, and the switch an admin turns."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.models.agent import REASON_MAX, REASON_MIN
from app.schemas.audit import CostStr

Mode = Literal["agent", "window", "person"]
AgentMode = Literal["off", "shadow", "enforce"]
Status = Literal["on", "off_by_policy", "switched_off"]


class LimitOut(BaseModel):
    step: str
    mode: Mode  # as the policy file sets it
    effective_mode: Mode  # after the file's and this page's off switches
    window_minutes: int | None
    who: str  # decides a person step, may hold a window step, gets an agent step when it's off


class SwitchOut(BaseModel):
    on: bool
    reason: str
    changed_by: str | None
    changed_at: datetime


class TotalsOut(BaseModel):
    days: int
    runs: int
    failures: int
    holds: int  # a person held one of the agent's steps
    input_tokens: int
    output_tokens: int
    cost_usd: CostStr


class RunOut(BaseModel):
    id: int  # the audit row
    when: datetime
    status: str
    action: str | None
    subject_type: str
    subject_id: str
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: CostStr | None
    # The run's entry in the decision log (`audit:<id>`) and its project, when it is a decision.
    decision_ref: str | None
    project_id: int | None


class AgentOut(BaseModel):
    name: str
    purpose: str | None  # null until the policy file sets it
    owner: str | None  # a role; null until the policy file sets it
    model: str | None  # null for the simulated client, which follows rules
    status: Status
    enabled_by_policy: bool
    switch: SwitchOut | None  # null when no admin has switched it
    limits: list[LimitOut]
    history: list[TotalsOut]  # the last 7 and 30 days
    recent_runs: list[RunOut]  # newest first, at most 20


class RegistryOut(BaseModel):
    # When the orchestrator is off or in shadow, or AGENT_MODE isn't enforce, no agent acts
    # whatever its switch says.
    orchestrator_mode: AgentMode
    agent_mode: AgentMode
    person_steps: list[str]  # the steps a person always decides, whatever the file says
    policy_digest: str


class AgentsOut(RegistryOut):
    agents: list[AgentOut]


class AgentDetailOut(RegistryOut):
    agent: AgentOut


class SwitchIn(BaseModel):
    on: bool
    # The agent's status the admin saw. If it has changed since, the switch answers 409.
    expected_mode: Status
    reason: str = Field(min_length=REASON_MIN, max_length=REASON_MAX)

    @field_validator("reason")
    @classmethod
    def _trimmed(cls, value: str) -> str:
        value = value.strip()
        if len(value) < REASON_MIN:
            raise ValueError(f"give a reason of at least {REASON_MIN} characters")
        return value
