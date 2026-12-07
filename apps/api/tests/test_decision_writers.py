"""The decision log (items 8.2 and 9.2) read through the code that really writes decisions: one
decision of each kind in `KINDS` made through the route or step that makes it in the product, then
found in the log. A kind with no writer here fails the test. Each decision recorded both in the
audit and in its own table is shown once, in the page and the CSV. No test calls a model: the
risk agent answers through a fake."""

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pytest
import test_acceptance as acceptance_tests
import test_changes as change_tests
import test_closure as closure_tests
import test_gates as gate_tests
import test_proposals as proposal_tests
import test_risk_agent as risk_agent_tests
import test_risks as risk_tests
import test_status_reports as report_tests
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

import app.api.risks as risks_api
from app import decisions, delivery
from app.config import get_settings
from app.db import engine
from app.imports.pragmattie_sync import importer
from app.main import app
from app.models import (
    AuditDecision,
    Base,
    OrchestratorAction,
    Project,
    Risk,
    User,
    ValueCaseBenefit,
)
from app.seed import demo_people

URL = "/api/v1/decisions"
CSV_URL = "/api/v1/decisions.csv"
# The tables a decision is also recorded in; their rows are read only when the audit has none.
TABLE_REFS = (
    "gate_decisions:",
    "change_requests:",
    "proposal_events:",
    "deliverable_acceptances:",
    "status_reports:",
)


@pytest.fixture
def db():
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as session:
            yield session
    finally:
        Base.metadata.drop_all(engine)


def _client(db: Session, sign_in, role: str, email: str | None = None):
    web = TestClient(app, base_url="http://localhost")
    return web, sign_in(web, db, role, email)


@dataclass
class World:
    """The people who decide, each with a signed-in client, and the fakes the steps need."""

    db: Session
    monkeypatch: pytest.MonkeyPatch
    people: dict[str, tuple[TestClient, User]]
    fake: risk_agent_tests.FakeClaude
    made: dict[str, int] = field(default_factory=dict)

    def web(self, who: str) -> TestClient:
        return self.people[who][0]

    def user(self, who: str) -> User:
        return self.people[who][1]

    def today(self, day: date) -> None:
        self.monkeypatch.setattr(delivery, "today", lambda: day)


@pytest.fixture
def world(db, sign_in, gates_policy, monkeypatch):
    fake = risk_agent_tests.FakeClaude()
    app.dependency_overrides[risks_api.get_claude_client] = lambda: fake
    monkeypatch.setattr(get_settings(), "agent_mode", "enforce")
    people = {
        "pm": _client(db, sign_in, "project_manager"),
        "raiser": _client(db, sign_in, "project_manager", "raiser@pmo.example"),
        "sponsor": _client(db, sign_in, "sponsor"),
        "ethics": _client(db, sign_in, "ethics_reviewer"),
        "auditor": _client(db, sign_in, "auditor"),
    }
    try:
        yield World(db, monkeypatch, people, fake)
    finally:
        app.dependency_overrides.pop(risks_api.get_claude_client, None)


def ok(response, code: int = 200) -> dict:
    assert response.status_code == code, response.text
    return response.json()


# --- One writer for each kind: the route or step that makes that decision in the product


def request_decision(w: World) -> None:
    """The sponsor approves a submitted request at the approval gate."""
    rid = gate_tests._submitted(w.web("pm"), w.user("pm"))
    ok(gate_tests._decide(w.web("sponsor"), rid, project_manager_id=w.user("pm").id))


def gate_decision(w: World) -> None:
    """The sponsor passes a planned project at the go-ahead gate."""
    w.made["delivery"] = change_tests._in_delivery(w.db, w.people)


def change_decision(w: World) -> None:
    """Another project manager raises a change; the project's manager rejects it."""
    pid = w.made.get("delivery") or change_tests._in_delivery(w.db, w.people)
    change = change_tests._submitted(w.web("raiser"), pid, change_tests._line("50.00"))
    ok(change_tests._decide(w.web("pm"), pid, change, "reject"))


