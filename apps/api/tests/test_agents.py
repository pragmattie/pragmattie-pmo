"""The agent registry and off switch (item 8.3): the switch sends an agent's steps to a person on
the next pass and only ever turns an agent off, only admin switches, each switch is audited, and
the run history is the sum of the agent's audit rows."""

import dataclasses
from datetime import timedelta
from decimal import Decimal
from types import MappingProxyType

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_intake_agent import FakeClaude
from test_intake_agent import _reply as intake_reply
from test_orchestrator import _items, _request, _user

from app import agent_registry, policy
from app.autonomy import AGENTS, PERSON_STEPS
from app.config import get_settings
from app.db import engine
from app.main import app
from app.models import AgentSwitch, AuditDecision, Base, InboxItem, User, utcnow
from app.orchestrator import run_pass

AGENTS_URL = "/api/v1/agents"
REASON = "the intake agent is drafting nonsense today"


@pytest.fixture
def db():
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as session:
            yield session
    finally:
        Base.metadata.drop_all(engine)


@pytest.fixture
def web(db) -> TestClient:
    return TestClient(app, base_url="http://localhost")


@pytest.fixture
def settings(monkeypatch):
    current = get_settings()
    monkeypatch.setattr(current, "orchestrator_mode", "enforce")
    monkeypatch.setattr(current, "agent_mode", "enforce")
    return current


def _switch(web: TestClient, name: str, on: bool, reason: str = REASON, expected: str = ""):
    """Switch `name`, saying the admin saw it in the mode a switch that way usually starts from
    (on before switching off, switched off before switching on) unless `expected` says."""
    expected = expected or ("switched_off" if on else "on")
    body = {"on": on, "reason": reason, "expected_mode": expected}
    return web.post(f"{AGENTS_URL}/{name}/switch", json=body)


def _policy_with(monkeypatch, **changes):
    rules = dataclasses.replace(policy.get_autonomy(), **changes)
    monkeypatch.setattr(policy, "get_autonomy", lambda: rules)
    return rules


# --- The switch and the orchestrator


def test_switching_off_sends_the_next_step_to_its_who_and_on_restores_it(
    db, web, sign_in, settings
):
    sign_in(web, db, "admin")
    pm = _user(db)
    _request(db, pm)
    claude = FakeClaude(intake_reply())

    response = _switch(web, "intake_agent", on=False)
    assert response.status_code == 200, response.text
    assert response.json()["agent"]["status"] == "switched_off"
    report = run_pass(db, settings, claude)
    assert [(o.step, o.outcome) for o in report.outcomes] == [("draft_value_case", "inbox")]
    [item] = _items(db)
    assert (item.status, item.who, item.handoff) == ("open", "project_manager", True)
    assert "the intake_agent is switched off" in item.reason
    assert claude.requests == []

    response = _switch(web, "intake_agent", on=True, reason="the prompt is fixed, back on")
    assert response.status_code == 200, response.text
    assert response.json()["agent"]["status"] == "on"
    report = run_pass(db, settings, claude)
    assert [(o.step, o.outcome) for o in report.outcomes] == [
        ("draft_value_case", "cancelled"),
        ("draft_value_case", "done"),
    ]
    assert len(claude.requests) == 1


def test_the_switch_reads_the_same_in_every_caller_of_the_rules(db):
    rules = policy.get_autonomy()
    pm = _user(db)
    db.add(AgentSwitch(name="risk_agent", switched_on=False, reason=REASON, changed_by=pm.id))
    db.commit()
    effective = agent_registry.effective_autonomy(db, rules)
    assert effective.enabled["risk_agent"] is False
    assert effective.enabled["intake_agent"] is True
    assert effective.digest == rules.digest
    # The policy itself is never changed.
    assert rules.enabled["risk_agent"] is True


