"""The decision log (item 8.2): one project taken through each kind of decision, read back once
each in time order with the right actor; who may read it; the drift check that fails for an audit
agent or table the log doesn't map; and the CSV export matching the page. No test calls a model."""

import ast
import csv
import importlib
import io
import types
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

import app as app_package
from app import closure, decisions, proposals, reports, risks, simulated_client
from app.agents import planner_agent, risk_agent
from app.api import changes, delivery, gates, projects
from app.db import engine
from app.main import app
from app.models import (
    AuditDecision,
    Base,
    ChangeRequest,
    DeliverableAcceptance,
    GateDecision,
    Project,
    ProposalEvent,
    StatusReport,
    User,
)
from app.orchestrator import ORCHESTRATOR

URL = "/api/v1/decisions"
CSV_URL = "/api/v1/decisions.csv"
T0 = datetime(2027, 1, 4, 9, 0)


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


def _user(db: Session, role: str, name: str) -> User:
    user = User(
        email=f"{name.lower().replace(' ', '.')}@pmo.example",
        display_name=name,
        password_hash="not-a-real-hash",
        role=role,
    )
    db.add(user)
    db.commit()
    return user


def _project(db: Session, name: str, sponsor: User | None = None, pm: User | None = None):
    project = Project(
        name=name,
        stage="delivery",
        sponsor=sponsor.display_name if sponsor else "Someone",
        pm=pm.display_name if pm else "Someone",
        status="on_track",
        sponsor_user_id=sponsor.id if sponsor else None,
        pm_user_id=pm.id if pm else None,
    )
    db.add(project)
    db.commit()
    return project


class Rows:
    """Audit rows one minute apart, so their order is their time order."""

    def __init__(self, db: Session):
        self.db = db
        self.minute = 0

    def add(
        self,
        agent: str,
        subject_type: str,
        subject_id: object,
        action: str,
        *,
        actor: User | None = None,
        status: str = "ok",
        trigger: str = "human",
        **fields,
    ) -> AuditDecision:
        self.minute += 1
        row = AuditDecision(
            agent=agent,
            trigger=trigger,
            subject_type=subject_type,
            subject_id=str(subject_id),
            version=1,
            attempt=self.minute,
            status=status,
            actor_user_id=actor.id if actor else None,
            created_at=T0 + timedelta(minutes=self.minute),
            action_taken={"action": action, **fields.pop("action_taken", {})},
            **fields,
        )
        self.db.add(row)
        self.db.commit()
        return row


