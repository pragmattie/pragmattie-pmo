"""The demo commands (item 10.1): `python -m app.demo reset` and `python -m app.demo check`.

The reset's guard, its dry run and its apply run on the SQLite test database (the guard reads
the settings it is given, so a local MySQL-looking URL lets the apply reach the seed here).
Each check is run for pass, warn and fail where SQLite can show it; the HTTP calls are stubbed.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import demo, seed
from app.config import Settings
from app.db import engine
from app.imports.pragmattie_sync.importer import IMPORT_KEY
from app.models import (
    AuditDecision,
    Base,
    Client,
    OrchestratorAction,
    Project,
    ProjectRequest,
    Risk,
    User,
)
from app.models.base import utcnow
from app.orchestrator import LEASE_NAME, ORCHESTRATOR

REPO_ROOT = Path(__file__).resolve().parents[3]
JWT = "j" * 40
# Built from pieces, so the repository's secret scan doesn't take them for real secrets.
FAKE_KEY = "-".join(("sk", "ant", "fake", "key", "0123456789abcdef"))
FAKE_DB_SECRET = "-".join(("s3cret", "db", "pass", "word"))
LOCAL_URL = f"mysql+pymysql://pmo:{FAKE_DB_SECRET}@localhost:3307/pragmattie_pmo"


def _settings(**overrides) -> Settings:
    # Pinned here, so the environment the tests run in can't change what a check sees.
    values = {
        "app_env": "dev",
        "database_url": LOCAL_URL,
        "database_ca_cert": None,
        "jwt_secret": JWT,
        "anthropic_api_key": None,
        "agent_mode": "off",
        "orchestrator_mode": "off",
        "orchestrator_daily_cap_usd": Decimal("5.00"),
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def db():
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            yield session
    finally:
        Base.metadata.drop_all(engine)


@pytest.fixture
def seeded(db):
    seed.seed(db, reset=True)
    db.commit()
    return db


def _counts(db: Session) -> tuple[int, ...]:
    models = (AuditDecision, Client, Project, ProjectRequest, Risk, User, OrchestratorAction)
    return tuple(db.scalar(select(func.count()).select_from(m)) for m in models)


def _no_seed(*args, **kwargs):
    raise AssertionError("the seed must not run")


# --- reset: the guard


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"app_env": "prod"}, "APP_ENV is prod"),
        ({"app_env": "test"}, "APP_ENV is test"),
        ({"database_url": "mysql+pymysql://u:p@mysql-x.aivencloud.example:12345/d"}, "not local"),
        ({"database_url": "mysql+pymysql://u:p@10.0.0.5/d"}, "not local"),
        ({"database_url": "sqlite:///./demo.db"}, "not local"),
        ({"database_ca_cert": "/certs/ca.pem"}, "TLS is on"),
        ({"database_url": LOCAL_URL + "?ssl_ca=/certs/ca.pem"}, "TLS is on"),
    ],
)
def test_reset_refuses_unless_dev_local_and_without_tls(
    db, monkeypatch, capsys, tmp_path, overrides, reason
):
    monkeypatch.setattr(seed, "main", _no_seed)
    monkeypatch.setattr(seed, "seed_users", _no_seed)
    before = _counts(db)
    for apply in (False, True):
        code = demo.run_reset(_settings(**overrides), apply=apply, password_file=None)
        assert code == 2
        err = capsys.readouterr().err
        assert err.startswith("Refused:") and reason in err and "Nothing was changed" in err
        # The host and the URL are never named.
        assert "aivencloud" not in err and "10.0.0.5" not in err and "://" not in err
    assert _counts(db) == before


@pytest.mark.parametrize("host", demo.LOCAL_HOSTS)
def test_reset_guard_accepts_each_local_host(host):
    url = f"mysql+pymysql://u:p@{host}:3306/pragmattie_pmo"
    assert demo.reset_refusal(_settings(database_url=url)) is None


def test_reset_guard_accepts_the_db_parts_compose_gives():
    settings = Settings(
        _env_file=None,
        app_env="dev",
        db_host="db",
        db_user="pmo",
        db_password="p@ss:word/#",
        jwt_secret=JWT,
        database_url=None,
        database_ca_cert=None,
    )
    assert demo.reset_refusal(settings) is None


# --- reset: the dry run and the apply


def test_dry_run_says_what_it_would_do_and_changes_nothing(seeded, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(seed, "main", _no_seed)
    monkeypatch.setattr(seed, "seed_users", _no_seed)
    folder = tmp_path / ".demo"
    folder.mkdir()
    monkeypatch.setattr(demo, "CONTAINER_DEMO_DIR", folder)
    path = folder / "passwords.txt"
    before = _counts(seeded)
    assert demo.main(["reset"]) == 2  # the test settings are not dev: refused
    capsys.readouterr()
    assert demo.run_reset(_settings(), apply=False, password_file=path) == 0
    out = capsys.readouterr().out
    assert out.startswith("Dry run: nothing was changed.")
    assert "python -m app.seed --reset" in out and "python -m app.seed users" in out
    assert str(path) in out
    assert not path.exists()  # checked, never created
    assert _counts(seeded) == before


@pytest.mark.parametrize("where", ["not-ignored", "missing-demo", "host-demo"])
def test_dry_run_refuses_the_password_files_the_apply_refuses(
    db, monkeypatch, capsys, tmp_path, where
):
    monkeypatch.setattr(seed, "main", _no_seed)
    if where == "not-ignored":
        path = REPO_ROOT / "apps" / "api" / "not-ignored-demo.txt"
    elif where == "missing-demo":
        monkeypatch.setattr(demo, "CONTAINER_DEMO_DIR", tmp_path / ".demo")
        path = tmp_path / ".demo" / "passwords.txt"
    else:  # a host folder named .demo that git doesn't ignore
        (tmp_path / ".demo").mkdir()
        path = tmp_path / ".demo" / "passwords.txt"
    for apply in (False, True):
        assert demo.run_reset(_settings(), apply=apply, password_file=path) == 2
        captured = capsys.readouterr()
        assert captured.err.startswith("Refused: ") and "Dry run" not in captured.out
    assert not path.exists()


def test_apply_refuses_to_print_passwords_in_ci(db, monkeypatch, capsys):
    monkeypatch.setenv("CI", "true")
    monkeypatch.setattr(seed, "main", _no_seed)
    before = _counts(db)
    assert demo.run_reset(_settings(), apply=True, password_file=None) == 2
    assert "CI is set" in capsys.readouterr().err
    assert _counts(db) == before


def test_apply_refuses_a_password_file_outside_demo_that_git_does_not_ignore(
    db, monkeypatch, capsys, tmp_path
):
    monkeypatch.setattr(seed, "main", _no_seed)
    path = REPO_ROOT / "apps" / "api" / "not-ignored-demo.txt"
    assert demo.run_reset(_settings(), apply=True, password_file=path) == 2
    assert "not git-ignored" in capsys.readouterr().err
    assert not path.exists()


def test_apply_resets_and_writes_the_passwords_to_the_demo_folder(
    db, monkeypatch, capsys, tmp_path
):
    monkeypatch.setenv("CI", "true")  # a file is given, so CI doesn't stop it
    folder = tmp_path / ".demo"
    folder.mkdir()
    monkeypatch.setattr(demo, "CONTAINER_DEMO_DIR", folder)
    path = folder / "passwords.txt"
    assert demo.run_reset(_settings(), apply=True, password_file=path) == 0
    out = capsys.readouterr().out
    written = path.read_text(encoding="utf-8")
    rows = written.splitlines()[1 : len(seed.demo_users()) + 1]
    assert written.startswith("role") and all(f"@{seed.DEMO_DOMAIN}" in row for row in rows)
    for line in rows:
        assert line.split()[-1] not in out  # no password reaches the terminal
    actions = [
        row["action"]
        for row in db.scalars(
            select(AuditDecision.action_taken).where(AuditDecision.agent == "seed")
        )
    ]
    assert "reset_portfolio" in actions and "seed_demo_users" in actions
    assert db.scalar(select(Project).where(Project.import_key == IMPORT_KEY)) is not None


def test_apply_refuses_while_an_orchestrator_pass_holds_its_lease(
    seeded, monkeypatch, capsys, tmp_path
):
    from app.models import OrchestratorLease

    monkeypatch.setattr(seed, "main", _no_seed)
    monkeypatch.setattr(seed, "seed_users", _no_seed)
    folder = tmp_path / ".demo"
    folder.mkdir()
    monkeypatch.setattr(demo, "CONTAINER_DEMO_DIR", folder)
    path = folder / "passwords.txt"
    seeded.add(
        OrchestratorLease(
            name=LEASE_NAME, holder="pass-1", expires_at=utcnow() + timedelta(minutes=10)
        )
    )
    seeded.commit()
    before = _counts(seeded)
    assert demo.run_reset(_settings(), apply=True, password_file=path) == 2
    err = capsys.readouterr().err
    assert err.startswith("Refused: an orchestrator pass holds its lease until ")
    assert "docker compose stop orchestrator" in err and "Nothing was changed" in err
    assert not path.exists()
    assert _counts(seeded) == before
    # The dry run still says what it would do; it never touches the lease.
    assert demo.run_reset(_settings(), apply=False, password_file=path) == 0
    assert "lease" in capsys.readouterr().out
    # Once the lease is released (expires_at in the past), the guard lets the reset through.
    lease = seeded.get(OrchestratorLease, LEASE_NAME)
    lease.expires_at = utcnow() - timedelta(seconds=1)
    seeded.commit()
    assert demo.lease_refusal() is None


def test_apply_refuses_a_missing_demo_folder(db, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(seed, "main", _no_seed)
    monkeypatch.setattr(demo, "CONTAINER_DEMO_DIR", tmp_path / ".demo")
    path = tmp_path / ".demo" / "passwords.txt"
    assert demo.run_reset(_settings(), apply=True, password_file=path) == 2
    assert "does not exist" in capsys.readouterr().err


def test_only_the_container_demo_folder_skips_the_git_check(db, monkeypatch, capsys, tmp_path):
    # A host folder named .demo that git doesn't ignore gets the seed's check, and is refused.
    monkeypatch.setattr(seed, "main", _no_seed)
    folder = tmp_path / ".demo"
    folder.mkdir()
    path = folder / "passwords.txt"
    assert demo.CONTAINER_DEMO_DIR == Path("/app/.demo")
    with pytest.raises(seed.PasswordFileRefused):
        demo.check_password_file(path)
    assert demo.run_reset(_settings(), apply=True, password_file=path) == 2
    assert capsys.readouterr().err
    assert not path.exists()


# --- check: one check at a time


def _ctx(db, settings=None, fetch=None, **kw) -> demo.Context:
    ctx = demo.Context(settings or _settings(), db, fetch=fetch or (lambda url: 200), **kw)
    ctx.db_ok = db is not None
    return ctx


def test_database_warns_on_sqlite(db):
    ctx = _ctx(db)
    ctx.db_ok = False
    status, reason = demo.check_database(ctx)
    assert status == demo.WARN and "SQLite" in reason and ctx.db_ok


class _FakeMySQL:
    """A session stand-in that answers `select version()` as MySQL would."""

    def __init__(self, version: str):
        self.version = version

    def get_bind(self):
        return type("Bind", (), {"dialect": type("Dialect", (), {"name": "mysql"})()})()

    def scalar(self, statement):
        return self.version


@pytest.mark.parametrize(
    ("version", "status"),
    [("8.4.3", demo.PASS), ("8.4", demo.PASS), ("8.0.39", demo.FAIL), ("9.1.0", demo.FAIL)],
)
def test_database_passes_only_mysql_8_4(version, status):
    assert demo.check_database(_ctx(_FakeMySQL(version)))[0] == status


def test_migrations_pass_at_head_and_fail_otherwise(db):
    assert demo.check_migrations(_ctx(db))[0] == demo.FAIL  # no version table: not migrated
    db.execute(text("create table alembic_version (version_num varchar(32) primary key)"))
    db.execute(text("insert into alembic_version values ('0001')"))
    status, reason = demo.check_migrations(_ctx(db))
    assert status == demo.FAIL and "upgrade head" in reason
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    (head,) = ScriptDirectory.from_config(Config(str(demo.ALEMBIC_INI))).get_heads()
    db.execute(text("update alembic_version set version_num = :head"), {"head": head})
    assert demo.check_migrations(_ctx(db))[0] == demo.PASS
    db.execute(text("drop table alembic_version"))
    db.commit()


@pytest.fixture
def policies_at(monkeypatch):
    """Point the policy loader's getters at another directory for one test."""
    from app.config import get_settings

    def point(directory: Path) -> None:
        monkeypatch.setattr(get_settings(), "policies_dir", directory)

    yield point
    for _, get in demo.POLICY_GETTERS:
        get.cache_clear()


