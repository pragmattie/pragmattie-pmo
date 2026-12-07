"""The agent registry and off switch (item 8.3): `GET /agents`, `GET /agents/{name}` and
`POST /agents/{name}/switch`.

Reading needs `audit:read` or `project:write`. Switching needs `agent:switch` (admin only) and a
reason of at least 10 characters; it only turns an agent off: turning on an agent the autonomy
policy disables is refused (409). The request carries the mode the admin saw
(`expected_mode`); if another admin has switched the agent since, the switch answers 409 with
the current mode and who changed it, and records nothing. Each switch is one audit row, and
applies from the orchestrator's next pass. The agents are a short fixed list from the code, so
the list is returned whole, in the code's order, rather than paged. Until a person applies the
autonomy policy file, the routes answer 503.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app import agent_registry as registry
from app import autonomy, policy
from app.authz import Action, require, require_any
from app.autonomy import AutonomyPolicy
from app.config import get_settings
from app.db import get_db
from app.models import User
from app.schemas.agent import (
    AgentDetailOut,
    AgentOut,
    AgentsOut,
    LimitOut,
    RunOut,
    SwitchIn,
    SwitchOut,
    TotalsOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agents", tags=["agents"])

UNAVAILABLE = (
    "the agent registry isn't available yet: a person needs to apply the autonomy policy file"
)
UNKNOWN = "no such agent"
POLICY_OFF = (
    "the autonomy policy switches this agent off; a person changes the policy file to turn it on"
)
MODE_WORDS = {
    registry.ON: "on",
    registry.OFF_BY_POLICY: "off by policy",
    registry.SWITCHED_OFF: "switched off",
}


def _changed(conflict: registry.SwitchConflict) -> str:
    by = f" by {conflict.changed_by}" if conflict.changed_by else ""
    return (
        f"this agent was changed{by} while you were looking: it is now "
        f"{MODE_WORDS[conflict.current_mode]}. Nothing was recorded; check it and try again"
    )


Reader = Annotated[User, Depends(require_any(frozenset({Action.AUDIT_READ, Action.PROJECT_WRITE})))]
Switcher = Annotated[User, Depends(require(Action.AGENT_SWITCH))]
Db = Annotated[Session, Depends(get_db)]


def _policy() -> AutonomyPolicy:
    try:
        return policy.get_autonomy()
    except policy.PolicyError:
        logger.exception("autonomy policy failed to load")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE) from None


def _known(name: str) -> str:
    if name not in autonomy.AGENTS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN)
    return name


def _agent(db: Session, rules: AutonomyPolicy, name: str) -> AgentOut:
    switch = registry.switches(db).get(name)
    effective = registry.effective_autonomy(db, rules)
    by = db.get(User, switch.changed_by) if switch is not None else None
    return AgentOut(
        name=name,
        purpose=rules.purposes.get(name),
        owner=rules.owners.get(name),
        model=registry.model(get_settings(), name),
        status=registry.mode(rules, switch, name),
        enabled_by_policy=rules.enabled[name],
        switch=SwitchOut(
            on=switch.switched_on,
            reason=switch.reason,
            changed_by=by.display_name if by else None,
            changed_at=switch.changed_at,
        )
        if switch is not None
        else None,
        limits=[LimitOut(**vars(limit)) for limit in registry.limits(effective, name)],
        history=[TotalsOut(**vars(registry.totals(db, name, days))) for days in registry.WINDOWS],
        recent_runs=[RunOut(**vars(run)) for run in registry.recent_runs(db, name)],
    )


def _header(rules: AutonomyPolicy) -> dict:
    settings = get_settings()
    return {
        "orchestrator_mode": settings.orchestrator_mode,
        "agent_mode": settings.agent_mode,
        "person_steps": registry.person_steps(),
        "policy_digest": rules.digest,
    }


@router.get("", response_model=AgentsOut)
def list_agents(_user: Reader, db: Db) -> AgentsOut:
    rules = _policy()
    return AgentsOut(**_header(rules), agents=[_agent(db, rules, name) for name in autonomy.AGENTS])


@router.get("/{name}", response_model=AgentDetailOut)
def read_agent(name: str, _user: Reader, db: Db) -> AgentDetailOut:
    rules = _policy()
    return AgentDetailOut(**_header(rules), agent=_agent(db, rules, _known(name)))


@router.post("/{name}/switch", response_model=AgentDetailOut)
def switch_agent(name: str, body: SwitchIn, user: Switcher, db: Db) -> AgentDetailOut:
    rules = _policy()
    name = _known(name)
    try:
        registry.switch(
            db,
            rules,
            name,
            on=body.on,
            reason=body.reason,
            user=user,
            expected_mode=body.expected_mode,
        )
    except registry.SwitchRefused:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, POLICY_OFF) from None
    except registry.SwitchConflict as conflict:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _changed(conflict)) from None
    db.commit()
    return AgentDetailOut(**_header(rules), agent=_agent(db, rules, name))