def _items(web: TestClient, **params) -> list[dict]:
    response = web.get(URL, params={"limit": 100, **params})
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _walk_project(rows: Rows, project: Project, sponsor: User, pm: User):
    """One project through each kind of decision, oldest first: (kind, actor kind, source)."""
    pid = project.id
    risk_id = 41
    planned = []

    def add(kind: str, actor_kind: str, *args, **fields) -> None:
        row = rows.add(*args, **fields)
        planned.append((kind, actor_kind, f"audit:{row.id}"))

    add(
        "request_decision",
        "person",
        gates.AUDIT_AGENT,
        "project_request",
        7,
        "gate_pass",
        actor=sponsor,
        action_taken={"gate": "approval", "reason": "Worth doing", "created": {"project_id": pid}},
    )
    add(
        "agent_draft",
        "agent",
        planner_agent.AGENT,
        planner_agent.AUDIT_SUBJECT,
        pid,
        "draft_plan",
        trigger="orchestrator",
        signals={"project": "inputs"},
        output={"plan": "draft"},
        model="claude-test",
        input_tokens=120,
        output_tokens=80,
        cost_usd=Decimal("0.012345"),
    )
    add(
        "agent_draft_review",
        "person",
        projects.AUDIT_AGENT,
        "project_plan",
        3,
        "confirm",
        actor=pm,
        action_taken={"project_id": pid},
    )
    add(
        "gate_decision",
        "person",
        gates.AUDIT_AGENT,
        "project",
        pid,
        "gate_pass",
        actor=sponsor,
        action_taken={"gate": "go_ahead", "reason": "The plan is sound"},
    )
    add(
        "risk_scoring",
        "agent",
        risk_agent.AGENT,
        risk_agent.SCORE_SUBJECT,
        risk_id,
        "score",
        trigger="orchestrator",
        signals={"project_id": pid},
    )
    add(
        "risk_scoring",
        "person",
        risks.AUDIT_AGENT,
        "risk",
        risk_id,
        "update",
        actor=pm,
        signals={"project_id": pid, "probability": 2, "impact": 3},
        output={"project_id": pid, "probability": 4, "impact": 3},
    )
    add(
        "risk_escalation",
        "agent",
        risks.AUDIT_AGENT,
        "risk",
        risk_id,
        "escalate",
        output={"project_id": pid},
        action_taken={"by": risk_agent.AGENT},
    )
    add(
        "risk_acceptance",
        "person",
        risks.AUDIT_AGENT,
        "risk",
        risk_id,
        "accept",
        actor=sponsor,
        output={"project_id": pid},
        action_taken={"reason": "Within appetite"},
    )
    add(
        "risk_rejection",
        "person",
        risks.AUDIT_AGENT,
        "risk",
        risk_id + 1,
        "reject",
        actor=pm,
        output={"project_id": pid},
        action_taken={"reason": "Not a real risk"},
    )
    add(
        "agent_draft_review",
        "person",
        risks.AUDIT_AGENT,
        "risk",
        risk_id + 2,
        "open",
        actor=pm,
        signals={"project_id": pid, "source": "agent"},
        output={"project_id": pid, "source": "agent"},
    )
    add(
        "change_decision",
        "person",
        changes.AUDIT_AGENT,
        "change_request",
        5,
        "change_approved",
        actor=sponsor,
        action_taken={"project_id": pid, "reason": "Needed for launch"},
    )
    add(
        "proposal_approval",
        "person",
        proposals.AUDIT_AGENT,
        "proposal",
        9,
        "approve",
        actor=sponsor,
        action_taken={"project_id": pid},
    )
    add(
        "proposal_sending",
        "person",
        proposals.AUDIT_AGENT,
        "proposal",
        9,
        "sent",
        actor=pm,
        action_taken={"project_id": pid},
    )
    add(
        "client_answer",
        "simulated",
        proposals.AUDIT_AGENT,
        "proposal",
        9,
        "answer",
        trigger="orchestrator",
        action_taken={
            "project_id": pid,
            "to": "accepted",
            "source": "simulated",
            "by": simulated_client.AGENT,
        },
    )
    add(
        "report_publishing",
        "person",
        reports.AUDIT_AGENT,
        "status_report",
        11,
        "published",
        actor=pm,
        action_taken={"project_id": pid},
    )
    add(
        "deliverable_acceptance",
        "person",
        delivery.AUDIT_AGENT,
        "plan_deliverable",
        21,
        "deliverable_accepted",
        actor=pm,
        action_taken={"project_id": pid, "source": "person"},
    )
    add(
        "deliverable_acceptance",
        "simulated",
        simulated_client.AGENT,
        "plan_deliverable",
        22,
        "deliverable_not_accepted",
        trigger="orchestrator",
        action_taken={"project_id": pid, "source": "simulated", "by": simulated_client.AGENT},
    )
    add(
        "close_out_tick",
        "person",
        closure.AUDIT_AGENT,
        "closure_report",
        13,
        "section_confirmed",
        actor=pm,
        action_taken={"project_id": pid, "section": "summary"},
    )
    add(
        "agent_draft_review",
        "person",
        closure.AUDIT_AGENT,
        "lesson",
        17,
        "lesson_discarded",
        actor=pm,
        signals={"source": "agent", "status": "suggested"},
        action_taken={"project_id": pid},
    )
    add(
        "agent_hold",
        "person",
        ORCHESTRATOR,
        "project",
        pid,
        "hold",
        actor=pm,
        action_taken={"reason": "Waiting on the client"},
    )
    # Item 8.4: the simulated ethics reviewer's review (labelled simulated, never a person) and
    # the sponsor's overrule of an objection.
    add(
        "ethics_review",
        "simulated",
        "ethics_reviewer_agent",
        "project",
        pid,
        "review",
        trigger="orchestrator",
        action_taken={"gate": "go_ahead", "outcome": "objections", "simulated": True},
    )
    add(
        "ethics_objection",
        "person",
        "ethics_review",
        "project",
        pid,
        "objection_overruled",
        actor=sponsor,
        action_taken={"gate": "go_ahead", "reason": "Legal signed off the notice"},
    )
    # Item 9.6: the sponsor clears the project's high-impact flag.
    add(
        "high_impact_flag",
        "person",
        "ethics_review",
        "project",
        pid,
        "high_impact_set",
        actor=sponsor,
        signals={"high_impact": True},
        output={"high_impact": False},
        action_taken={"gate": "go_ahead"},
    )
    return planned


