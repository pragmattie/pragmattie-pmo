"""The decision log (item 8.2): `GET /decisions` and `GET /decisions.csv`.

Every decision taken about a request or project, by a person, an agent, the simulated client, or
imported from v1, newest first, read through `app.decisions` (nothing is copied). Filters:
`project`, `kind`, `who` (`person`, `agent`, `simulated` or `v1`), `outcome`, and `date_from` /
`date_to` (inclusive). `ref` (a decision's `source_ref`) returns the page holding that decision
under the same filters and marks it; a ref that is unknown or outside the reader's view or the
filters gives the first page with `ref_found` false, never 403 or 404, so nothing leaks. The CSV
holds every row of the same filter, for an auditor.

Who may read it: a role with `audit:read` reads every decision. A sponsor or project manager reads
the decisions on the projects they are sponsor or project manager of, and gets 403 when they filter
on another project. Every other role gets 403. Nothing here changes a decision.
"""

import csv
import io
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import decisions as log
from app.authz import FORBIDDEN, Action, can, require
from app.db import get_db
from app.models import Project, User
from app.roles import Role
from app.schemas.common import DEFAULT_LIMIT, Limit, Offset
from app.schemas.decision import (
    ChoiceOut,
    DecisionOut,
    DecisionPageOut,
    DecisionRecordOut,
    ProjectChoiceOut,
)

router = APIRouter(tags=["decisions"])

# Roles that read their own projects' decisions without `audit:read`.
OWNERS = (Role.SPONSOR, Role.PROJECT_MANAGER)
NOT_YOURS = "you can read the decisions of your own projects only"

Kind = Annotated[str | None, Query(pattern=r"^[a-z0-9_]{1,64}$")]
Outcome = Annotated[str | None, Query(pattern=r"^[a-z0-9_]{1,64}$")]
ProjectId = Annotated[int | None, Query(ge=1)]
Ref = Annotated[str | None, Query(pattern=r"^[a-z_]{1,64}:\d{1,18}$")]


def _scope(db: Session, user: User, project: int | None) -> set[int] | None:
    """The projects `user` may read decisions of: None for all, or a sponsor's or project
    manager's own. 403 for any other role, or for a project that isn't theirs."""
    if can(user.role, Action.AUDIT_READ):
        return None
    if user.role not in OWNERS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN)
    own = log.own_projects(db, user)
    if project is not None and project not in own:
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_YOURS)
    return own


def _filters(
    project: ProjectId = None,
    kind: Kind = None,
    who: Literal["person", "agent", "simulated", "v1"] | None = None,
    outcome: Outcome = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> log.Filters:
    return log.Filters(project, kind, who, outcome, date_from, date_to)


Filters = Annotated[log.Filters, Depends(_filters)]
Reader = Annotated[User, Depends(require(Action.PROJECT_READ))]
Db = Annotated[Session, Depends(get_db)]


def _out(d: log.Decision) -> DecisionOut:
    return DecisionOut(
        when=d.when,
        kind=d.kind,
        kind_title=d.kind_title,
        summary=d.summary,
        subject_type=d.subject_type,
        subject_id=d.subject_id,
        subject_title=d.subject_title,
        project_id=d.project_id,
        project_name=d.project_name,
        request_id=d.request_id,
        actor=d.actor,
        actor_kind=d.actor_kind,
        actor_role=d.actor_role,
        outcome=d.outcome,
        reason=d.reason,
        source_ref=d.source_ref,
        record=DecisionRecordOut(**d.record),
    )


def _projects(db: Session, scope: set[int] | None) -> list[ProjectChoiceOut]:
    stmt = select(Project.id, Project.name).order_by(Project.name, Project.id)
    if scope is not None:
        stmt = stmt.where(Project.id.in_(scope))
    return [ProjectChoiceOut(id=id_, name=name) for id_, name in db.execute(stmt).all()]


@router.get("/decisions", response_model=DecisionPageOut)
def list_decisions(
    user: Reader,
    db: Db,
    filters: Filters,
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
    ref: Ref = None,
) -> DecisionPageOut:
    scope = _scope(db, user, filters.project_id)
    at = None
    if ref is None:
        found, total = log.page(db, filters, scope, limit=limit, offset=offset)
    else:
        found, total, at = log.page_at(db, ref, filters, scope, limit=limit)
        offset = at or 0
    return DecisionPageOut(
        items=[_out(d) for d in found],
        total=total,
        limit=limit,
        offset=offset,
        kinds=[ChoiceOut(id=k, title=title) for k, title in log.KINDS.items()],
        outcomes=[ChoiceOut(id=o, title=log.outcome_title(o)) for o in log.outcomes()],
        projects=_projects(db, scope),
        ref=ref if at is not None else None,
        ref_found=at is not None,
    )


CSV_COLUMNS = (
    "when",
    "kind",
    "decision",
    "subject",
    "project_id",
    "project",
    "who",
    "actor_kind",
    "outcome",
    "reason",
    "source_ref",
)


def _cell(value: object) -> str:
    """A CSV cell. Text a spreadsheet would run as a formula gets a leading quote."""
    text = "" if value is None else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def csv_row(d: log.Decision) -> list[str]:
    values = (
        d.when.isoformat(),
        d.kind_title,
        d.summary,
        d.subject_title,
        d.project_id,
        d.project_name,
        d.actor,
        d.actor_kind,
        d.outcome,
        d.reason,
        d.source_ref,
    )
    return [_cell(value) for value in values]


@router.get("/decisions.csv")
def export_decisions(user: Reader, db: Db, filters: Filters) -> Response:
    """Every decision under the filter, newest first, as CSV."""
    scope = _scope(db, user, filters.project_id)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    writer.writerows(csv_row(d) for d in log.read(db, filters, scope))
    return Response(
        out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="decisions.csv"'},
    )
