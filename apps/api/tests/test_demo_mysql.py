"""The pre-demo check (item 10.1) on real MySQL.

Runs only against the MySQL database named by `TEST_MYSQL_URL` (CI runs it with
`--require-mysql`); without it, it skips. It migrates that database to head (a no-op when CI has
already), resets the seeded portfolio with the PragMattie Sync import, and runs every check with
the HTTP calls stubbed: none may fail. Like the seed's MySQL test, it clears the seeded rows at the
end and never empties the audit table.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, make_url
from sqlalchemy.orm import Session

from app import demo
from app.config import Settings, get_settings
from app.seed import clear_seeded, seed

API_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def mysql_url() -> str:
    url = get_settings().test_mysql_url
    if not url:
        pytest.skip("TEST_MYSQL_URL is not set; this test needs a real MySQL database")
    host = make_url(url).host
    assert host in {"localhost", "127.0.0.1"}, "TEST_MYSQL_URL must point at a local database"
    return url


@pytest.fixture
def mysql_engine(mysql_url, monkeypatch) -> Iterator[Engine]:
    from alembic import command
    from alembic.config import Config

    monkeypatch.setenv("DATABASE_URL", mysql_url)
    get_settings.cache_clear()
    try:
        command.upgrade(Config(str(API_DIR / "alembic.ini")), "head")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    engine = create_engine(mysql_url, pool_pre_ping=True)
    assert engine.dialect.name == "mysql", "TEST_MYSQL_URL must be a MySQL database"
    yield engine
    engine.dispose()


@pytest.mark.mysql
def test_check_passes_on_mysql_after_upgrade_and_a_seed(mysql_engine, mysql_url):
    settings = Settings(
        _env_file=None,
        app_env="dev",
        database_url=mysql_url,
        database_ca_cert=None,
        jwt_secret="j" * 40,
        anthropic_api_key=None,
        agent_mode="off",
        orchestrator_mode="off",
    )
    with Session(mysql_engine, expire_on_commit=False) as db:
        try:
            seed(db, reset=True)
            db.commit()
            ctx = demo.Context(settings, db, fetch=lambda url: 200)
            lines = demo.run_checks(ctx)
            failed = [str(line) for line in lines if line.status == demo.FAIL]
            assert failed == []
            by_name = {line.name: line for line in lines}
            assert by_name["database"].status == demo.PASS
            assert by_name["migrations"].status == demo.PASS
            assert by_name["PragMattie Sync"].status == demo.PASS
            assert mysql_url not in "\n".join(str(line) for line in lines)
        finally:
            db.rollback()
            clear_seeded(db)
            db.commit()
