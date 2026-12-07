"""The 0038 round trip (item 9.6) on real MySQL.

This runs only with `TEST_MYSQL_URL` (CI runs it with `--require-mysql`); without it, it skips.
It works on a database of its own, created from `TEST_MYSQL_URL`, migrated and dropped at the
end, so the other MySQL tests' rows can't reach it.
"""

from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, make_url, text

from app.config import get_settings

LOCAL_HOSTS = {"localhost", "127.0.0.1"}
SPONSOR_FK = "fk_project_requests_sponsor_user"


@pytest.fixture
def mysql_engine() -> Iterator[Engine]:
    url = get_settings().test_mysql_url
    if not url:
        pytest.skip("TEST_MYSQL_URL is not set; this test needs a real MySQL server")
    host = make_url(url).host
    assert host in LOCAL_HOSTS, f"TEST_MYSQL_URL must point at localhost or 127.0.0.1, not {host!r}"
    engine = create_engine(url, pool_pre_ping=True)
    assert engine.dialect.name == "mysql", "TEST_MYSQL_URL must be a MySQL database"
    yield engine
    engine.dispose()


def _request_columns(engine: Engine) -> tuple[set[str], set[str]]:
    inspector = inspect(engine)
    columns = {c["name"] for c in inspector.get_columns("project_requests")}
    fks = {fk["name"] for fk in inspector.get_foreign_keys("project_requests")}
    return columns, fks


@pytest.mark.mysql
def test_0038_round_trip_on_mysql(mysql_engine, monkeypatch):
    """Up to 0037, a request; 0038 gives it no sponsor and lets one be named; down to 0037 drops
    the foreign key and then the column, keeping the request; and up again."""
    name = f"pmo_sponsor_{uuid4().hex[:12]}"
    url = make_url(get_settings().test_mysql_url).set(database=name)
    with mysql_engine.connect() as conn:
        conn.execute(text(f"CREATE DATABASE `{name}`"))
    engine = create_engine(url, pool_pre_ping=True)
    try:
        monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
        get_settings.cache_clear()
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        command.upgrade(config, "0037")
        with engine.begin() as conn:
            for uid, role in ((1, "project_manager"), (2, "sponsor")):
                conn.execute(
                    text(
                        "INSERT INTO users (id, email, display_name, password_hash, role, "
                        "is_active, failed_logins, created_at) VALUES (:id, :email, 'U', 'x', "
                        ":role, 1, 0, '2026-12-01')"
                    ),
                    {"id": uid, "email": f"u{uid}@pmo.example", "role": role},
                )
            conn.execute(
                text(
                    "INSERT INTO project_requests (id, title, asked_for, problem, outcome, "
                    "uses_ai, high_impact, requested_by, status, version, created_at, "
                    "updated_at) VALUES (1, 'T', 'A', 'P', 'O', 0, 0, 1, 'draft', 1, "
                    "'2026-12-01', '2026-12-01')"
                )
            )

        command.upgrade(config, "0038")
        columns, fks = _request_columns(engine)
        assert "sponsor_user_id" in columns and SPONSOR_FK in fks
        with engine.begin() as conn:
            assert conn.execute(text("SELECT sponsor_user_id FROM project_requests")).all() == [
                (None,)
            ]
            conn.execute(text("UPDATE project_requests SET sponsor_user_id = 2"))

        command.downgrade(config, "0037")
        columns, fks = _request_columns(engine)
        assert "sponsor_user_id" not in columns and SPONSOR_FK not in fks
        with engine.connect() as conn:
            assert conn.execute(text("SELECT id FROM project_requests")).all() == [(1,)]

        command.upgrade(config, "head")
        columns, fks = _request_columns(engine)
        assert "sponsor_user_id" in columns and SPONSOR_FK in fks
    finally:
        engine.dispose()
        get_settings.cache_clear()
        with mysql_engine.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))
