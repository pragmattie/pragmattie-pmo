"""Role x route, again, with a forged role claim (item 2.4), and on an imported project (9.5).

The 2.2 matrix (`tests/test_authz.py`) signs each role in honestly. Here every session token
claims a role other than the one in the database, signed with the real key, as if someone had
got a token minted with the wrong role. The API must go by the database row, never the claim.

The imported-project matrix runs every write route naming a project against that route's own
sample, with its project made imported: a role without the route's permission gets the route's
403, and a role holding it gets the 409 that says the project is read-only.
"""

import re

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session
from test_authz import GUARDED, SAMPLES, _expected, _request

from app.authz import Role, passes_guard
from app.db import engine
from app.main import app
from app.models import Project
from app.models.portfolio import IMPORTED
from app.projects import IMPORTED_READ_ONLY, route_guards
from app.security import CSRF_COOKIE, SESSION_COOKIE, issue_token

# The CSRF value `sign_in` (tests/conftest.py) sets as both cookie and header.
CSRF_VALUE = "test-csrf-value"

ROLES = list(Role)


def _forged_session(web, db, sign_in, real: Role, claimed: Role) -> None:
    user = sign_in(web, db, real)
    web.cookies.set(SESSION_COOKIE, issue_token(user.id, claimed).token)
    web.cookies.set(CSRF_COOKIE, CSRF_VALUE)


@pytest.mark.parametrize("real", ROLES)
@pytest.mark.parametrize(
    ("method", "path", "guard"), GUARDED, ids=[f"{m} {p}" for m, p, _ in GUARDED]
)
def test_a_claimed_admin_role_grants_nothing(web, db, sign_in, target, real, method, path, guard):
    _forged_session(web, db, sign_in, real, Role.ADMIN)
    response = _request(web, method, path, target.id)
    assert response.status_code == _expected(guard, real, method, path), response.text


@pytest.mark.parametrize(
    ("method", "path", "guard"), GUARDED, ids=[f"{m} {p}" for m, p, _ in GUARDED]
)
def test_a_claimed_lesser_role_takes_nothing_away(web, db, sign_in, target, method, path, guard):
    # The other direction: an admin whose token says auditor still has admin rights.
    _forged_session(web, db, sign_in, Role.ADMIN, Role.AUDITOR)
    response = _request(web, method, path, target.id)
    assert response.status_code == _expected(guard, Role.ADMIN, method, path), response.text


@pytest.mark.parametrize("claimed", ["superuser", "", "admin "])
def test_an_unknown_claimed_role_is_ignored(web, db, sign_in, claimed):
    user = sign_in(web, db, Role.AUDITOR)
    web.cookies.set(SESSION_COOKIE, issue_token(user.id, claimed).token)
    body = web.get("/api/v1/auth/me").json()
    assert body["role"] == "auditor"
    assert web.patch(f"/api/v1/users/{user.id}/role", json={"role": "admin"}).status_code == 403


def test_a_token_for_another_user_id_acts_as_that_user_only(web, db, sign_in, target):
    # A valid token names its user; the role is that user's own, whatever the token claims.
    sign_in(web, db, Role.ADMIN)
    web.cookies.set(SESSION_COOKIE, issue_token(target.id, Role.ADMIN).token)
    assert web.get("/api/v1/auth/me").json()["id"] == target.id
    assert web.get("/api/v1/audit").status_code == 403


# --- The matrix on an imported project (item 9.5)

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
NAMED_PROJECT = re.compile(r"/projects/(\d+)")


def _imported_routes() -> list[tuple[str, str, list]]:
    """Every unsafe route that names a project in its path, with the guards it depends on."""
    rows = []
    for route in iter_route_contexts(app.routes):
        if not isinstance(route.original_route, APIRoute):
            continue
        if "{project_id}" in route.path or "/projects/{subject_id}" in route.path:
            guards = route_guards(route.original_route.dependant)
            rows += [(m, route.path, guards) for m in sorted(route.methods & UNSAFE)]
    return rows


IMPORTED_ROUTES = _imported_routes()


def test_the_imported_matrix_covers_every_project_write_route():
    assert len(IMPORTED_ROUTES) > 40
    assert all((method, path) in SAMPLES for method, path, _ in IMPORTED_ROUTES)


@pytest.mark.parametrize(
    ("method", "path", "guards"), IMPORTED_ROUTES, ids=[f"{m} {p}" for m, p, _ in IMPORTED_ROUTES]
)
def test_an_imported_project_is_403_without_the_permission_and_409_with_it(
    web, db, sign_in, target, method, path, guards
):
    sample = SAMPLES[(method, path)](target.id)
    project_id = int(NAMED_PROJECT.search(sample["url"]).group(1))
    with Session(engine) as session:
        session.execute(update(Project).where(Project.id == project_id).values(origin=IMPORTED))
        session.commit()
    for role in Role:
        client = TestClient(app, base_url="http://localhost")
        sign_in(client, db, role)
        response = client.request(method, **sample)
        if all(passes_guard(role, guard) for guard in guards):
            assert response.status_code == 409, (role, response.text)
            assert response.json()["detail"] == IMPORTED_READ_ONLY
        else:
            assert response.status_code == 403, (role, response.text)
            assert response.json()["detail"] != IMPORTED_READ_ONLY
