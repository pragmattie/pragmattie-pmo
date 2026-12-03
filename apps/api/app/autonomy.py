"""The autonomy policy (item 6.1): for every step in a project's life, whether an agent does it
alone (`agent`), after an objection window a person may hold (`window`), or a person does it
(`person`), so how much the agents do is a written, reviewable choice (R3, R4).

The steps, the agents, which agent may do which step and the floors are fixed here, never in the
file. Six steps are always decided by a person (R1): a file that sets one of them lower is
refused, and so is one that gives a report flag (item 7.5) to an agent or to another role. Each
agent has an off switch in the file (R2); a switched-off agent's steps go to a
person. `score_risk` never applies to a risk marked `needs_judgement` (R9), whatever the file
says (`effective_mode`).

The file is the autonomy policy in `policies/`, read and validated by `app.policy.get_autonomy`
(the only code that reads policy files): a missing or invalid file raises `PolicyError`, and
nothing is filled in from code. Running the steps is the orchestrator's job (6.2).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Protocol

AGENT = "agent"
WINDOW = "window"
PERSON = "person"
MODES = (AGENT, WINDOW, PERSON)

# The agents, named as their audit rows name them. Some are not built yet (the simulated
# client): the orchestrator sends a step whose agent isn't built to a person.
AGENTS = (
    "intake_agent",
    "risk_agent",
    "proposal_agent",
    "planner_agent",
    "simulated_client",
    "status_report_agent",
    "closure_agent",
    "ethics_reviewer_agent",
)

# Every step, and the agents that may do it. A step with no agents can only be `person`.
STEP_AGENTS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "draft_value_case": ("intake_agent",),
        "draft_readiness": ("intake_agent",),
        "draft_plan": ("planner_agent",),
        "propose_risks": ("risk_agent",),
        "score_risk": ("risk_agent",),
        "open_low_risk": ("risk_agent",),
        "draft_proposal": ("proposal_agent",),
        "submit_proposal": ("proposal_agent",),
        "approve_proposal": (),
        "send_proposal": (),
        "client_answer": ("simulated_client",),
        "accept_risk": (),
        "pass_gate": (),
        # Not a floor step, but no agent may decide a change until a later item adds one, so for
        # now it can only be `person`.
        "decide_change_pm": (),
        "decide_change_sponsor": (),
        # Status reports (item 7.4): the agent drafts a due report's text; a person publishes it.
        "draft_status_report": ("status_report_agent",),
        "publish_status_report": (),
        # Report flags (item 7.5): the orchestrator raises them; only a person clears one, by
        # publishing or reading the report.
        "report_overdue_pm": (),
        "report_overdue_sponsor": (),
        "report_unread": (),
        # Deliverable acceptance (item 7.6): the simulated client answers an offered deliverable
        # for a simulated client only; a real client's answer, and the sponsor's for a project
        # with no client, is a person's to record.
        "client_acceptance": ("simulated_client",),
        # Closing a project (item 7.7): the closure agent drafts the closure report's text and
        # suggests lessons, once per project; a person reviews them and the sponsor closes it.
        "draft_closure_report": ("closure_agent",),
        # The ethics review seat (item 8.4): the simulated ethics reviewer reviews high-impact AI
        # work at its gates only while no ethics reviewer is on staff; objections go to people.
        "ethics_review": ("ethics_reviewer_agent",),
    }
)
STEPS = tuple(STEP_AGENTS)

# The permission (an `app.authz.Action` value) that a step's `who` must hold to decide it, hold
# its window or take it over: the loader refuses a `who` role without it. Read-only roles hold
# none of these, so they can never be `who`.
DECIDE_PERMISSION: Mapping[str, str] = MappingProxyType(
    {
        "pass_gate": "gate:decide",
        "decide_change_sponsor": "gate:decide",
        "approve_proposal": "proposal:approve",
        "accept_risk": "risk:accept",
        "publish_status_report": "report:publish",
        "report_overdue_pm": "report:publish",
        "report_overdue_sponsor": "project:read",
        "report_unread": "project:read",
        "ethics_review": "gate:decide",
    }
)
DEFAULT_PERMISSION = "project:write"


def who_permission(step: str) -> str:
    """The permission `step`'s `who` must hold."""
    return DECIDE_PERMISSION.get(step, DEFAULT_PERMISSION)