def _not_decisions(rows: Rows, project: Project, pm: User) -> None:
    """Rows on the project that are not decisions: none may appear in the log."""
    pid = project.id
    # A refused acceptance changed nothing.
    rows.add(risks.AUDIT_AGENT, "risk", 41, "accept", actor=pm, status="rejected")
    # An edit that didn't touch the score, and a plan edit.
    rows.add(
        risks.AUDIT_AGENT,
        "risk",
        41,
        "update",
        actor=pm,
        signals={"project_id": pid, "probability": 4, "impact": 3, "title": "Old"},
        output={"project_id": pid, "probability": 4, "impact": 3, "title": "New"},
    )
    rows.add(projects.AUDIT_AGENT, "project_plan", 3, "update", actor=pm)
    # An agent run that failed proposed nothing.
    rows.add(planner_agent.AGENT, "project", pid, "draft_plan", status="error")
    # A sign-in.
    rows.add("auth", "login", "x", "lockout")


def test_one_project_through_each_kind_of_decision(web, db, sign_in):
    sponsor = _user(db, "sponsor", "Dana Sponsor")
    pm = _user(db, "project_manager", "Pat Manager")
    project = _project(db, "Warehouse forecasting", sponsor, pm)
    rows = Rows(db)
    planned = _walk_project(rows, project, sponsor, pm)
    _not_decisions(rows, project, pm)
    sign_in(web, db, "auditor")

    found = _items(web, project=project.id)

    # Each decision once, newest first, with the right kind and actor kind.
    assert [(d["kind"], d["actor_kind"], d["source_ref"]) for d in found] == planned[::-1]
    times = [d["when"] for d in found]
    assert times == sorted(times, reverse=True)
    # Every kind the code has today but v1's, which the PragMattie Sync import brings (item 8.5,
    # tests/test_pragmattie_sync_import.py).
    assert {d["kind"] for d in found} == set(decisions.KINDS) - {"v1_decision"}
    assert all(d["project_id"] == project.id for d in found)
    assert all(d["project_name"] == "Warehouse forecasting" for d in found)

    by_kind = {d["kind"]: d for d in found}
    request = by_kind["request_decision"]
    assert request["summary"] == "Approved the request"
    assert request["outcome"] == "approved"
    assert request["actor"] == "Dana Sponsor"
    assert request["reason"] == "Worth doing"
    assert request["subject_type"] == "request"
    assert request["request_id"] == 7
    assert by_kind["gate_decision"]["summary"] == "Passed the go-ahead gate"
    assert by_kind["client_answer"]["actor"] == "Simulated client"
    ethics_review = by_kind["ethics_review"]
    assert (ethics_review["actor"], ethics_review["actor_kind"]) == (
        "Simulated ethics review",
        "simulated",
    )
    assert ethics_review["summary"] == (
        "Simulated ethics review at the go-ahead gate: objections raised"
    )
    assert by_kind["ethics_objection"]["reason"] == "Legal signed off the notice"
    flag = by_kind["high_impact_flag"]
    assert flag["summary"] == "Cleared the high-impact flag before the go-ahead gate"
    assert (flag["outcome"], flag["actor"]) == ("cleared", "Dana Sponsor")
    assert by_kind["client_answer"]["outcome"] == "accepted"
    assert by_kind["risk_acceptance"]["reason"] == "Within appetite"
    # A person's decision names their role too (item 11.5); nobody else's has one.
    assert (by_kind["risk_acceptance"]["actor"], by_kind["risk_acceptance"]["actor_role"]) == (
        "Dana Sponsor",
        "sponsor",
    )
    assert by_kind["agent_draft"]["actor_role"] is None
    assert by_kind["client_answer"]["actor_role"] is None
    hold = by_kind["agent_hold"]
    assert hold["actor"] == "Pat Manager"
    assert hold["reason"] == "Waiting on the client"
    # An agent's entry opens to its inputs, output, model, tokens and cost.
    draft = by_kind["agent_draft"]
    assert draft["actor"] == "Planner agent"
    assert draft["outcome"] == "proposed"
    assert draft["record"]["inputs"] == {"project": "inputs"}
    assert draft["record"]["output"] == {"plan": "draft"}
    assert draft["record"]["model"] == "claude-test"
    assert draft["record"]["input_tokens"] == 120
    assert draft["record"]["output_tokens"] == 80
    assert draft["record"]["cost_usd"] == "0.01"
    # A person's shows what changed.
    scored = next(d for d in found if d["kind"] == "risk_scoring" and d["actor_kind"] == "person")
    assert scored["record"]["changes"] == {"probability": {"from": 2, "to": 4}}