def test_a_policy_disabled_agent_cant_be_switched_on(db, web, sign_in, monkeypatch):
    rules = policy.get_autonomy()
    _policy_with(monkeypatch, enabled=MappingProxyType({**rules.enabled, "closure_agent": False}))
    sign_in(web, db, "admin")
    response = _switch(web, "closure_agent", on=True)
    assert response.status_code == 409
    assert "policy" in response.json()["detail"]
    assert db.scalar(select(AgentSwitch)) is None
    assert db.scalar(select(AuditDecision)) is None
    # Switching it off as well is allowed, and it stays off by policy.
    response = _switch(web, "closure_agent", on=False, expected="off_by_policy")
    assert response.status_code == 200
    assert response.json()["agent"]["status"] == "off_by_policy"
    effective = agent_registry.effective_autonomy(db, policy.get_autonomy())
    assert effective.enabled["closure_agent"] is False


@pytest.mark.parametrize("role", ["sponsor", "project_manager", "auditor", "ethics_reviewer"])
def test_only_admin_switches(db, web, sign_in, role):
    sign_in(web, db, role)
    assert _switch(web, "risk_agent", on=False).status_code == 403
    assert db.scalar(select(AgentSwitch)) is None


def test_nobody_signed_in_gets_401(db, web):
    assert web.get(AGENTS_URL).status_code == 401
    assert _switch(web, "risk_agent", on=False).status_code in (401, 403)


@pytest.mark.parametrize("reason", ["", "too short", "          x", None])
def test_a_reason_of_at_least_10_characters_is_required(db, web, sign_in, reason):
    sign_in(web, db, "admin")
    response = _switch(web, "risk_agent", on=False, reason=reason)
    assert response.status_code == 422
    assert db.scalar(select(AgentSwitch)) is None


def test_an_unknown_agent_is_404(db, web, sign_in):
    sign_in(web, db, "admin")
    assert _switch(web, "ghost_agent", on=False).status_code == 404
    assert web.get(f"{AGENTS_URL}/ghost_agent").status_code == 404


def test_each_switch_is_one_audit_row_with_the_person_reason_and_before_and_after(db, web, sign_in):
    admin = sign_in(web, db, "admin")
    assert _switch(web, "risk_agent", on=False).status_code == 200
    assert _switch(web, "risk_agent", on=True, reason="back on after the review").status_code == 200
    rows = list(
        db.scalars(
            select(AuditDecision)
            .where(AuditDecision.agent == agent_registry.REGISTRY_AGENT)
            .order_by(AuditDecision.id)
        )
    )
    assert [
        (
            r.subject_type,
            r.subject_id,
            r.trigger,
            r.status,
            r.actor_user_id,
            r.attempt,
            r.action_taken,
            r.signals["mode"],
            r.output,
        )
        for r in rows
    ] == [
        (
            "agent",
            "risk_agent",
            "human",
            "ok",
            admin.id,
            1,
            {"action": "switch_off", "reason": REASON},
            "on",
            {"mode": "switched_off"},
        ),
        (
            "agent",
            "risk_agent",
            "human",
            "ok",
            admin.id,
            2,
            {"action": "switch_on", "reason": "back on after the review"},
            "switched_off",
            {"mode": "on"},
        ),
    ]
    [row] = db.scalars(select(AgentSwitch)).all()
    assert (row.name, row.switched_on, row.changed_by) == ("risk_agent", True, admin.id)


# --- Reading the registry


@pytest.mark.parametrize("role", ["auditor", "admin", "project_manager", "ethics_reviewer"])
def test_readers_see_every_agent(db, web, sign_in, role):
    sign_in(web, db, role)
    response = web.get(AGENTS_URL)
    assert response.status_code == 200, response.text
    assert [a["name"] for a in response.json()["agents"]] == list(AGENTS)


def test_a_sponsor_cant_read_the_registry(db, web, sign_in):
    sign_in(web, db, "sponsor")
    assert web.get(AGENTS_URL).status_code == 403
    assert web.get(f"{AGENTS_URL}/risk_agent").status_code == 403


