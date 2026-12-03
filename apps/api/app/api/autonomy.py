"""Serve the autonomy policy read-only (item 6.1). Needs `project:read`.

For each step: its mode as the file sets it and its effective mode after the agents' off switches
(the file's, and an admin's on the Agents page, item 8.3),
its agent, who decides or may hold it, and its window, so the inbox and the board can show
"agent", "agent, 15-minute window" or "person". Also each agent's off switch and the file's
digest. One small document, so it is returned whole rather than paged. Until a person applies the
policy file, the route answers 503.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app import autonomy, policy
from app.agent_registry import effective_autonomy
from app.authz import Action, require
from app.db import get_db
from app.schemas.autonomy import AgentSwitchOut, AutonomyOut, StepOut

logger = logging.getLogger(__name__)

router = APIRouter(tags=["autonomy"], dependencies=[Depends(require(Action.PROJECT_READ))])

UNAVAILABLE = (
    "the autonomy policy isn't available yet: a person needs to apply the autonomy policy file"
)


@router.get("/autonomy", response_model=AutonomyOut)
def read_autonomy(db: Annotated[Session, Depends(get_db)]) -> AutonomyOut:
    try:
        rules = effective_autonomy(db, policy.get_autonomy())
    except policy.PolicyError:
        logger.exception("autonomy policy failed to load")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE) from None
    return AutonomyOut(
        digest=rules.digest,
        steps=[
            StepOut(
                id=step.id,
                mode=step.mode,
                effective_mode=autonomy.effective_mode(rules, step.id),
                agent=step.agent,
                who=step.who,
                window_minutes=step.window_minutes,
                person_only=step.id in autonomy.PERSON_STEPS,
            )
            for step in rules.steps.values()
        ],
        agents=[AgentSwitchOut(name=name, enabled=on) for name, on in rules.enabled.items()],
    )