def test_filters_narrow_the_log(web, db, sign_in):
    sponsor = _user(db, "sponsor", "Dana Sponsor")
    pm = _user(db, "project_manager", "Pat Manager")
    project = _project(db, "Warehouse forecasting", sponsor, pm)
    other = _project(db, "Other work")
    rows = Rows(db)
    _walk_project(rows, project, sponsor, pm)
    rows.add(
        risks.AUDIT_AGENT,
        "risk",
        99,
        "accept",
        actor=sponsor,
        output={"project_id": other.id},
    )
    sign_in(web, db, "auditor")

    assert {d["project_id"] for d in _items(web)} == {project.id, other.id}
    accepted = _items(web, kind="risk_acceptance")
    assert {d["project_id"] for d in accepted} == {project.id, other.id}
    assert {d["actor_kind"] for d in _items(web, who="simulated")} == {"simulated"}
    # The simulated client twice, and the simulated ethics reviewer once (item 8.4).
    assert len(_items(web, who="simulated")) == 3
    assert _items(web, who="v1") == []
    assert {d["outcome"] for d in _items(web, outcome="rejected")} == {"rejected"}
    # The walk runs from 09:01 on 4 January 2027; nothing falls on the 5th.
    assert len(_items(web, date_from="2027-01-04", date_to="2027-01-04")) == len(_items(web))
    assert _items(web, date_from="2027-01-05") == []
    assert _items(web, date_to="2027-01-03") == []
    page = web.get(URL, params={"limit": 100}).json()
    assert [k["id"] for k in page["kinds"]] == list(decisions.KINDS)
    assert {p["name"] for p in page["projects"]} == {"Warehouse forecasting", "Other work"}
    assert web.get(URL, params={"who": "robot"}).status_code == 422


