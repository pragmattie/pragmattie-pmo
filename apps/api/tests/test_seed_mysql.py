"""Seed and reset (item 6.9) on real MySQL.

These run only against the migrated MySQL database named by `TEST_MYSQL_URL` (CI runs them with
`--require-mysql`); without it they skip. They touch only the demo portfolio: the reset clears
the seeded rows and the orchestrator's work, and the test clears the seeded rows again at the
end, so the next MySQL test starts from what it expects. The audit table is never emptied here.
"""

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, func, make_url, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuditDecision, ChangeRequest, Client, Project, ProjectRequest, Risk
from app.seed import CLIENTS, PROJECTS, REQUESTS, RISKS, clear_seeded, seed

LOCAL_HOSTS = {"localhost", "127.0.0.1"}


@pytest.fixture(scope="module")
def mysql_engine() -> Iterator[Engine]:
    url = get_settings().test_mysql_url
    if not url:
        pytest.skip("TEST_MYSQL_URL is not set; these tests need a real, migrated MySQL database")
    host = make_url(url).host
    assert host in LOCAL_HOSTS, f"TEST_MYSQL_URL must point at localhost or 127.0.0.1, not {host!r}"
    engine = create_engine(url, pool_pre_ping=True)
    assert engine.dialect.name == "mysql", "TEST_MYSQL_URL must be a MySQL database"
    yield engine
    engine.dispose()


def _count(db: Session, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where))


def _seeded(db: Session) -> tuple[int, int, int, int]:
    return (
        _count(db, Client, Client.seed_key.is_not(None)),
        _count(db, Project, Project.seed_key.is_not(None)),
        _count(db, ProjectRequest, ProjectRequest.seed_key.is_not(None)),
        _count(db, Risk, Risk.seed_key.is_not(None)),
    )


@pytest.mark.mysql
def test_seed_and_reset_on_mysql(mysql_engine):
    expected = (len(CLIENTS), len(PROJECTS), len(REQUESTS), len(RISKS))
    with Session(mysql_engine, expire_on_commit=False) as db:
        try:
            audit_before = _count(db, AuditDecision)
            seed(db)
            db.commit()
            seed(db)  # seeding again adds nothing
            db.commit()
            assert _seeded(db) == expected
            ids = select(AuditDecision.id).order_by(AuditDecision.id)
            seeded_ids = list(db.scalars(ids))
            for _ in range(2):  # a reset can be repeated
                seed(db, reset=True)
                db.commit()
                assert _seeded(db) == expected
            assert _count(db, ChangeRequest, ChangeRequest.status == "submitted") >= 1
            # Append-only: each run adds rows and none is deleted, the seeded history included.
            assert _count(db, AuditDecision) > audit_before + 4
            assert list(db.scalars(ids))[: len(seeded_ids)] == seeded_ids
        finally:
            db.rollback()
            clear_seeded(db)
            db.commit()


@pytest.mark.mysql
def test_seeded_history_ids_and_the_seed_run_table_on_mysql(mysql_engine, monkeypatch, tmp_path):
    """A reset's history names real ids and records its run; taking 0036 down and up again on
    MySQL keeps that run current, found once from the audit trail.

    This checks 0036's backfill, not the PragMattie Sync import, so it seeds with an empty import
    folder: with no answers from v1's record, the downgrade through 0037 has nothing to refuse."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    from app.audit import SEED_RUN, current_seed_run
    from app.seed import HISTORY_LABEL

    with Session(mysql_engine, expire_on_commit=False) as db:
        try:
            no_import = tmp_path / "no-import"
            no_import.mkdir()
            seed(db, reset=True, import_folder=no_import)
            db.commit()
            run = current_seed_run(db)
            assert run is not None
            stmt = select(AuditDecision).where(
                AuditDecision.action_taken[SEED_RUN].as_string() == run
            )
            rows = list(db.scalars(stmt))
            assert rows and all(r.action_taken["label"] == HISTORY_LABEL for r in rows)
            assert all(r.subject_id.isdigit() for r in rows)
            db.commit()  # end the read transaction before the migration takes its locks

            monkeypatch.setenv("DATABASE_URL", get_settings().test_mysql_url)
            get_settings.cache_clear()
            config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
            try:
                command.downgrade(config, "0035")
            finally:
                command.upgrade(config, "head")
                get_settings.cache_clear()
            assert current_seed_run(db) == run
        finally:
            db.rollback()
            clear_seeded(db)
            db.commit()