def test_policies_pass_and_fail(tmp_path, policies_at):
    assert demo.check_policies(_ctx(None))[0] == demo.PASS
    policies_at(tmp_path)
    status, reason = demo.check_policies(_ctx(None))
    assert status == demo.FAIL and "tiers" in reason


def test_standards_map_passes_and_fails(tmp_path):
    good = _settings(standards_map_path=REPO_ROOT / "docs" / "standards-map.yaml")
    assert demo.check_standards(_ctx(None, good))[0] == demo.PASS
    missing = _settings(standards_map_path=tmp_path / "none.yaml")
    assert demo.check_standards(_ctx(None, missing))[0] == demo.FAIL


def test_portfolio_passes_warns_and_fails(seeded):
    assert demo.check_portfolio(_ctx(seeded))[0] == demo.PASS
    project = seeded.scalar(select(Project).where(Project.seed_key == seed.PROJECTS[0]["seed_key"]))
    project.stage = "closed"
    seeded.flush()
    assert demo.check_portfolio(_ctx(seeded))[0] == demo.WARN
    project.seed_key = None
    seeded.flush()
    assert demo.check_portfolio(_ctx(seeded))[0] == demo.FAIL


def test_pragmattie_sync_passes_and_fails(seeded):
    assert demo.check_pragmattie_sync(_ctx(seeded))[0] == demo.PASS
    project = seeded.scalar(select(Project).where(Project.import_key == IMPORT_KEY))
    project.origin = "native"
    seeded.flush()
    assert demo.check_pragmattie_sync(_ctx(seeded))[0] == demo.FAIL
    project.import_key = None
    seeded.flush()
    status, reason = demo.check_pragmattie_sync(_ctx(seeded))
    assert status == demo.FAIL and "not imported" in reason