def test_decisions_in_feature_tables_are_read_once(web, db, sign_in):
    """The demo data records some decisions only in a feature's table: the log reads those, and
    skips a table row the audit already records."""
    sponsor = _user(db, "sponsor", "Dana Sponsor")
    project = _project(db, "Warehouse forecasting", sponsor)
    seeded = GateDecision(
        gate_id="acceptance",
        subject_type="project",
        subject_id=project.id,
        outcome="pass",
        decided_by=sponsor.id,
        reason="Every deliverable is accepted",
        criteria=[],
        policy_version="x" * 64,
        created_at=T0,
    )
    audited = GateDecision(
        gate_id="go_ahead",
        subject_type="project",
        subject_id=project.id,
        outcome="return",
        decided_by=sponsor.id,
        reason="The plan needs another pass",
        criteria=[],
        policy_version="x" * 64,
        created_at=T0,
    )
    change = ChangeRequest(
        project_id=project.id,
        title="Add a region",
        reason="The client asked",
        changes={},
        effect={},
        decider="sponsor",
        measured_baseline_number=1,
        status="rejected",
        raised_by=sponsor.id,
        decided_by=sponsor.id,
        decision_reason="Not this quarter",
        decided_at=T0 + timedelta(hours=2),
    )
    db.add_all([seeded, audited, change])
    db.commit()
    Rows(db).add(
        gates.AUDIT_AGENT,
        "project",
        project.id,
        "gate_return",
        actor=sponsor,
        action_taken={"gate": "go_ahead", "decision_id": audited.id, "reason": "Again"},
    )
    sign_in(web, db, "auditor")

    found = _items(web)
    assert [d["source_ref"] for d in found] == [
        f"change_requests:{change.id}",
        found[1]["source_ref"],
        f"gate_decisions:{seeded.id}",
    ]
    assert found[1]["source_ref"].startswith("audit:")
    assert found[0]["summary"] == "Rejected the change request"
    assert found[0]["reason"] == "Not this quarter"
    assert found[0]["actor"] == "Dana Sponsor"
    assert found[2]["summary"] == "Passed the acceptance gate"
    assert found[2]["actor_kind"] == "person"


def _decided_change(project: Project, decider: User, minutes: int) -> ChangeRequest:
    return ChangeRequest(
        project_id=project.id,
        title="Add a region",
        reason="The client asked",
        changes={},
        effect={},
        decider="sponsor",
        measured_baseline_number=1,
        status="approved",
        raised_by=decider.id,
        decided_by=decider.id,
        decision_reason="Needed for launch",
        decided_at=T0 + timedelta(minutes=minutes),
    )


@pytest.fixture
def loaded():
    """Every row the ORM builds while the test runs, by table: what a read fetched."""
    found: list[object] = []

    def note(session, instance) -> None:
        found.append(instance)

    event.listen(Session, "loaded_as_persistent", note)
    try:
        yield found
    finally:
        event.remove(Session, "loaded_as_persistent", note)


def test_a_filtered_read_loads_only_matching_rows(web, db, sign_in, loaded):
    """Item 9.2: each source filters in SQL, so a filtered read fetches only the rows it shows."""
    sponsor = _user(db, "sponsor", "Dana Sponsor")
    pm = _user(db, "project_manager", "Pat Manager")
    project = _project(db, "Warehouse forecasting", sponsor, pm)
    other = _project(db, "Other work", sponsor)
    rows = Rows(db)
    _walk_project(rows, project, sponsor, pm)
    _walk_project(rows, other, sponsor, pm)
    mine = [_decided_change(project, sponsor, m) for m in (100, 101)]
    theirs = [_decided_change(other, sponsor, m) for m in (102, 103, 104)]
    gate = GateDecision(
        gate_id="acceptance",
        subject_type="project",
        subject_id=project.id,
        outcome="pass",
        decided_by=sponsor.id,
        reason="Every deliverable is accepted",
        criteria=[],
        policy_version="x" * 64,
        created_at=T0,
    )
    db.add_all([*mine, *theirs, gate])
    db.commit()
    sign_in(web, db, "auditor")
    loaded.clear()

    response = web.get(URL, params={"project": project.id, "kind": "change_decision"})
    page = response.json()
    assert response.status_code == 200, response.text
    # The two table rows and the walk's one audited change on the project.
    assert page["total"] == 3
    assert {r.id for r in loaded if isinstance(r, ChangeRequest)} == {c.id for c in mine}
    audited = [r for r in loaded if isinstance(r, AuditDecision)]
    assert audited and {r.agent for r in audited} == {changes.AUDIT_AGENT}
    # Nothing of another kind: no gate decision, proposal event, acceptance or report was read.
    other_tables = GateDecision | ProposalEvent | DeliverableAcceptance | StatusReport
    assert [r for r in loaded if isinstance(r, other_tables)] == []

    # The audit's rows carry no project column, so the kind filter narrows them but the
    # project is read from each row: only the change agent's rows are fetched.
    assert len(audited) == 2
    # A date range with nothing in it fetches no decision rows at all.
    loaded.clear()
    empty = web.get(URL, params={"date_from": "2027-02-01"}).json()
    assert (empty["total"], empty["items"]) == (0, [])
    assert [r for r in loaded if isinstance(r, AuditDecision | ChangeRequest | GateDecision)] == []