# Steps a person always decides (R1), whatever the file says.
FLOOR_STEPS = frozenset(
    {
        "approve_proposal",
        "send_proposal",
        "accept_risk",
        "pass_gate",
        "decide_change_sponsor",
        "publish_status_report",
    }
)

# The report flags (item 7.5): always a person's (no agent ever clears a flag), and always the
# role named here, since a flag is about that person's own work: the loader refuses any other
# mode or `who`.
FLAG_WHO: Mapping[str, str] = MappingProxyType(
    {
        "report_overdue_pm": "project_manager",
        "report_overdue_sponsor": "sponsor",
        "report_unread": "sponsor",
    }
)
FLAG_STEPS = frozenset(FLAG_WHO)
# Steps whose `who` is fixed in code, whatever their mode (item 8.4): the ethics review always
# goes to the ethics reviewer when its agent can't act (and to the sponsor when there is none).
FIXED_WHO: Mapping[str, str] = MappingProxyType({"ethics_review": "ethics_reviewer"})
# Every step the file must set to `person`.
PERSON_STEPS = FLOOR_STEPS | FLAG_STEPS

SCORE_RISK = "score_risk"
SIMULATED_CLIENT = "simulated_client"
# What the simulated client answers a sent proposal (item 6.8): `agents.simulated_client.answer`
# in the file, `accepted` when it is missing.
SIMULATED_ANSWERS = ("accepted", "declined")
DEFAULT_SIMULATED_ANSWER = "accepted"
# What the simulated client answers an offered deliverable (item 7.6):
# `agents.simulated_client.acceptance_answer`, `accepted` when it is missing.
ACCEPTANCE_ANSWERS = ("accepted", "not_accepted")
DEFAULT_ACCEPTANCE_ANSWER = "accepted"
MIN_WINDOW = 1
MAX_WINDOW = 24 * 60
# Each agent's purpose (one sentence) and owner (a role) in the file (item 8.3). Optional until a
# person applies the file that sets them; checked when present. Read-only roles own no agent.
PURPOSE_MAX = 200
READ_ONLY_ROLES = frozenset({"admin", "auditor"})


@dataclass(frozen=True)
class Step:
    id: str
    mode: str
    who: str  # decides a person step, may hold a window step, gets an agent step when it's off
    agent: str | None  # for agent and window steps
    window_minutes: int | None  # for window steps


@dataclass(frozen=True)
class AutonomyPolicy:
    """Every step in `STEPS` order, each agent's off switch, the SHA-256 of the file as loaded
    (so a step that runs can record exactly which rules applied), the simulated client's
    answers to a proposal and to an offered deliverable, and each agent's purpose and owner
    (item 8.3; an agent the file doesn't give one to is left out)."""

    steps: Mapping[str, Step]
    enabled: Mapping[str, bool]
    digest: str = ""
    simulated_answer: str = DEFAULT_SIMULATED_ANSWER
    acceptance_answer: str = DEFAULT_ACCEPTANCE_ANSWER
    purposes: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    owners: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))


class JudgedRisk(Protocol):
    needs_judgement: bool


def effective_mode(policy: AutonomyPolicy, step: str, risk: JudgedRisk | None = None) -> str:
    """How `step` runs now: its mode in the file, except that it goes to a person when its agent
    is switched off (R2), and `score_risk` goes to a person for a risk marked `needs_judgement`
    (R9), whatever the file says."""
    rule = policy.steps[step]
    if rule.agent is not None and not policy.enabled[rule.agent]:
        return PERSON
    if step == SCORE_RISK and risk is not None and risk.needs_judgement:
        return PERSON
    return rule.mode
