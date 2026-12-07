"""Roles, actions and the one permissions table.

Every API route depends on a guard from this module, except the few on `OPEN_PATHS`. The API is
the enforcement point; the web only hides what a role cannot do.

`require(action)` gives 401 when nobody is signed in and 403 when the user's role lacks the
action. `current_user` loads the user's database row on every request and the role is read from
that row, never from the token, so a role change or deactivation applies at once. Each guard
carries a `pmo_guard` attribute so a test can check that every route has one.
"""

from collections.abc import Callable, Collection
from enum import StrEnum
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import RevokedToken, User
from app.policy import RiskPolicy
from app.roles import Role
from app.security import SESSION_COOKIE, decode_token


class Action(StrEnum):
    PROJECT_READ = "project:read"
    PROJECT_WRITE = "project:write"
    INTAKE_DECIDE = "intake:decide"
    RISK_ACCEPT = "risk:accept"
    GATE_DECIDE = "gate:decide"
    AUDIT_READ = "audit:read"
    USER_ADMIN = "user:admin"
    REPORT_PUBLISH = "report:publish"
    PROPOSAL_APPROVE = "proposal:approve"
    STANDARDS_READ = "standards:read"
    ORCHESTRATOR_RUN = "orchestrator:run"
    AGENT_SWITCH = "agent:switch"
    # Setting or clearing a request's or project's high-impact flag (items 8.4, 9.6); the route
    # then checks the subject and who may clear it.
    HIGH_IMPACT_FLAG = "high_impact:flag"


# Admin manages users, may start an orchestrator pass and switch an agent off (item 8.3), but holds
# no decision rights. Project
# managers accept Low risks and sponsors accept Medium and High ones: `may_accept_band` checks the
# band's owner in the risk policy file.
PERMISSIONS: dict[Role, frozenset[Action]] = {
    Role.ADMIN: frozenset(
        {
            Action.USER_ADMIN,
            Action.AUDIT_READ,
            Action.PROJECT_READ,
            Action.STANDARDS_READ,
            Action.ORCHESTRATOR_RUN,
            Action.AGENT_SWITCH,
        }
    ),
    Role.SPONSOR: frozenset(
        {
            Action.PROJECT_READ,
            Action.INTAKE_DECIDE,
            Action.GATE_DECIDE,
            Action.RISK_ACCEPT,
            Action.PROPOSAL_APPROVE,
            Action.STANDARDS_READ,
            Action.HIGH_IMPACT_FLAG,
        }
    ),
    Role.PROJECT_MANAGER: frozenset(
        {
            Action.PROJECT_READ,
            Action.PROJECT_WRITE,
            Action.RISK_ACCEPT,
            Action.REPORT_PUBLISH,
            Action.STANDARDS_READ,
            Action.HIGH_IMPACT_FLAG,
        }
    ),
    Role.ETHICS_REVIEWER: frozenset(
        {Action.PROJECT_READ, Action.GATE_DECIDE, Action.AUDIT_READ, Action.STANDARDS_READ}
    ),
    Role.AUDITOR: frozenset({Action.PROJECT_READ, Action.AUDIT_READ, Action.STANDARDS_READ}),
}

# Actions that only read. The auditor is read-only across the board: a test checks its actions
# are all in this set.
READ_ACTIONS = frozenset({Action.PROJECT_READ, Action.AUDIT_READ, Action.STANDARDS_READ})

# Paths that need no guard: health, sign-in and sign-out (safe to repeat with an expired or
# missing session), and FastAPI's docs, which are served only when APP_ENV is dev or test.
OPEN_PATHS = frozenset(
    {
        "/api/v1/health",
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
        "/docs",
        "/redoc",
        "/openapi.json",
    }
)

NOT_SIGNED_IN = "not signed in or session expired"
FORBIDDEN = "your role does not allow this"


def current_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> User:
    """The signed-in, active user, or 401. Rejects expired, revoked and malformed tokens."""
    not_signed_in = HTTPException(status.HTTP_401_UNAUTHORIZED, NOT_SIGNED_IN)
    token = request.cookies.get(SESSION_COOKIE)
    claims = decode_token(token) if token else None
    if claims is None:
        raise not_signed_in
    if db.get(RevokedToken, str(claims["jti"])) is not None:
        raise not_signed_in
    try:
        user_id = int(claims["sub"])
    except (TypeError, ValueError):
        raise not_signed_in from None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise not_signed_in
    return user


def allowed_actions(role: str) -> list[Action]:
    """The actions a role may take, sorted; none for an unknown role."""
    try:
        return sorted(PERMISSIONS[Role(role)])
    except ValueError:
        return []


def can(role: str, action: Action) -> bool:
    return action in allowed_actions(role)


SIGNED_IN = "signed_in"

# What a guard's `pmo_guard` holds: one action, a set of actions, or `SIGNED_IN`.
Guard = Action | frozenset[Action] | str