def test_users_pass_and_fail(seeded):
    assert demo.check_users(_ctx(seeded))[0] == demo.PASS
    sponsor = seeded.scalar(select(User).where(User.role == seed.SPONSOR))
    sponsor.locked_until = utcnow() + timedelta(minutes=10)
    seeded.flush()
    status, reason = demo.check_users(_ctx(seeded))
    assert status == demo.FAIL and "locked out: sponsor" in reason
    sponsor.locked_until = utcnow() - timedelta(minutes=1)  # a lock that has run out
    seeded.flush()
    assert demo.check_users(_ctx(seeded))[0] == demo.PASS
    sponsor.is_active = False
    seeded.flush()
    assert "inactive: sponsor" in demo.check_users(_ctx(seeded))[1]
    seeded.delete(sponsor)
    seeded.flush()
    assert "missing: sponsor" in demo.check_users(_ctx(seeded))[1]


def test_the_inactive_ethics_reviewer_is_expected(seeded):
    reviewer = seeded.scalar(select(User).where(User.role == "ethics_reviewer"))
    assert reviewer is not None and not reviewer.is_active
    assert demo.check_users(_ctx(seeded))[0] == demo.PASS


def test_api_and_web_pass_and_fail():
    asked = []

    def fetch(url):
        asked.append(url)
        return 200

    ctx = _ctx(None, fetch=fetch, api_url="http://api:8000/", web_url="http://web:5173")
    assert demo.check_api(ctx)[0] == demo.PASS and demo.check_web(ctx)[0] == demo.PASS
    assert asked == ["http://api:8000/api/v1/health", "http://web:5173"]

    def down(url):
        raise ConnectionRefusedError(111, "refused")

    status, reason = demo.check_api(_ctx(None, fetch=down))
    assert status == demo.FAIL and "ConnectionRefusedError" in reason
    assert demo.check_web(_ctx(None, fetch=lambda url: 403))[0] == demo.FAIL


