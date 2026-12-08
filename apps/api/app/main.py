"""FastAPI application entry point."""

from fastapi import APIRouter, Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from app import __version__
from app.api import (
    agents,
    audit,
    auth,
    autonomy,
    board,
    changes,
    closure,
    decisions,
    delivery,
    ethics,
    gates,
    health,
    inbox,
    intake,
    orchestrator,
    plan,
    portfolio,
    projects,
    proposals,
    risk_library,
    risk_policy,
    risks,
    standards,
    status_reports,
    users,
)
from app.config import get_settings
from app.db import is_lock_conflict
from app.headers import BodyLimitMiddleware, SecurityHeadersMiddleware
from app.projects import read_only_if_imported
from app.standards import get_rules

LOCK_CONFLICT = "the data changed while you were saving; try again"


async def _lock_conflict(request: Request, exc: Exception) -> JSONResponse:
    """A deadlock or lock timeout is a clash with a parallel request, not a crash: 409. The
    session is rolled back when the request's `get_db` closes it. Any other database error is
    raised again and stays a 500."""
    if isinstance(exc, OperationalError) and is_lock_conflict(exc):
        return JSONResponse({"detail": LOCK_CONFLICT}, status_code=status.HTTP_409_CONFLICT)
    raise exc


def create_app() -> FastAPI:
    settings = get_settings()
    # The rules' titles for the standards lens are read once, at startup (read only).
    get_rules()
    # The interactive docs and the OpenAPI schema are served only in dev and test.
    docs = settings.app_env in ("dev", "test")
    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
        swagger_ui_oauth2_redirect_url=None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Added last, so they run first: an oversized body is refused before CORS or any route sees
    # it, and the security headers go on every response, the 413 included.
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_exception_handler(OperationalError, _lock_conflict)
    # Every unsafe method under /api/v1 needs the CSRF header (login excepted). Every route also
    # needs a guard from app/authz.py, except those on OPEN_PATHS; a test checks this.
    api = APIRouter(prefix="/api/v1", dependencies=[Depends(auth.require_csrf)])
    # An imported project is read-only (item 8.5): every router with project routes refuses an
    # unsafe request on one with a 409; a test runs each such route to check.
    read_only = [Depends(read_only_if_imported)]
    api.include_router(health.router)
    api.include_router(auth.router)
    api.include_router(agents.router)
    api.include_router(audit.router)
    api.include_router(autonomy.router)
    api.include_router(board.router)
    api.include_router(changes.router, dependencies=read_only)
    api.include_router(closure.router, dependencies=read_only)
    api.include_router(decisions.router)
    api.include_router(ethics.router, dependencies=read_only)
    api.include_router(delivery.router, dependencies=read_only)
    api.include_router(inbox.router)
    api.include_router(intake.router)
    api.include_router(orchestrator.router)
    api.include_router(gates.router)
    api.include_router(gates.project_router, dependencies=read_only)
    api.include_router(portfolio.router)
    api.include_router(projects.router, dependencies=read_only)
    api.include_router(plan.router, dependencies=read_only)
    api.include_router(proposals.router, dependencies=read_only)
    api.include_router(risk_library.router)
    api.include_router(risk_policy.router)
    api.include_router(risks.router, dependencies=read_only)
    api.include_router(risks.escalations_router)
    api.include_router(standards.router)
    api.include_router(status_reports.router, dependencies=read_only)
    api.include_router(users.router)
    app.include_router(api)
    return app


app = create_app()