def test_an_agent_shows_its_purpose_owner_model_mode_and_limits(
    db, web, sign_in, settings, monkeypatch
):
    monkeypatch.setattr(settings, "orchestrator_mode", "shadow")
    sign_in(web, db, "auditor")
    body = web.get(f"{AGENTS_URL}/risk_agent").json()
    rules = policy.get_autonomy()
    assert (body["orchestrator_mode"], body["agent_mode"]) == ("shadow", "enforce")
    assert body["person_steps"] == [s for s in rules.steps if s in PERSON_STEPS]
    agent = body["agent"]
    assert agent["purpose"] == rules.purposes.get("risk_agent")
    assert agent["owner"] == rules.owners.get("risk_agent")
    assert agent["model"] == settings.risk_agent_model
    assert (agent["status"], agent["enabled_by_policy"], agent["switch"]) == ("on", True, None)
    assert [
        (lim["step"], lim["mode"], lim["window_minutes"], lim["who"]) for lim in agent["limits"]
    ] == [
        (s, rules.steps[s].mode, rules.steps[s].window_minutes, rules.steps[s].who)
        for s in ("propose_risks", "score_risk", "open_low_risk")
    ]
    simulated = web.get(f"{AGENTS_URL}/simulated_client").json()["agent"]
    assert simulated["model"] is None


def test_a_purpose_or_owner_the_file_leaves_out_is_null(db, web, sign_in, monkeypatch):
    _policy_with(monkeypatch, purposes=MappingProxyType({}), owners=MappingProxyType({}))
    sign_in(web, db, "auditor")
    agent = web.get(f"{AGENTS_URL}/intake_agent").json()["agent"]
    assert (agent["purpose"], agent["owner"]) == (None, None)


def test_a_switched_off_agents_limits_go_to_a_person(db, web, sign_in):
    sign_in(web, db, "admin")
    agent = _switch(web, "risk_agent", on=False).json()["agent"]
    assert {lim["effective_mode"] for lim in agent["limits"]} == {"person"}
    assert agent["switch"]["on"] is False
    assert agent["switch"]["reason"] == REASON
    assert agent["switch"]["changed_by"] == "Admin"


def _row(db, agent, *, days_ago, status="ok", tokens=(0, 0), cost=None, **fields):
    """An audit row made `days_ago` days ago (added directly: `record_decision` sets the time)."""
    row = AuditDecision(
        agent=agent,
        trigger=fields.pop("trigger", "orchestrator"),
        subject_type=fields.pop("subject_type", "project"),
        subject_id=fields.pop("subject_id", "1"),
        status=status,
        input_tokens=tokens[0],
        output_tokens=tokens[1],
        cost_usd=cost,
        created_at=utcnow() - timedelta(days=days_ago),
        **fields,
    )
    db.add(row)
    db.flush()
    return row