def test_the_page_and_total_match_the_full_read(web, db, sign_in):
    """Paging slices the same newest-first list the CSV holds, and the total counts it all."""
    sponsor = _user(db, "sponsor", "Dana Sponsor")
    pm = _user(db, "project_manager", "Pat Manager")
    project = _project(db, "Warehouse forecasting", sponsor, pm)
    _walk_project(Rows(db), project, sponsor, pm)
    db.add_all([_decided_change(project, sponsor, m) for m in (5, 30)])
    db.commit()
    sign_in(web, db, "auditor")

    everything = _items(web)
    pages = []
    for offset in range(0, len(everything), 7):
        page = web.get(URL, params={"limit": 7, "offset": offset}).json()
        assert page["total"] == len(everything)
        pages += page["items"]
    assert pages == everything
    lines = list(csv.reader(io.StringIO(web.get(CSV_URL).text)))[1:]
    assert [line[-1] for line in lines] == [d["source_ref"] for d in everything]


def test_a_ref_opens_the_page_holding_that_decision(web, db, sign_in):
    """Item 9.3: `ref` gives the page that holds the decision, within the current filters."""
    sponsor = _user(db, "sponsor", "Dana Sponsor")
    pm = _user(db, "project_manager", "Pat Manager")
    project = _project(db, "Warehouse forecasting", sponsor, pm)
    _walk_project(Rows(db), project, sponsor, pm)
    db.add_all([_decided_change(project, sponsor, m) for m in range(5, 20)])
    db.commit()
    sign_in(web, db, "auditor")

    everything = _items(web)
    assert len(everything) > 14
    wanted = everything[12]  # on the third page of 5
    page = web.get(URL, params={"limit": 5, "ref": wanted["source_ref"]}).json()
    assert (page["offset"], page["ref"], page["ref_found"]) == (10, wanted["source_ref"], True)
    assert page["items"] == everything[10:15]
    assert page["total"] == len(everything)
    # `ref` picks the page, whatever offset was asked for.
    again = web.get(URL, params={"limit": 5, "offset": 0, "ref": wanted["source_ref"]}).json()
    assert again["offset"] == 10
    # A table-row decision is found the same way.
    table = next(d for d in everything if d["source_ref"].startswith("change_requests:"))
    found = web.get(URL, params={"limit": 5, "ref": table["source_ref"]}).json()
    assert found["ref_found"] and table in found["items"]
    # Within the filters: a decision the filter leaves out isn't found.
    other_kind = next(d for d in everything if d["kind"] != "change_decision")
    filtered = web.get(
        URL, params={"kind": "change_decision", "limit": 5, "ref": other_kind["source_ref"]}
    ).json()
    assert (filtered["ref"], filtered["ref_found"], filtered["offset"]) == (None, False, 0)


@pytest.mark.parametrize("ref", ["audit:999999", "gate_decisions:1", "nowhere:3"])
def test_an_unknown_ref_gives_the_first_page_not_found(web, db, sign_in, ref):
    sponsor = _user(db, "sponsor", "Dana Sponsor")
    project = _project(db, "Warehouse forecasting", sponsor)
    db.add_all([_decided_change(project, sponsor, m) for m in (5, 30)])
    db.commit()
    sign_in(web, db, "auditor")
    page = web.get(URL, params={"ref": ref, "limit": 1}).json()
    assert (page["ref"], page["ref_found"], page["offset"], page["total"]) == (None, False, 0, 2)
    assert page["items"] == _items(web)[:1]


