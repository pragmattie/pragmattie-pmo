"""Two admins make an agent's first switch at once (item 9.3), on real MySQL.

This runs only against the migrated MySQL database named by `TEST_MYSQL_URL` (CI runs it with
`--require-mysql`); without it, it skips. It clears the agent's switch row before and after, and
adds a switching admin with a fresh address each run. The audit rows the switch writes stay: the
audit table is append-only and never emptied here.
"""

import threading
import uuid
from collections.abc import Iterator

import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, create_engine, delete, func, make_url, select
from sqlalchemy.orm import Session

from app import agent_registry
from app.api.agents import switch_agent
from app.config import get_settings
from app.models import AgentSwitch, AuditDecision, User
from app.schemas.agent import SwitchIn

LOCAL_HOSTS = {"localhost", "127.0.0.1"}
AGENT = "risk_agent"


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


def _clear_switch(engine: Engine) -> None:
    with Session(engine) as db:
        db.execute(delete(AgentSwitch).where(AgentSwitch.name == AGENT))
        db.commit()


def _switch_rows(db: Session) -> int:
    stmt = select(func.count(AuditDecision.id)).where(
        AuditDecision.agent == agent_registry.REGISTRY_AGENT,
        AuditDecision.subject_id == AGENT,
    )
    return db.scalar(stmt)


@pytest.mark.mysql
def test_two_first_switches_at_once_get_one_200_and_one_409(mysql_engine, monkeypatch):
    _clear_switch(mysql_engine)
    with Session(mysql_engine, expire_on_commit=False) as db:
        admins = [
            User(
                email=f"admin-{uuid.uuid4().hex[:12]}@pmo.example",
                display_name=f"Admin {n}",
                password_hash="not-a-hash",
                role="admin",
            )
            for n in (1, 2)
        ]
        db.add_all(admins)
        db.commit()
        audit_before = _switch_rows(db)

    # Both look for the switch row before either inserts one, so both make a first switch.
    both_looked = threading.Barrier(2, timeout=30)
    real = agent_registry._locked

    def look_then_wait(session, name):
        found = real(session, name)
        both_looked.wait()
        return found

    monkeypatch.setattr(agent_registry, "_locked", look_then_wait)
    answers: list[int] = []
    details: list[str] = []

    def run(admin: User) -> None:
        body = SwitchIn(on=False, reason="two admins switch it off at once", expected_mode="on")
        with Session(mysql_engine) as db:
            try:
                switch_agent(AGENT, body, db.merge(admin), db)
                answers.append(200)
            except HTTPException as error:
                answers.append(error.status_code)
                details.append(error.detail)

    try:
        threads = [threading.Thread(target=run, args=(admin,)) for admin in admins]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert sorted(answers) == [200, 409], details
        assert "switched off" in details[0]
        with Session(mysql_engine) as db:
            assert _switch_rows(db) == audit_before + 1
            rows = db.scalars(select(AgentSwitch).where(AgentSwitch.name == AGENT)).all()
            assert len(rows) == 1
    finally:
        _clear_switch(mysql_engine)