def test_run_counts_and_cost_equal_the_sum_of_the_agents_audit_rows(db, web, sign_in):
    sign_in(web, db, "auditor")
    attempt = iter(range(1, 100))
    suggest = {"action": "suggest"}
    _row(
        db,
        "risk_agent",
        days_ago=1,
        tokens=(100, 20),
        cost=Decimal("0.012345"),
        action_taken=suggest,
        attempt=next(attempt),
    )
    _row(
        db,
        "risk_agent",
        days_ago=3,
        status="error",
        tokens=(50, 0),
        cost=Decimal("0.004"),
        action_taken=suggest,
        attempt=next(attempt),
    )
    _row(
        db,
        "risk_agent",
        days_ago=10,
        tokens=(1000, 300),
        cost=Decimal("0.5"),
        action_taken=suggest,
        attempt=next(attempt),
    )
    _row(
        db,
        "risk_agent",
        days_ago=40,
        tokens=(9999, 9999),
        cost=Decimal("9"),
        action_taken=suggest,
        attempt=next(attempt),
    )
    # Another agent's run and a hold on another agent's step don't count.
    _row(db, "intake_agent", days_ago=1, tokens=(7, 7), cost=Decimal("1"), attempt=1)
    hold = {"action": "hold"}
    for days, step in ((2, "score_risk"), (20, "open_low_risk"), (2, "draft_value_case")):
        _row(
            db,
            "orchestrator",
            days_ago=days,
            trigger="human",
            action_taken=hold,
            signals={"step": step},
            attempt=next(attempt),
        )
    db.commit()

    agent = web.get(f"{AGENTS_URL}/risk_agent").json()["agent"]
    week, month = agent["history"]
    assert week == {
        "days": 7,
        "runs": 2,
        "failures": 1,
        "holds": 1,
        "input_tokens": 150,
        "output_tokens": 20,
        "cost_usd": "0.02",
    }
    assert month == {
        "days": 30,
        "runs": 3,
        "failures": 1,
        "holds": 2,
        "input_tokens": 1150,
        "output_tokens": 320,
        "cost_usd": "0.52",
    }
    # The same sums, read straight from the audit table.
    since = utcnow() - timedelta(days=30)
    mine = list(
        db.scalars(
            select(AuditDecision).where(
                AuditDecision.agent == "risk_agent", AuditDecision.created_at >= since
            )
        )
    )
    assert month["runs"] == len(mine)
    assert Decimal(month["cost_usd"]) == sum(r.cost_usd for r in mine).quantize(Decimal("0.01"))
    # Every run is listed, newest first; a run that is a decision links to its log entry.
    runs = agent["recent_runs"]
    assert len(runs) == 4
    assert [r["status"] for r in runs] == ["ok", "error", "ok", "ok"]
    assert runs[0]["decision_ref"] == f"audit:{runs[0]['id']}"
    assert runs[0]["project_id"] == 1
    assert runs[1]["decision_ref"] is None  # a failed run decided nothing


def test_the_last_20_runs_are_listed(db, web, sign_in):
    sign_in(web, db, "auditor")
    for attempt in range(1, 26):
        _row(db, "intake_agent", days_ago=0, attempt=attempt)
    db.commit()
    runs = web.get(f"{AGENTS_URL}/intake_agent").json()["agent"]["recent_runs"]
    assert len(runs) == 20
    assert runs == sorted(runs, key=lambda r: (r["when"], r["id"]), reverse=True)
    assert db.scalar(select(InboxItem)) is None


# --- Holds, counted in SQL


def _holds_in_python(db: Session, name: str, since) -> int:
    """How `holds` counted before it filtered in SQL: every orchestrator row, filtered here."""
    steps = set(agent_registry.agent_steps(name))
    stmt = select(AuditDecision.signals, AuditDecision.action_taken).where(
        AuditDecision.agent == "orchestrator",
        AuditDecision.status == "ok",
        AuditDecision.created_at >= since,
        agent_registry.current_history(db),
    )
    return sum(
        1
        for signals, action in db.execute(stmt)
        if isinstance(action, dict)
        and action.get("action") == "hold"
        and isinstance(signals, dict)
        and signals.get("step") in steps
    )


def test_holds_count_only_the_agents_own_hold_rows_since_the_window(db):
    risk_steps = agent_registry.agent_steps("risk_agent")
    other = next(step for step in agent_registry.agent_steps("intake_agent"))
    assert other not in risk_steps
    attempt = iter(range(1, 100))
    hold = {"action": "hold"}

    def orchestrator(days_ago, step, action=hold, status="ok"):
        _row(
            db,
            "orchestrator",
            days_ago=days_ago,
            status=status,
            trigger="human",
            action_taken=action,
            signals={"step": step} if step else {},
            attempt=next(attempt),
        )

    for step in risk_steps:
        orchestrator(1, step)  # counts
    orchestrator(2, risk_steps[0])  # counts
    orchestrator(1, other)  # another agent's step
    orchestrator(1, risk_steps[0], action={"action": "release"})  # not a hold
    orchestrator(1, risk_steps[0], status="error")  # a failed row
    orchestrator(1, None)  # a hold with no step
    orchestrator(40, risk_steps[0])  # too old
    _row(  # a hold on the risk agent's step, but by another agent
        db,
        "risk_agent",
        days_ago=1,
        action_taken=hold,
        signals={"step": risk_steps[0]},
        attempt=1,
    )
    db.commit()

    since = utcnow() - timedelta(days=30)
    assert agent_registry.holds(db, "risk_agent", since) == len(risk_steps) + 1
    assert agent_registry.holds(db, "intake_agent", since) == 1
    for name in AGENTS:
        assert agent_registry.holds(db, name, since) == _holds_in_python(db, name, since)