def _proposal_project(w: World) -> Project:
    """A client project whose proposal the project manager has submitted."""
    if "proposal" not in w.made:
        project = proposal_tests._project(w.db)
        proposal_tests._create(w.web("pm"), project)
        ok(proposal_tests._post(w.web("pm"), project, "/submit"))
        w.made["proposal"] = project.id
    return w.db.get(Project, w.made["proposal"])


def proposal_approval(w: World) -> None:
    """The sponsor approves the submitted proposal."""
    project = _proposal_project(w)
    ok(proposal_tests._post(w.web("sponsor"), project, "/approve", reason=proposal_tests.REASON))
    w.made["approved"] = project.id


def proposal_sending(w: World) -> None:
    """A project manager records the approved proposal as sent."""
    if "approved" not in w.made:
        proposal_approval(w)
    project = _proposal_project(w)
    today = date.today().isoformat()
    body = {"sent_to": "Dana, Northwind buyer", "sent_on": today, "means": "Email"}
    ok(proposal_tests._post(w.web("raiser"), project, "/sent", **body))
    w.made["sent"] = project.id


def client_answer(w: World) -> None:
    """A project manager records the client's answer to the sent proposal."""
    if "sent" not in w.made:
        proposal_sending(w)
    project = _proposal_project(w)
    today = date.today().isoformat()
    body = {"answer": "accepted", "answered_on": today, "note": "Signed"}
    ok(proposal_tests._post(w.web("raiser"), project, "/answer", **body))


def _risk_project(w: World) -> int:
    if "risks" not in w.made:
        w.made["risks"] = risk_tests._project(w.db).id
    return w.made["risks"]


def risk_acceptance(w: World) -> None:
    """The project manager accepts a Low risk."""
    pid = _risk_project(w)
    risk = ok(risk_tests._create(w.web("pm"), pid, **risk_tests.LOW), 201)
    ok(risk_tests._accept(w.web("pm"), pid, risk))


def risk_rejection(w: World) -> None:
    """The project manager rejects a risk proposed from the library."""
    pid = _risk_project(w)
    risk = risk_tests._proposed(w.web("pm"), pid)
    url = risk_tests._url(pid, risk["id"]) + "/reject"
    ok(w.web("pm").post(url, json={"version": risk["version"], "reason": "Duplicate"}))


def risk_scoring(w: World) -> None:
    """The project manager changes a risk's impact."""
    pid = _risk_project(w)
    risk = ok(risk_tests._create(w.web("pm"), pid, **risk_tests.LOW), 201)
    url = risk_tests._url(pid, risk["id"])
    ok(w.web("pm").patch(url, json={"version": risk["version"], "impact": 4}))


def risk_escalation(w: World) -> None:
    """A High risk is escalated as it is created."""
    ok(risk_tests._create(w.web("pm"), _risk_project(w)), 201)


def agent_draft(w: World) -> None:
    """The risk agent suggests risks for the project (a fake model answers)."""
    pid = _risk_project(w)
    w.fake.reply = risk_agent_tests._reply(risk_agent_tests._item())
    ok(w.web("pm").post(f"/api/v1/projects/{pid}/risks/suggest"))


def agent_draft_review(w: World) -> None:
    """The project manager opens a risk the agent suggested."""
    pid = _risk_project(w)
    w.fake.reply = risk_agent_tests._reply(risk_agent_tests._item(title="Press story"))
    ok(w.web("pm").post(f"/api/v1/projects/{pid}/risks/suggest"))
    w.db.expire_all()
    risk = w.db.scalars(
        select(Risk).where(Risk.project_id == pid, Risk.title == "Press story")
    ).one()
    url = risk_tests._url(pid, risk.id) + "/open"
    ok(w.web("pm").post(url, json={"version": risk.version}))