def test_http_status_refuses_other_schemes():
    with pytest.raises(OSError):
        demo.http_status("file:///etc/passwd")


def test_modes_warn_when_off_and_pass_when_on():
    off = _ctx(None, _settings(agent_mode="off", orchestrator_mode="off"))
    assert demo.check_agent_mode(off)[0] == demo.WARN
    assert demo.check_orchestrator_mode(off)[0] == demo.WARN
    on = _ctx(None, _settings(agent_mode="enforce", orchestrator_mode="shadow"))
    assert demo.check_agent_mode(on) == (demo.PASS, "enforce")
    assert demo.check_orchestrator_mode(on) == (demo.PASS, "shadow")


def test_anthropic_key_passes_warns_and_fails():
    assert demo.check_anthropic_key(_ctx(None, _settings(anthropic_api_key=FAKE_KEY))) == (
        demo.PASS,
        "set",
    )
    assert demo.check_anthropic_key(_ctx(None, _settings()))[0] == demo.WARN
    live = _settings(orchestrator_mode="enforce")
    assert demo.check_anthropic_key(_ctx(None, live))[0] == demo.FAIL


def test_daily_cap_passes_and_warns():
    assert demo.check_daily_cap(_ctx(None, _settings())) == (demo.PASS, "US$5.00 a day")
    zero = _settings(orchestrator_daily_cap_usd=Decimal("0"))
    assert demo.check_daily_cap(_ctx(None, zero))[0] == demo.WARN


