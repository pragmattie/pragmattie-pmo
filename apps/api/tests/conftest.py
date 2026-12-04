import os
import tempfile
from functools import cache
from pathlib import Path

import pytest

# Tests use a throwaway SQLite file, set before the app is imported.
_db_dir = tempfile.mkdtemp()
os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_db_dir, 'test.db')}"
# Cheap argon2 parameters keep the suite fast; production uses the defaults in app/config.py.
os.environ["ARGON2_TIME_COST"] = "1"
os.environ["ARGON2_MEMORY_COST"] = "1024"
os.environ["ARGON2_PARALLELISM"] = "1"
# The test client talks plain http, so it would not send Secure cookies back. Tests that check
# the Secure flag turn this on themselves; the real default is on (see app/config.py).
os.environ["COOKIE_SECURE"] = "false"


def _policies_with_drafts() -> str:
    """A policies directory for the run: the applied files, with each draft pending in
    ci/proposed/policies/ in its place, so the code is tested against the files it was built for
    (item 8.4 makes the gates file's `ethics_review` section required). Once a person applies the
    drafts, this is a copy of policies/."""
    import shutil

    root = Path(__file__).resolve().parents[3]
    target = Path(tempfile.mkdtemp()) / "policies"
    target.mkdir()
    for folder in (root / "policies", root / "ci" / "proposed" / "policies"):
        for path in folder.glob("*.yaml"):
            shutil.copy(path, target)
    return str(target)


os.environ["POLICIES_DIR"] = _policies_with_drafts()

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

# How the tests marked `mysql` ended in this run (see `--require-mysql`).
_MYSQL_OUTCOMES = {"skipped": 0, "passed": 0}


def pytest_addoption(parser):
    parser.addoption(
        "--require-mysql",
        action="store_true",
        help="fail the run if a test marked mysql is skipped, or if none runs (CI uses this)",
    )


def pytest_runtest_logreport(report):
    """Count how tests marked `mysql` ended, for `--require-mysql`."""
    if "mysql" not in report.keywords:
        return
    if report.skipped:
        _MYSQL_OUTCOMES["skipped"] += 1
    elif report.when == "call" and report.passed:
        _MYSQL_OUTCOMES["passed"] += 1


def pytest_sessionfinish(session, exitstatus):
    """With `--require-mysql`, a skipped MySQL test is a failure: otherwise a missing
    TEST_MYSQL_URL would let CI pass without testing anything."""
    if not session.config.getoption("--require-mysql"):
        return
    skipped, passed = _MYSQL_OUTCOMES["skipped"], _MYSQL_OUTCOMES["passed"]
    if skipped or not passed:
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(
                f"--require-mysql: {skipped} mysql test(s) skipped, {passed} passed; "
                "set TEST_MYSQL_URL to a throwaway MySQL database",
                red=True,
            )
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _sign_in(web: TestClient, db, role: str, email: str | None = None):
    """Add an active user with `role` and give `web` a session and CSRF cookie for them.

    The session token is issued directly (no password check), so this is quick; test_auth.py
    covers the real login. The tables must exist (each test file's `db` fixture makes them).
    """
    from app.models import User
    from app.security import CSRF_COOKIE, SESSION_COOKIE, issue_token

    user = User(
        email=email or f"{role.replace('_', '.')}@pmo.example",
        display_name=role.replace("_", " ").title(),
        password_hash="not-a-real-hash",
        role=role,
    )
    db.add(user)
    db.commit()
    web.cookies.set(SESSION_COOKIE, issue_token(user.id, role).token)
    web.cookies.set(CSRF_COOKIE, "test-csrf-value")
    web.headers["X-CSRF-Token"] = "test-csrf-value"
    return user


@pytest.fixture
def sign_in():
    """`sign_in(client, db, role)` signs `client` in as a new user with that role."""
    return _sign_in


@pytest.fixture(autouse=True)
def _reset_login_limiter():
    """The login rate limiter is per process, so every test starts with a clean count."""
    from app.api.auth import login_limiter

    login_limiter.reset()
    yield
    login_limiter.reset()


# The starter risk library is drafted in ci/proposed/policies/ and applied to policies/ by a
# person. Until it is applied, tests read the draft, so the library's routes can be tested.
REPO_ROOT = Path(__file__).resolve().parents[3]
APPLIED_POLICIES = REPO_ROOT / "policies"
DRAFT_POLICIES = REPO_ROOT / "ci" / "proposed" / "policies"


def risk_library_dir() -> Path:
    """Where the risk library is: policies/ once applied, else the draft."""
    if (APPLIED_POLICIES / "risk-library.yaml").exists():
        return APPLIED_POLICIES
    return DRAFT_POLICIES


@cache
def _test_risk_library():
    from app.policy import load_risk_library

    return load_risk_library(risk_library_dir())


@pytest.fixture(autouse=True)
def _risk_library(monkeypatch):
    from app import policy

    monkeypatch.setattr(policy, "get_risk_library", _test_risk_library)


@pytest.fixture
def gates_policy(tmp_path, monkeypatch):
    """Point the API at a policies directory holding the gates file, for the gate routes."""
    from policy_files import gates_policy_dir

    from app.config import get_settings
    from app.policy import get_policies

    monkeypatch.setattr(get_settings(), "policies_dir", gates_policy_dir(tmp_path))
    get_policies.cache_clear()
    yield
    get_policies.cache_clear()


# The changes policy is drafted in ci/proposed/policies/ and applied to policies/ by a person.
# Until it is applied, tests read the draft, so the change request routes can be tested.
@cache
def _test_changes():
    from policy_files import changes_dir

    from app.policy import load_changes

    return load_changes(changes_dir())


@pytest.fixture(autouse=True)
def _changes_policy(monkeypatch):
    from app import policy

    monkeypatch.setattr(policy, "get_changes", _test_changes)


# The autonomy policy is drafted in ci/proposed/policies/ and applied to policies/ by a person.
# Until it is applied, tests read the draft, so the autonomy route can be tested.
@cache
def _test_autonomy():
    from policy_files import autonomy_dir

    from app.policy import load_autonomy

    return load_autonomy(autonomy_dir())


@pytest.fixture(autouse=True)
def _autonomy_policy(monkeypatch):
    from app import policy

    monkeypatch.setattr(policy, "get_autonomy", _test_autonomy)


# The reporting policy is drafted in ci/proposed/policies/ and applied to policies/ by a person.
# Tests use a fixture copy of the draft, so the ratings they check don't move when a person
# changes a limit in the applied file.
@cache
def _test_reporting():
    from app.policy import load_reporting

    return load_reporting(Path(__file__).parent / "fixtures" / "policies" / "reporting")


@pytest.fixture(autouse=True)
def _reporting_policy(monkeypatch):
    from app import policy

    monkeypatch.setattr(policy, "get_reporting", _test_reporting)