def report_publishing(w: World) -> None:
    """The project manager publishes a status report."""
    w.today(report_tests.TODAY)
    pid = report_tests._project(w.db, w.user("pm"))["pid"]
    report = ok(report_tests._create(w.web("pm"), pid), 201)
    ok(report_tests._act(w.web("pm"), pid, report["id"], "publish", report["version"]))


def deliverable_acceptance(w: World) -> None:
    """The project manager records the client's acceptance of a deliverable."""
    w.today(acceptance_tests.TODAY)
    pid, did = acceptance_tests.make_project(w.db, w.user("pm"))
    ok(acceptance_tests.offer(w.web("pm"), pid, did), 201)
    ok(acceptance_tests.answer(w.web("pm"), pid, did), 201)


def close_out_tick(w: World) -> None:
    """The project manager records a benefit's measure at close-out."""
    w.today(closure_tests.TODAY)
    pid = closure_tests.closing_project(w.db, w.user("pm"))
    benefit = w.db.scalar(select(ValueCaseBenefit.id).order_by(ValueCaseBenefit.id.desc()))
    url = closure_tests.REPORT.format(pid=pid) + f"/benefits/{benefit}"
    body = {"version": 0, "value_now": "three days", "value_now_on": "2027-05-30"}
    ok(w.web("pm").put(url, json=body))


def agent_hold(w: World) -> None:
    """The project manager holds the orchestrator's pending step on a proposed risk."""
    pid = _risk_project(w)
    risk = risk_tests._proposed(w.web("pm"), pid)
    action = OrchestratorAction(
        step="score_risk",
        subject_type="risk",
        subject_id=str(risk["id"]),
        mode="window",
        agent="risk_agent",
        who="project_manager",
        reason="the risk is proposed and not scored",
        status="pending",
        due_at=datetime(2030, 1, 1),
        policy_digest="test",
        open_key=f"score_risk:risk:{risk['id']}",
    )
    w.db.add(action)
    w.db.commit()
    url = f"/api/v1/orchestrator/actions/{action.id}/hold"
    ok(w.web("pm").post(url, json={"reason": "I will score this risk myself"}))


def _ethics_request(w: World) -> int:
    """A request that uses AI, so its approval gate has an ethics review seat."""
    if "ethics" not in w.made:
        w.made["ethics"] = gate_tests._submitted(w.web("pm"), w.user("pm"), uses_ai=True)
    return w.made["ethics"]


OBJECTION = {"point": "People scored by the model are not told", "change": "Tell them and why"}


def ethics_review(w: World) -> None:
    """The ethics reviewer reviews the request and objects."""
    rid = _ethics_request(w)
    body = {"outcome": "objections", "objections": [OBJECTION]}
    ok(w.web("ethics").post(f"{gate_tests.URL}/{rid}/ethics-review", json=body))
    w.made["objected"] = rid


def ethics_objection(w: World) -> None:
    """The project manager answers the ethics reviewer's objection."""
    if "objected" not in w.made:
        ethics_review(w)
    rid = w.made["objected"]
    body = {"answer": "changed", "text": "A notice now goes to everyone scored"}
    url = f"{gate_tests.URL}/{rid}/ethics-review/objections/o1/answer"
    ok(w.web("pm").post(url, json=body))


def high_impact_flag(w: World) -> None:
    """The project manager who raised a request flags it high-impact while its gate is open."""
    rid = gate_tests._submitted(w.web("pm"), w.user("pm"), uses_ai=True)
    ok(w.web("pm").put(f"{gate_tests.URL}/{rid}/high-impact", json={"high_impact": True}))


def v1_decision(w: World) -> None:
    """The PragMattie Sync import brings v1's decisions (it needs the demo people)."""
    demo_people(w.db)
    w.db.commit()
    importer.run(w.db, folder=Path(__file__).parent / "fixtures" / "pragmattie_sync")
    w.db.commit()