def test_last_pass_warns_never_ran_and_reads_real_rows_only(seeded):
    # The seeded history has orchestrator rows, but they picture runs that never happened.
    assert demo.check_last_pass(_ctx(seeded)) == (demo.WARN, "never ran")
    from app.audit import record_decision

    record_decision(
        seeded,
        agent=ORCHESTRATOR,
        trigger="orchestrator",
        subject_type="pass",
        subject_id="1",
        status="ok",
    )
    seeded.flush()
    status, reason = demo.check_last_pass(_ctx(seeded))
    assert status == demo.PASS and reason.startswith("last ran ") and reason.endswith(" UTC")


def test_last_pass_reads_the_lease_when_a_pass_found_nothing_to_do(seeded):
    from app.models import OrchestratorLease

    released = datetime(2026, 12, 1, 9, 30)
    seeded.add(OrchestratorLease(name=LEASE_NAME, holder="pass-1", expires_at=released))
    seeded.flush()
    assert demo.check_last_pass(_ctx(seeded)) == (demo.PASS, "last ran 2026-12-01 09:30 UTC")
    # A lease still held (expiring later) may be a pass that crashed: it counts only once it
    # has been released or has expired, so it never reads as "last ran now".
    lease = seeded.get(OrchestratorLease, LEASE_NAME)
    lease.expires_at = utcnow() + timedelta(minutes=10)
    seeded.flush()
    assert demo.check_last_pass(_ctx(seeded)) == (demo.WARN, "never ran")


