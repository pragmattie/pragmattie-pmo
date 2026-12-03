"""Read-only lists of clients and projects, and the portfolio dashboard. All need `project:read`.

`GET /portfolio/summary` (item 8.1) is every project past intake, one row each with its health,
budget, schedule, risk, next gate and report flags, plus the totals over every row under the
filters (`app.portfolio`), computed fresh on each read. Filters: `stage`, `sponsor`,
`project_manager`, `health` (`green`, `amber`, `red` or `none` for no published report),
`needs_attention`, and `show_stopped` for cancelled projects. Rows are paged in a stable order:
by stage, then name and id. It decides and changes nothing.
"""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import policy
from app import portfolio as dashboard
from app.agent_registry import effective_autonomy
from app.authz import Action, require
from app.board import GATE_NAMES_BY_ID
from app.config import get_settings
from app.db import get_db
from app.models import Client, Project
from app.risks import risk_policy
from app.schemas.common import DEFAULT_LIMIT, Limit, Offset, Page, paginate
from app.schemas.portfolio import (
    ClientOut,
    LineOut,
    PortfolioRowOut,
    PortfolioSummaryOut,
    PortfolioTotalsOut,
    ProjectOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["portfolio"], dependencies=[Depends(require(Action.PROJECT_READ))])


@router.get("/clients", response_model=Page[ClientOut])
def list_clients(
    db: Annotated[Session, Depends(get_db)], limit: Limit = DEFAULT_LIMIT, offset: Offset = 0
) -> Page[ClientOut]:
    # By name; the primary key breaks ties so pages are stable.
    rows, total = paginate(
        db, select(Client), order_by=(Client.name, Client.id), limit=limit, offset=offset
    )
    return Page[ClientOut](
        items=[ClientOut.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/projects", response_model=Page[ProjectOut])
def list_projects(
    db: Annotated[Session, Depends(get_db)],
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> Page[ProjectOut]:
    rows, total = paginate(
        db, select(Project), order_by=(Project.name, Project.id), limit=limit, offset=offset
    )
    return Page[ProjectOut](
        items=[ProjectOut.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


UNAVAILABLE = (
    "the portfolio dashboard isn't available yet: a person needs to apply the autonomy and risk "
    "policy files"
)
Name = Annotated[str | None, Query(min_length=1, max_length=200)]


def _row(row: dashboard.Row) -> PortfolioRowOut:
    fields = {k: v for k, v in vars(row).items() if k not in ("gate_waiting", "flags")}
    return PortfolioRowOut(
        **fields,
        next_gate_name=GATE_NAMES_BY_ID.get(row.next_gate) if row.next_gate else None,
        gate_waiting=[LineOut(**vars(line)) for line in row.gate_waiting],
        flags=[LineOut(**vars(line)) for line in row.flags],
        attention=row.attention,
    )


@router.get("/portfolio/summary", response_model=PortfolioSummaryOut)
def portfolio_summary(
    db: Annotated[Session, Depends(get_db)],
    stage: Literal["planning", "delivery", "closure", "closed"] | None = None,
    sponsor: Name = None,
    project_manager: Name = None,
    health: Literal["green", "amber", "red", "none"] | None = None,
    needs_attention: bool = False,
    show_stopped: bool = False,
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> PortfolioSummaryOut:
    filters = dashboard.Filters(
        stage, sponsor, project_manager, health, needs_attention, show_stopped
    )
    try:
        found = dashboard.dashboard(
            db,
            effective_autonomy(db, policy.get_autonomy()),
            filters,
            agent_mode=get_settings().agent_mode,
            risk_rules=risk_policy(),
        )
    except policy.PolicyError:
        logger.exception("a policy needed by the portfolio dashboard failed to load")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE) from None
    return PortfolioSummaryOut(
        items=[_row(r) for r in found.rows[offset : offset + limit]],
        total=len(found.rows),
        limit=limit,
        offset=offset,
        totals=PortfolioTotalsOut(**vars(found.totals)),
        sponsors=found.sponsors,
        project_managers=found.project_managers,
    )