WRITERS: dict[str, Callable[[World], None]] = {
    "request_decision": request_decision,
    "gate_decision": gate_decision,
    "change_decision": change_decision,
    "proposal_approval": proposal_approval,
    "proposal_sending": proposal_sending,
    "client_answer": client_answer,
    "risk_acceptance": risk_acceptance,
    "risk_rejection": risk_rejection,
    "risk_scoring": risk_scoring,
    "risk_escalation": risk_escalation,
    "report_publishing": report_publishing,
    "deliverable_acceptance": deliverable_acceptance,
    "close_out_tick": close_out_tick,
    "agent_draft": agent_draft,
    "agent_draft_review": agent_draft_review,
    "agent_hold": agent_hold,
    "ethics_review": ethics_review,
    "ethics_objection": ethics_objection,
    "high_impact_flag": high_impact_flag,
    "v1_decision": v1_decision,
}


def test_every_kind_has_a_real_writer():
    """A new kind of decision fails here until the test makes one through its writer."""
    assert set(WRITERS) == set(decisions.KINDS), "add a writer for each kind to WRITERS"


def _kind(web: TestClient, kind: str) -> list[dict]:
    return ok(web.get(URL, params={"kind": kind, "limit": 100}))["items"]


def _recorded_in_audit(db: Session) -> set[str]:
    """The table rows (as their `source_ref`) that an ok audit row also records, read from the
    audit rows the writers in this test made."""
    found: set[str] = set()
    for row in db.scalars(select(AuditDecision).where(AuditDecision.status == "ok")):
        action = row.action_taken if isinstance(row.action_taken, dict) else {}
        output = row.output if isinstance(row.output, dict) else {}
        name = action.get("action")
        if row.agent == "gate" and action.get("decision_id") is not None:
            found.add(f"gate_decisions:{action['decision_id']}")
        elif row.agent == "change" and name in ("change_approved", "change_rejected"):
            found.add(f"change_requests:{row.subject_id}")
        elif row.agent == "proposal" and action.get("event_id") is not None:
            found.add(f"proposal_events:{action['event_id']}")
        elif name in ("deliverable_accepted", "deliverable_not_accepted"):
            acceptance = output.get("acceptance") or {}
            if acceptance.get("id") is not None:
                found.add(f"deliverable_acceptances:{acceptance['id']}")
        elif row.agent == "status_report" and name == "published":
            found.add(f"status_reports:{row.subject_id}")
    return found


def test_each_kind_made_by_its_writer_is_in_the_log_once(world):
    auditor = world.web("auditor")
    for kind, write in WRITERS.items():
        before = {d["source_ref"] for d in _kind(auditor, kind)}
        write(world)
        world.db.expire_all()
        new = [d for d in _kind(auditor, kind) if d["source_ref"] not in before]
        assert new, f"{kind}: its writer made no decision the log shows"
        assert all(d["kind"] == kind for d in new)

    page = ok(auditor.get(URL, params={"limit": 100}))
    found = page["items"]
    assert page["total"] == len(found)
    assert {d["kind"] for d in found} == set(decisions.KINDS)
    refs = [d["source_ref"] for d in found]
    assert len(refs) == len(set(refs))
    # A decision recorded both in the audit and in its own table is shown once: from the audit,
    # never again from its table. Table rows with no audit row (the go-ahead gates the borrowed
    # setup helpers insert directly, and the gates imported from v1) are rightly read from the
    # table, so the check is on the rows the audit records, not on every table row.
    recorded = _recorded_in_audit(world.db)
    for table in TABLE_REFS:
        assert any(ref.startswith(table) for ref in recorded), f"no {table} row in the audit"
    from_tables = {ref for ref in refs if ref.startswith(TABLE_REFS)}
    assert from_tables & recorded == set()

    response = auditor.get(CSV_URL)
    assert response.status_code == 200, response.text
    _, *lines = list(csv.reader(io.StringIO(response.text)))
    assert [line[-1] for line in lines] == refs