@pytest.mark.parametrize("ref", ["audit", "AUDIT:1", "audit:1;drop", "audit:-1"])
def test_a_malformed_ref_is_422(web, db, sign_in, ref):
    sign_in(web, db, "auditor")
    assert web.get(URL, params={"ref": ref}).status_code == 422


def test_a_ref_outside_a_sponsors_projects_is_not_found_and_not_refused(web, db, sign_in):
    sponsor = sign_in(web, db, "sponsor")
    mine = _project(db, "Mine", sponsor)
    theirs = _project(db, "Theirs", _user(db, "sponsor", "Sam Other"))
    db.add_all([_decided_change(mine, sponsor, 5), _decided_change(theirs, sponsor, 6)])
    db.commit()
    theirs_id = db.scalar(select(ChangeRequest.id).where(ChangeRequest.project_id == theirs.id))
    theirs_ref = f"change_requests:{theirs_id}"
    response = web.get(URL, params={"ref": theirs_ref})
    assert response.status_code == 200
    page = response.json()
    assert (page["ref"], page["ref_found"]) == (None, False)
    assert [d["project_id"] for d in page["items"]] == [mine.id]


# --- Who may read it


def test_a_sponsor_sees_only_their_projects_and_an_auditor_sees_all(web, db, sign_in):
    sponsor = sign_in(web, db, "sponsor")
    other_sponsor = _user(db, "sponsor", "Sam Other")
    mine = _project(db, "Mine", sponsor)
    theirs = _project(db, "Theirs", other_sponsor)
    rows = Rows(db)
    for project, who in ((mine, sponsor), (theirs, other_sponsor)):
        rows.add(
            changes.AUDIT_AGENT,
            "change_request",
            project.id,
            "change_approved",
            actor=who,
            action_taken={"project_id": project.id},
        )

    found = _items(web)
    assert [d["project_id"] for d in found] == [mine.id]
    page = web.get(URL).json()
    assert [p["name"] for p in page["projects"]] == ["Mine"]
    assert web.get(URL, params={"project": theirs.id}).status_code == 403
    assert web.get(CSV_URL, params={"project": theirs.id}).status_code == 403
    assert [d["project_id"] for d in _items(web, project=mine.id)] == [mine.id]

    for role in ("auditor", "ethics_reviewer", "admin"):
        sign_in(web, db, role, email=f"{role}@pmo.example")
        assert {d["project_id"] for d in _items(web)} == {mine.id, theirs.id}


def test_a_project_manager_sees_only_their_projects(web, db, sign_in):
    pm = sign_in(web, db, "project_manager")
    mine = _project(db, "Mine", pm=pm)
    theirs = _project(db, "Theirs")
    rows = Rows(db)
    for project in (mine, theirs):
        rows.add(
            reports.AUDIT_AGENT,
            "status_report",
            project.id,
            "published",
            actor=pm,
            action_taken={"project_id": project.id},
        )
    assert [d["project_id"] for d in _items(web)] == [mine.id]
    assert web.get(URL, params={"project": theirs.id}).status_code == 403


def test_a_role_that_is_neither_owner_nor_auditor_gets_403(web, db, sign_in, monkeypatch):
    """Every role today either reads the audit or owns projects; a new role that does neither is
    refused."""
    from app.api import decisions as route

    monkeypatch.setattr(route, "OWNERS", ())
    sign_in(web, db, "sponsor")
    assert web.get(URL).status_code == 403
    assert web.get(CSV_URL).status_code == 403


def test_without_a_session_it_is_401(web, db):
    assert web.get(URL).status_code == 401
    assert web.get(CSV_URL).status_code == 401


# --- The export