def passes_guard(role: str, guard: Guard) -> bool:
    """Whether `role` gets past a guard, given its `pmo_guard`: one action needs that action, a
    set of actions needs one of them, and `SIGNED_IN` needs nothing more. Every guard here
    decides with this, and so does anything that asks ahead of a guard (app.projects)."""
    if isinstance(guard, Action):
        return can(role, guard)
    if isinstance(guard, frozenset):
        return any(can(role, action) for action in guard)
    return guard == SIGNED_IN


# How senior each role is when accepting a risk: a role may accept a band whose escalation owner
# ranks at or below it. Roles not listed accept no band.
ROLE_RANK: dict[Role, int] = {Role.PROJECT_MANAGER: 1, Role.SPONSOR: 2}


def may_accept_band(role: str, band: str | None, policy: RiskPolicy) -> bool:
    """True when `role` holds `risk:accept` and ranks at or above `band`'s escalation owner in
    the risk policy. False for an unscored risk (no band) or an unknown role or band."""
    if band is None or not can(role, Action.RISK_ACCEPT):
        return False
    owner = next((b.escalation_owner for b in policy.priority_bands if b.name == band), None)
    try:
        return ROLE_RANK.get(Role(role), 0) >= ROLE_RANK[Role(owner)]
    except (KeyError, ValueError):
        return False


def require(action: Action) -> Callable[..., User]:
    """A FastAPI dependency: the signed-in user, if their role allows `action`."""

    def guard(user: Annotated[User, Depends(current_user)]) -> User:
        if not passes_guard(user.role, action):
            raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN)
        return user

    guard.pmo_guard = action  # type: ignore[attr-defined]
    guard.__name__ = f"require_{action.value.replace(':', '_')}"
    return guard


def require_any(actions: frozenset[Action]) -> Callable[..., User]:
    """Like `require`, for a route that roles holding different actions may use: the user's role
    must hold at least one of `actions`."""

    def guard(user: Annotated[User, Depends(current_user)]) -> User:
        if not passes_guard(user.role, actions):
            raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN)
        return user

    guard.pmo_guard = actions  # type: ignore[attr-defined]
    guard.__name__ = "require_any_" + "_".join(sorted(a.value.replace(":", "_") for a in actions))
    return guard


# Records a refused attempt: (session, the signed-in user, the route's path parameters).
RefusalRecorder = Callable[[Session, User, dict[str, str]], None]


def require_audited(action: Action, record_refusal: RefusalRecorder) -> Callable[..., User]:
    """Like `require`, for decisions whose refusal is itself audited (a gate decision). When a
    signed-in user's role lacks `action`, `record_refusal` adds the audit row, which is committed
    before the 403. Nobody signed in is still a plain 401, with no row."""

    def guard(
        request: Request,
        user: Annotated[User, Depends(current_user)],
        db: Annotated[Session, Depends(get_db)],
    ) -> User:
        if not passes_guard(user.role, action):
            record_refusal(db, user, dict(request.path_params))
            db.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN)
        return user

    guard.pmo_guard = action  # type: ignore[attr-defined]
    guard.__name__ = f"require_audited_{action.value.replace(':', '_')}"
    return guard


def require_any_audited(
    actions: frozenset[Action], record_refusal: RefusalRecorder
) -> Callable[..., User]:
    """Like `require_audited`, for a decision that roles holding different actions take at
    different levels (a change request: a project manager's or a sponsor's). The role must hold
    at least one of `actions`; the route then checks the level itself."""

    def guard(
        request: Request,
        user: Annotated[User, Depends(current_user)],
        db: Annotated[Session, Depends(get_db)],
    ) -> User:
        if not passes_guard(user.role, actions):
            record_refusal(db, user, dict(request.path_params))
            db.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN)
        return user

    guard.pmo_guard = actions  # type: ignore[attr-defined]
    guard.__name__ = "require_any_audited_" + "_".join(
        sorted(a.value.replace(":", "_") for a in actions)
    )
    return guard


def signed_in(user: Annotated[User, Depends(current_user)]) -> User:
    """A guard for routes every signed-in user may use, whatever their role (`auth/me`)."""
    return user


signed_in.pmo_guard = SIGNED_IN  # type: ignore[attr-defined]


OWN_SUBMISSION = "you cannot decide on your own submission"


def not_own_submission(
    actor_id: int, contributors: Collection[int | None], reason: str = OWN_SUBMISSION
) -> None:
    """Separation of duties: nobody approves or decides on what they helped make (403).

    `contributors` are the user ids that made the subject. A gate passes only its requester
    (`{requested_by}`), so nobody decides a request they raised. A proposal passes everyone who
    contributed to the submitted copy (item 6.10), with `reason` saying which way they did.
    """
    if actor_id in contributors:
        raise HTTPException(status.HTTP_403_FORBIDDEN, reason)