def test_without_a_database_the_database_checks_fail_and_the_rest_run():
    class Broken:
        def get_bind(self):
            from sqlalchemy.exc import OperationalError

            raise OperationalError("select 1", {}, Exception("refused"))

        def rollback(self):
            pass

    ctx = demo.Context(_settings(), Broken(), fetch=lambda url: 200)
    lines = {line.name: line for line in demo.run_checks(ctx)}
    assert lines["database"].status == demo.FAIL
    assert lines["database"].reason == "database error (OperationalError)"
    assert lines["demo users"].reason == "not checked: the database did not answer"
    assert lines["policies"].status == demo.PASS


def test_a_check_that_raises_any_error_prints_one_fail_line_naming_its_type_only(
    monkeypatch,
):
    def broken(ctx):
        raise ValueError(f"could not read {LOCAL_URL}")

    checks = tuple(
        demo.Check(c.name, broken, c.needs_db) if c.name == "standards map" else c
        for c in demo.CHECKS
    )
    monkeypatch.setattr(demo, "CHECKS", checks)
    lines = demo.run_checks(demo.Context(_settings(), None, fetch=lambda url: 200))
    assert len(lines) == len(demo.CHECKS)
    line = next(line for line in lines if line.name == "standards map")
    assert (line.status, line.reason) == (demo.FAIL, "the check stopped (ValueError)")
    assert all(LOCAL_URL not in str(line) and FAKE_DB_SECRET not in str(line) for line in lines)
    assert next(line for line in lines if line.name == "web app").status == demo.PASS


# --- check: the web URL it defaults to (item 11.10)

COMPOSE_URL = f"mysql+pymysql://pmo:{FAKE_DB_SECRET}@db:3306/pragmattie_pmo"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"database_url": COMPOSE_URL}, "http://web:5173"),
        ({}, "http://localhost:5173"),  # localhost: run on the host
        ({"database_url": COMPOSE_URL, "app_env": "test"}, "http://localhost:5173"),
        ({"database_url": "not a url"}, "http://localhost:5173"),
    ],
)
def test_check_defaults_the_web_url_to_web_only_in_dev_inside_compose(overrides, expected):
    assert demo.default_web_url(_settings(**overrides)) == expected


def test_web_url_default_reads_the_db_parts_compose_gives():
    settings = Settings(
        _env_file=None,
        app_env="dev",
        db_host="db",
        db_user="pmo",
        db_password="p@ss:word/#",
        jwt_secret=JWT,
        database_url=None,
        database_ca_cert=None,
    )
    assert demo.default_web_url(settings) == demo.COMPOSE_WEB_URL


@pytest.mark.parametrize(
    ("database_url", "argv", "expected"),
    [
        (COMPOSE_URL, [], "http://web:5173"),
        (LOCAL_URL, [], "http://localhost:5173"),
        (COMPOSE_URL, ["--web-url", "http://elsewhere:5173"], "http://elsewhere:5173"),
    ],
)
def test_check_command_passes_the_default_or_the_given_web_url(
    monkeypatch, database_url, argv, expected
):
    seen = {}
    monkeypatch.setattr(demo, "get_settings", lambda: _settings(database_url=database_url))
    monkeypatch.setattr(
        demo, "run_check", lambda settings, api_url, web_url: seen.update(web_url=web_url) or 0
    )
    assert demo.main(["check", *argv]) == 0
    assert seen["web_url"] == expected