def test_the_csv_matches_the_filtered_page_row_for_row(web, db, sign_in):
    sponsor = _user(db, "sponsor", "Dana Sponsor")
    pm = _user(db, "project_manager", "Pat Manager")
    project = _project(db, "Warehouse forecasting", sponsor, pm)
    rows = Rows(db)
    _walk_project(rows, project, sponsor, pm)
    rows.add(
        risks.AUDIT_AGENT,
        "risk",
        99,
        "reject",
        actor=pm,
        output={"project_id": project.id},
        action_taken={"reason": "=HYPERLINK(1)"},
    )
    sign_in(web, db, "auditor")

    for params in ({}, {"who": "person"}, {"kind": "risk_rejection"}, {"outcome": "accepted"}):
        page = _items(web, **params)
        response = web.get(CSV_URL, params=params)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/csv")
        assert "attachment" in response.headers["content-disposition"]
        header, *lines = list(csv.reader(io.StringIO(response.text)))
        assert header[0] == "when"
        assert [line[-1] for line in lines] == [d["source_ref"] for d in page]
        assert [line[2] for line in lines] == [d["summary"] for d in page]
        assert [line[7] for line in lines] == [d["actor_kind"] for d in page]
    # A reason a spreadsheet would run as a formula is quoted.
    text = web.get(CSV_URL, params={"kind": "risk_rejection"}).text
    assert "'=HYPERLINK(1)" in [line[9] for line in list(csv.reader(io.StringIO(text)))[1:]]


# --- Drift: a new kind of decision can't be left out of the log


def _resolve(node: ast.expr, module: types.ModuleType) -> object:
    """The value an `agent=` argument names when it is a literal or a module constant."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return getattr(module, node.id, None)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        base = getattr(module, node.value.id, None)
        return getattr(base, node.attr, None) if isinstance(base, types.ModuleType) else None
    return None


def audit_agents_in(source: str, module: types.ModuleType) -> set[str]:
    """Every audit `agent` value a module's code passes as `agent=` to a call."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg == "agent":
                    value = _resolve(keyword.value, module)
                    if isinstance(value, str):
                        found.add(value)
    return found


def code_audit_agents() -> set[str]:
    root = Path(app_package.__file__).parent
    found = set()
    for path in sorted(root.rglob("*.py")):
        name = ".".join(path.relative_to(root.parent).with_suffix("").parts)
        module = importlib.import_module(name.removesuffix(".__init__"))
        found |= audit_agents_in(path.read_text(encoding="utf-8"), module)
    return found


def unmapped(agents: set[str]) -> set[str]:
    return agents - set(decisions.AUDIT_RULES) - set(decisions.NOT_DECISIONS)


def test_every_audit_agent_in_the_code_is_mapped():
    found = code_audit_agents()
    # The scan sees the agents it should: a person's, an agent's and the simulated client's.
    assert {gates.AUDIT_AGENT, risk_agent.AGENT, simulated_client.AGENT} <= found
    assert unmapped(found) == set(), "add each to AUDIT_RULES or NOT_DECISIONS in app/decisions.py"
    assert not set(decisions.AUDIT_RULES) & set(decisions.NOT_DECISIONS)


def test_the_drift_check_fails_for_an_unmapped_agent():
    module = types.ModuleType("new_feature")
    module.AUDIT_AGENT = "budget_forecast"
    source = (
        "def decide(db):\n"
        "    record_decision(db, agent=AUDIT_AGENT, subject_type='project')\n"
        "    record_decision(db, agent='gate', subject_type='project')\n"
    )
    found = audit_agents_in(source, module)
    assert found == {"budget_forecast", "gate"}
    assert unmapped(found) == {"budget_forecast"}


def test_every_table_is_mapped():
    tables = set(Base.metadata.tables)
    assert tables - set(decisions.TABLES) == set(), "say in TABLES how the log reads each table"
    assert set(decisions.TABLES) - tables == set()
    # A table read directly has a reader, and one read through the audit names a mapped agent.
    for how in decisions.TABLES.values():
        if how.startswith("audit "):
            assert how.removeprefix("audit ") in decisions.AUDIT_RULES


def test_every_rule_names_a_known_kind():
    for rules in decisions.AUDIT_RULES.values():
        for rule in rules.values():
            assert rule.kind in decisions.KINDS