def test_holds_on_the_seeded_history_are_unchanged(db):
    from app.seed import seed

    seed(db)
    db.commit()
    now = utcnow()
    counted = 0
    for name in AGENTS:
        for days in agent_registry.WINDOWS:
            since = now - timedelta(days=days)
            expected = _holds_in_python(db, name, since)
            assert agent_registry.holds(db, name, since) == expected, (name, days)
            counted += expected
    assert counted > 0  # the seeded history holds some steps


# --- Two admins at once


def _registry_rows(db: Session) -> int:
    db.expire_all()
    return db.scalar(
        select(func.count(AuditDecision.id)).where(
            AuditDecision.agent == agent_registry.REGISTRY_AGENT
        )
    )


def test_a_stale_expected_mode_gets_409_and_records_nothing(db, web, sign_in):
    sign_in(web, db, "admin")
    other = _user(db)
    db.add(AgentSwitch(name="risk_agent", switched_on=False, reason=REASON, changed_by=other.id))
    db.commit()

    # The admin saw it on; someone has switched it off since.
    response = _switch(web, "risk_agent", on=False, expected="on")
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "switched off" in detail
    assert other.display_name in detail
    assert _registry_rows(db) == 0
    row = db.scalar(select(AgentSwitch))
    assert (row.reason, row.changed_by) == (REASON, other.id)


def test_a_stale_first_switch_gets_409(db, web, sign_in):
    sign_in(web, db, "admin")
    # The admin saw it switched off, but it has no switch row: it is on.
    response = _switch(web, "intake_agent", on=False, expected="switched_off")
    assert response.status_code == 409
    assert "now on" in response.json()["detail"]
    assert _registry_rows(db) == 0
    assert db.scalar(select(AgentSwitch).where(AgentSwitch.name == "intake_agent")) is None


def test_a_clash_on_the_first_insert_is_a_409_not_a_500(db, web, sign_in, monkeypatch):
    sign_in(web, db, "admin")
    other = _user(db)
    db.commit()
    real = agent_registry._locked

    def first_look_misses(session, name):
        # The other admin's first switch lands between this one's look and its insert.
        if not session.info.get("raced"):
            session.info["raced"] = True
            with Session(engine) as theirs:
                theirs.add(
                    AgentSwitch(name=name, switched_on=False, reason=REASON, changed_by=other.id)
                )
                theirs.commit()
            return None
        return real(session, name)

    monkeypatch.setattr(agent_registry, "_locked", first_look_misses)
    response = _switch(web, "risk_agent", on=False, expected="on")
    assert response.status_code == 409
    assert "switched off" in response.json()["detail"]
    assert other.display_name in response.json()["detail"]
    assert _registry_rows(db) == 0
    assert db.scalar(select(func.count(AgentSwitch.id))) == 1


def test_the_insert_clash_raises_a_conflict_not_an_integrity_error(db, monkeypatch):
    rules = policy.get_autonomy()
    admin, other = _user(db, "admin", "boss"), _user(db, name="other")
    db.add(AgentSwitch(name="risk_agent", switched_on=False, reason=REASON, changed_by=other.id))
    db.commit()
    monkeypatch.setattr(agent_registry, "_locked", lambda session, name: None)
    with pytest.raises(agent_registry.SwitchConflict) as raised:
        agent_registry.switch(
            db, rules, "risk_agent", on=False, reason=REASON, user=admin, expected_mode="on"
        )
    assert not isinstance(raised.value, IntegrityError)
    assert raised.value.current_mode == "switched_off"
    assert raised.value.changed_by == db.get(User, other.id).display_name