def test_check_help_names_both_web_url_defaults(capsys):
    with pytest.raises(SystemExit):
        demo.main(["check", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert "http://web:5173 when APP_ENV is dev and the database host is db" in out
    assert "otherwise http://localhost:5173" in out


# --- check: the command and its output


def _check_output(monkeypatch, capsys, settings: Settings) -> tuple[int, str]:
    monkeypatch.setattr(demo, "http_status", lambda url: 200)
    code = demo.run_check(settings, demo.DEFAULT_API_URL, demo.DEFAULT_WEB_URL)
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_check_prints_one_line_per_check_and_exits_1_on_a_failure(seeded, monkeypatch, capsys):
    code, out = _check_output(monkeypatch, capsys, _settings())
    lines = out.splitlines()
    assert len(lines) == len(demo.CHECKS) + 1
    for line, check in zip(lines, demo.CHECKS, strict=False):
        assert line.split()[0] in {"PASS", "WARN", "FAIL"} and f"{check.name}:" in line
    assert code == 1  # the test database is not migrated by Alembic: migrations fail
    assert "FAIL  migrations" in out and "WARN  database" in out


def test_no_check_prints_the_database_url_a_password_or_the_key(
    seeded, monkeypatch, capsys, policies_at
):
    policies_at(Path("/nowhere/policies"))  # a failing check, so its message is printed
    logins = seed.seed_users(seeded)
    seeded.commit()
    settings = _settings(
        anthropic_api_key=FAKE_KEY,
        agent_mode="enforce",
        orchestrator_mode="enforce",
    )
    code, out = _check_output(monkeypatch, capsys, settings)
    assert code == 1
    secrets = [FAKE_KEY, FAKE_DB_SECRET, LOCAL_URL, "mysql+pymysql://", "localhost:3307"]
    secrets += [login.password for login in logins]
    for secret in secrets:
        assert secret not in out
    # The reset's refusal and dry run name no secret either.
    for overrides in ({"app_env": "prod"}, {}):
        demo.run_reset(
            _settings(anthropic_api_key=FAKE_KEY, **overrides), apply=False, password_file=None
        )
        captured = capsys.readouterr()
        for secret in secrets:
            assert secret not in captured.out + captured.err


# --- Docker Compose and the README


def _compose() -> dict:
    return yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def test_compose_runs_the_orchestrator_only_under_the_agents_profile():
    services = _compose()["services"]
    assert services["orchestrator"]["profiles"] == ["agents"]
    assert [name for name, s in services.items() if "profiles" in s] == ["orchestrator"]
    assert {"db", "api", "web"} <= set(services)  # what a plain `docker compose up` starts


def test_compose_orchestrator_shares_the_api_image_database_and_settings():
    services = _compose()["services"]
    api, agents = services["api"], services["orchestrator"]
    assert agents["build"] == api["build"] == "./apps/api"
    assert agents["command"] == "python -m app.orchestrator run"
    for key in ("APP_ENV", "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME"):
        assert agents["environment"][key] == api["environment"][key]
    for key in ("AGENT_MODE", "ORCHESTRATOR_MODE", "ORCHESTRATOR_DAILY_CAP_USD"):
        assert agents["environment"][key].startswith("${") and key in agents["environment"][key]
        assert agents["environment"][key] == api["environment"][key]
    assert agents["environment"]["ANTHROPIC_API_KEY"] == "${ANTHROPIC_API_KEY:-}"
    assert agents["depends_on"]["db"]["condition"] == "service_healthy"
    assert "api" in agents["depends_on"]
    assert all(v.endswith(":ro") for v in agents["volumes"])
    assert "./.demo:/app/.demo" in api["volumes"]


def test_demo_folder_is_git_ignored():
    lines = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".demo/" in lines


def _readme_section() -> str:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "\n## Running the demo\n" in readme
    section = readme.split("\n## Running the demo\n", 1)[1]
    return section.split("\n## ", 1)[0]


def test_readme_documents_the_demo_with_env_keys_and_no_values():
    section = _readme_section()
    for key in (
        "MYSQL_PASSWORD",
        "JWT_SECRET",
        "AGENT_MODE",
        "ORCHESTRATOR_MODE",
        "ORCHESTRATOR_DAILY_CAP_USD",
        "ANTHROPIC_API_KEY",
    ):
        assert f"`{key}`" in section
    for command in ("demo.ps1 up", "demo.ps1 reset", "demo.ps1 check", "demo.ps1 down"):
        assert command in section
    # Keys by name only: never KEY=value, and nothing that looks like a key.
    import re

    assert not re.search(r"\b[A-Z][A-Z0-9_]{2,}\s*=\s*\S", section)
    assert "sk-ant" not in section


def test_demo_script_calls_the_commands_in_the_api_container():
    script = (REPO_ROOT / "scripts" / "demo.ps1").read_text(encoding="utf-8")
    assert "Invoke-DockerChecked compose --profile agents up -d --build" in script
    assert "'compose', 'exec', 'api', 'python', '-m', 'app.demo', 'reset'" in script
    assert "Invoke-DockerChecked compose exec api python -m app.demo check" in script
    assert "Invoke-DockerChecked compose --profile agents down" in script
    assert ".demo/passwords.txt" in script


def test_demo_script_runs_docker_only_through_the_helper():
    script = (REPO_ROOT / "scripts" / "demo.ps1").read_text(encoding="utf-8")
    # Windows PowerShell 5.1 turns a native command's stderr into error records, so the
    # helper sets 'Continue' for the docker call and the exit code decides.
    helper = script[script.index("function Invoke-Docker {") :]
    helper = helper[: helper.index("\n}\n")]
    assert "$ErrorActionPreference = 'Continue'" in helper
    assert "& docker @args" in helper
    # No other line calls docker directly (comments and messages aside).
    code = [line.strip() for line in script.splitlines() if not line.strip().startswith("#")]
    direct = [line for line in code if line.startswith(("docker ", "& docker"))]
    assert direct == ["& docker @args"]


def test_demo_script_checks_every_docker_exit_code():
    script = (REPO_ROOT / "scripts" / "demo.ps1").read_text(encoding="utf-8")
    checked = script[script.index("function Invoke-DockerChecked {") :]
    checked = checked[: checked.index("\n}\n")]
    assert "Write-DockerFailure" in checked and "exit $code" in checked
    # Unchecked calls are only the ones whose exit code is read straight after.
    lines = script.splitlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(("#", "function ")) or "Invoke-Docker @args" in stripped:
            continue
        if "Invoke-Docker " in stripped:
            assert "$LASTEXITCODE" in "\n".join(lines[i + 1 : i + 3]), stripped


def test_demo_script_wait_treats_a_failed_docker_call_as_not_healthy_yet():
    script = (REPO_ROOT / "scripts" / "demo.ps1").read_text(encoding="utf-8")
    wait = script[script.index("function Wait-Database {") : script.index("switch ($Command)")]
    assert "$LASTEXITCODE -eq 0 -and $id" in wait
    assert "$LASTEXITCODE -eq 0 -and $health -eq 'healthy'" in wait
    assert "throw" in wait and "Invoke-DockerChecked" not in wait


def test_demo_script_stops_the_orchestrator_around_an_applied_reset_only():
    script = (REPO_ROOT / "scripts" / "demo.ps1").read_text(encoding="utf-8")
    reset = script[script.index("'reset' {") : script.index("'check' {")]
    assert "Invoke-DockerChecked compose stop orchestrator" in reset
    assert "Invoke-Docker compose start orchestrator" in reset
    # Started again in a finally block, so a failed reset doesn't leave the agents stopped.
    assert reset.index("try {") < reset.index("finally {") < reset.index("start orchestrator")
    # A failed restart is reported.
    restart = reset[reset.index("finally {") :]
    assert "Write-DockerFailure @('compose', 'start', 'orchestrator')" in restart
    # The dry run returns before the orchestrator is touched.
    dry = reset[: reset.index("stop orchestrator")]
    assert "if (-not $Apply)" in dry and dry.index("exit") < dry.index("--apply")


def test_demo_script_has_no_em_dashes_and_names_the_seeded_demo_users():
    script = (REPO_ROOT / "docs" / "demo-script.md").read_text(encoding="utf-8")
    assert "—" not in script
    users = {u["key"]: u for u in seed.demo_users()}
    for key in ("project_manager", "sponsor", "auditor", "admin"):
        assert users[key]["display_name"] in script
        assert users[key]["email"] in script
    # One Chrome profile per role, never tabs of one profile (item 11.10).
    assert "own Chrome profile" in script
