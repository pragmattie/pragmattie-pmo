"""PragMattie Sync as the live project (item 8.5): the import from a small fixture export and
snapshot (shaped like v1's), importing again changing nothing, `--reset`, the spend total to the
cent, the decisions kept as v1's, the seed leaving the project alone, the orchestrator ignoring
it and every write route refusing it. No test reaches GitHub or v1."""

import json
import shutil
from dataclasses import replace
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import decisions
from app import policy as policy_module
from app.authz import passes_guard
from app.db import engine
from app.delivery import newest_spend
from app.imports.pragmattie_sync import __main__ as command
from app.imports.pragmattie_sync import importer
from app.main import app
from app.models import (
    AuditDecision,
    Base,
    ClosureReport,
    DeliverableAcceptance,
    GateDecision,
    PlanDeliverable,
    PlanMilestone,
    Project,
    ProjectBaseline,
    ProjectPlan,
    ProjectSpend,
    User,
)
from app.models.portfolio import IMPORTED, NATIVE
from app.orchestrator import PROJECT, next_steps, subject_steps
from app.projects import IMPORTED_READ_ONLY, route_guards
from app.roles import Role
from app.seed import demo_people, seed

FIXTURES = Path(__file__).parent / "fixtures" / "pragmattie_sync"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


@pytest.fixture
def db():
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as session:
            demo_people(session)
            session.commit()
            yield session
    finally:
        Base.metadata.drop_all(engine)


@pytest.fixture
def inputs(tmp_path) -> Path:
    """A copy of the fixture files, so a test may change them."""
    folder = tmp_path / "inputs"
    shutil.copytree(FIXTURES, folder)
    return folder


def _import(db: Session, folder: Path, *, reset: bool = False) -> importer.Result:
    result = importer.run(db, folder=folder, reset=reset)
    db.commit()
    return result


def _export() -> dict:
    return json.loads((FIXTURES / "export.json").read_text())


def _v1_rows(db: Session) -> list[AuditDecision]:
    stmt = select(AuditDecision).where(AuditDecision.agent == decisions.V1_AGENT)
    return list(db.scalars(stmt.order_by(AuditDecision.id)))


def _state(db: Session) -> dict:
    """Everything the import writes, as plain values."""

    def rows(model, *columns):
        return [tuple(getattr(r, c) for c in columns) for r in db.scalars(select(model))]

    return {
        "projects": rows(Project, "id", "name", "stage", "status", "origin", "version"),
        "milestones": rows(PlanMilestone, "id", "name", "target_date", "reached_on", "version"),
        "deliverables": rows(PlanDeliverable, "id", "name", "status", "description", "version"),
        "gates": rows(GateDecision, "id", "gate_id", "outcome", "created_at"),
        "baselines": [
            (b.id, b.number, json.dumps(b.plan, sort_keys=True))
            for b in db.scalars(select(ProjectBaseline))
        ],
        "spend": rows(ProjectSpend, "id", "as_of", "amount"),
        "acceptances": rows(DeliverableAcceptance, "id", "deliverable_id", "answer", "source"),
        "closure_reports": rows(ClosureReport, "id", "version", "frozen_at"),
        "audit": rows(AuditDecision, "id", "agent", "subject_id"),
    }


def test_the_import_makes_the_project_its_plan_spend_and_decisions(db, inputs):
    result = _import(db, inputs)

    project = db.get(Project, result.project_id)
    assert project.name == "PragMattie Sync CRM rebuild"
    assert (project.origin, project.import_key) == (IMPORTED, importer.IMPORT_KEY)
    assert project.client_id is None and project.seed_key is None
    # The seed's demo sponsor user is linked as the sponsor, as the demo PM is as the PM.
    sponsor = db.scalar(select(User).where(User.email == "demo.sponsor@pragmattie.example"))
    assert (project.sponsor_user_id, project.sponsor, project.sponsor_email) == (
        sponsor.id,
        sponsor.display_name,
        "demo.sponsor@pragmattie.example",
    )
    assert project.pm_email == importer.PM_EMAIL and project.pm_user_id is not None
    # M2 is still open, so the project is in delivery, past its go-ahead gate.
    assert (project.stage, project.status) == ("delivery", "on_track")

    plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == project.id))
    milestones = list(db.scalars(select(PlanMilestone).order_by(PlanMilestone.id)))
    # M0 to M7 only: the backlog milestone and its issue are left out.
    assert [(m.name, m.target_date, m.reached_on) for m in milestones] == [
        ("M0 Foundations", date(2026, 2, 1), date(2026, 2, 3)),
        ("M1 Contacts", date(2026, 3, 2), date(2026, 3, 2)),  # no due date: its close date
        ("M2 Sync engine", date(2026, 4, 30), None),
    ]
    deliverables = {
        d.name: d
        for d in db.scalars(select(PlanDeliverable).where(PlanDeliverable.plan_id == plan.id))
    }
    assert {name: d.status for name, d in deliverables.items()} == {
        "#1 Set up the repository": "accepted",
        "#2 Add the audit table": "accepted",
        "#3 Contact list": "accepted",
        "#4 Two-way sync": "not_started",
        "#5 Sync conflict report": "accepted",
    }
    assert "Accepted on 2026-01-20" in deliverables["#1 Set up the repository"].description
    by_id = {m.id: m.name for m in milestones}
    assert by_id[deliverables["#4 Two-way sync"].milestone_id] == "M2 Sync engine"

    # The go-ahead gate is recorded as passed by v1's record, with no person as its decider, and
    # anchors baseline 1.
    [gate] = db.scalars(select(GateDecision))
    assert (gate.gate_id, gate.outcome, gate.policy_version, gate.decided_by) == (
        "go_ahead",
        "pass",
        decisions.V1_RECORD,
        None,
    )
    [baseline] = db.scalars(select(ProjectBaseline))
    assert (baseline.number, baseline.gate_decision_id) == (1, gate.id)
    assert [m["target_date"] for m in baseline.plan["milestones"]] == [
        "2026-02-01",
        "2026-03-02",
        "2026-04-30",
    ]

    # One spend entry per day with priced runs, each the total to that day.
    spend = list(db.scalars(select(ProjectSpend).order_by(ProjectSpend.id)))
    assert [(s.as_of, s.amount) for s in spend] == [
        (date(2026, 1, 10), Decimal("0.13")),
        (date(2026, 1, 12), Decimal("1.63")),
        (date(2026, 2, 3), Decimal("1.64")),
    ]
    # No person here entered them: they are v1's record, not the demo project manager's.
    assert {s.created_by for s in spend} == {None}
    # Six decisions (risk tier, gate verdicts, reviews, release) and the two decided approvals.
    # The two implementer runs are spend, not decisions; the pending approval is not a decision.
    assert len(_v1_rows(db)) == 8 == result.decisions_linked
    assert result.counts.decisions == 8
    assert not [r for r in _v1_rows(db) if r.action_taken.get("actor") == "implementer"]
    [run] = db.scalars(select(AuditDecision).where(AuditDecision.agent == importer.IMPORT_AGENT))
    assert run.action_taken["made"]["deliverables"] == 5


def test_the_spend_total_equals_the_run_costs_to_the_cent(db, inputs):
    result = _import(db, inputs)
    costs = [
        Decimal(str(row["output"]["cost_usd"]))
        for row in _export()["decisions"]
        if row["agent"] in ("implementer", "reviewer") and "cost_usd" in row["output"]
    ]
    total = sum(costs, Decimal("0")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    assert newest_spend(db, result.project_id).amount == total == result.spend_total


def test_every_decision_is_v1s_and_keeps_its_time_actor_and_tier(db, inputs, client, sign_in):
    result = _import(db, inputs)
    rows = {(r.subject_type, r.subject_id): r for r in _v1_rows(db)}
    for v1 in _export()["decisions"]:
        if v1["agent"] == "implementer":  # spend only
            assert ("v1_decision", str(v1["id"])) not in rows
            continue
        row = rows[("v1_decision", str(v1["id"]))]
        assert row.created_at == datetime.fromisoformat(v1["created_at"])
        assert row.action_taken["actor"] == v1["agent"]
        assert row.tier == v1["tier"]
        assert row.actor_user_id is None
        assert row.signals["v1"]["inputs_digest"] == v1["inputs_digest"]
    # v1's correction keeps its link to the row it corrects.
    assert rows[("v1_decision", "8")].supersedes_id == rows[("v1_decision", "5")].id
    approval = rows[("v1_approval", "pr-13-2026-02-03T09:30:00")]
    assert approval.created_at == datetime(2026, 2, 3, 10, 0)
    assert (approval.action_taken["actor"], approval.tier) == ("sim-approver", "T1")

    # The decision log shows each as decided by v1 governance, on the imported project.
    sign_in(client, db, "auditor")
    found = client.get("/api/v1/decisions", params={"who": "v1", "limit": 100}).json()
    assert found["total"] == 9  # the eight decisions and the go-ahead gate record
    assert {d["actor"] for d in found["items"]} == {"v1 governance"}
    assert {d["project_id"] for d in found["items"]} == {result.project_id}
    rejected = next(d for d in found["items"] if d["outcome"] == "rejected")
    assert rejected["summary"] == "Simulated approval of pull request 13: rejected, tier T1"
    assert rejected["reason"] == "Tests missing."


def test_importing_again_changes_nothing(db, inputs):
    first = _import(db, inputs)
    before = _state(db)
    again = _import(db, inputs)
    assert again.project_id == first.project_id
    assert not again.counts.changed
    assert _state(db) == before


def _close_everything(folder: Path) -> None:
    """Close M2 and its open issue, so the snapshot's project is closed."""
    snapshot = json.loads((folder / "milestones.json").read_text())
    for milestone in snapshot["milestones"]:
        if milestone["title"].startswith("M2"):
            milestone.update(state="closed", closed_at="2026-05-04T10:00:00Z")
    for issue in snapshot["issues"]:
        if issue["number"] == 4:
            issue.update(state="closed", closed_at="2026-05-03T10:00:00Z")
    (folder / "milestones.json").write_text(json.dumps(snapshot))


def _drop_decisions(folder: Path, *ids: int) -> None:
    export = json.loads((folder / "export.json").read_text())
    export["decisions"] = [r for r in export["decisions"] if r["id"] not in ids]
    (folder / "export.json").write_text(json.dumps(export))


def test_a_changed_record_is_brought_up_to_date(db, inputs):
    first = _import(db, inputs)
    _close_everything(inputs)
    export = _export()
    # A new reviewer run: spend and a decision.
    reviewer = next(r for r in export["decisions"] if r["agent"] == "reviewer")
    export["decisions"].append(
        dict(reviewer, id=9, created_at="2026-05-03T09:00:00", output={"cost_usd": 2})
    )
    (inputs / "export.json").write_text(json.dumps(export))

    result = _import(db, inputs)
    project = db.get(Project, first.project_id)
    assert result.project_id == first.project_id
    assert (project.stage, project.status) == ("closed", "complete")
    gates = [g.gate_id for g in db.scalars(select(GateDecision).order_by(GateDecision.id))]
    assert gates[0] == "go_ahead" and "acceptance" in gates
    assert db.scalar(select(func.count()).select_from(ProjectBaseline)) == 1
    assert newest_spend(db, project.id).amount == Decimal("3.64")
    assert len(_v1_rows(db)) == 9
    assert all(d.status == "accepted" for d in db.scalars(select(PlanDeliverable)))


def test_reset_replaces_the_project_and_keeps_its_decisions(db, inputs, client, sign_in):
    first = _import(db, inputs)
    v1_ids = [r.id for r in _v1_rows(db)]
    second = _import(db, inputs, reset=True)
    assert second.project_id != first.project_id
    assert db.get(Project, first.project_id) is None
    assert db.scalar(select(func.count()).select_from(Project)) == 1
    # The audit rows stay, are found again by their v1 key, and none is added twice.
    assert [r.id for r in _v1_rows(db)] == v1_ids
    assert second.counts.decisions == 0 and second.decisions_linked == 8
    assert db.scalar(select(func.count()).select_from(PlanDeliverable)) == 5
    assert newest_spend(db, second.project_id).amount == Decimal("1.64")
    sign_in(client, db, "auditor")
    found = client.get("/api/v1/decisions", params={"who": "v1", "limit": 100}).json()
    assert {d["project_id"] for d in found["items"]} == {second.project_id}


def test_a_missing_input_stops_with_a_plain_message(db, inputs, capsys, monkeypatch):
    (inputs / "export.json").unlink()
    with pytest.raises(importer.ImportFailed, match="export.json is missing") as raised:
        importer.run(db, folder=inputs)
    assert "python -m sdlc.export_rebuild" in str(raised.value)
    assert db.scalar(select(func.count()).select_from(Project)) == 0

    # The command reads the import's own folder; pointed at the temporary one, it says the same
    # plainly, whether or not the real files have been added to the import's folder.
    monkeypatch.setattr(importer, "HERE", inputs)
    assert command.main([]) == 2
    err = capsys.readouterr().err
    assert "export.json is missing" in err and "sdlc.export_rebuild" in err


def test_a_gate_missing_from_the_gates_file_stops_the_import(db, inputs, monkeypatch):
    real = policy_module.get_policies()
    without = {gate_id: g for gate_id, g in real.gates.gates.items() if gate_id != "go_ahead"}
    policies = replace(real, gates=replace(real.gates, gates=without))
    monkeypatch.setattr(importer, "get_policies", lambda: policies)
    with pytest.raises(importer.ImportFailed, match="no gate 'go_ahead'"):
        importer.run(db, folder=inputs)
    # It stops before anything is written.
    assert db.scalar(select(func.count()).select_from(Project)) == 0


def test_the_delivery_view_shows_the_spend_as_from_v1s_record(db, inputs, client, sign_in):
    result = _import(db, inputs)
    sign_in(client, db, "auditor")
    delivery = client.get(f"/api/v1/projects/{result.project_id}/delivery").json()
    assert delivery["spend"]["items"]
    for entry in delivery["spend"]["items"]:
        assert entry["created_by"] is None
        assert entry["from_v1_record"] is True
        assert entry["created_by_name"] == "v1's record"


def test_the_seed_and_its_reset_leave_the_imported_project_alone(db, inputs, tmp_path):
    result = _import(db, inputs)
    before = _state(db)
    # An empty import folder: this checks the seed's own clearing, whether or not the real
    # files are committed (with them, `seed --reset` re-imports the project, item 8.6).
    empty = tmp_path / "no-import"
    empty.mkdir()
    seed(db, reset=True, import_folder=empty)
    db.commit()
    project = db.get(Project, result.project_id)
    assert project is not None and project.origin == IMPORTED
    assert (
        db.scalar(
            select(func.count()).select_from(Project).where(Project.name == "PragMattie Sync")
        )
        == 0
    )
    after = _state(db)
    for key in ("milestones", "deliverables", "gates", "baselines", "spend"):
        mine = {row for row in after[key]} & set(before[key])
        assert mine == set(before[key]), key


def test_the_orchestrator_has_no_next_steps_for_the_imported_project(db, inputs):
    result = _import(db, inputs)
    rules = policy_module.get_autonomy()
    assert next_steps(db, rules) == []
    assert subject_steps(db, rules, PROJECT, result.project_id) == []
    project = db.get(Project, result.project_id)
    project.stage, project.status = "closure", "on_track"
    db.commit()
    assert next_steps(db, rules) == []


def _project_write_routes():
    """Every unsafe route that names a project in its path, with the guards it depends on."""
    for route in iter_route_contexts(app.routes):
        if not isinstance(route.original_route, APIRoute):
            continue
        if "{project_id}" in route.path or "/projects/{subject_id}" in route.path:
            guards = route_guards(route.original_route.dependant)
            for method in sorted(route.methods & UNSAFE):
                yield method, route.path, guards


def _roles(guards, passing: bool) -> list[Role]:
    """The roles that get past every one of `guards` (or, with `passing` false, the others)."""
    return [role for role in Role if all(passes_guard(role, guard) for guard in guards) == passing]


def test_every_write_route_refuses_the_imported_project_with_409(db, inputs, sign_in):
    result = _import(db, inputs)
    native = Project(name="Native", stage="planning", sponsor="S", pm="P", status="on_track")
    db.add(native)
    db.commit()
    clients: dict[Role, TestClient] = {}

    def client_for(role: Role) -> TestClient:
        if role not in clients:
            clients[role] = TestClient(app)
            sign_in(clients[role], db, role.value)
        return clients[role]

    routes = list(_project_write_routes())
    assert len(routes) > 40  # risks, plan, delivery, changes, proposals, reports, closure, ...
    for method, path, guards in routes:
        url = path.replace("{project_id}", str(result.project_id)).replace(
            "{subject_id}", str(result.project_id)
        )
        for name in ("risk_id", "milestone_id", "deliverable_id", "line_id", "change_id"):
            url = url.replace("{" + name + "}", "1")
        url = url.replace("{section}", "summary").replace("{key}", "1")
        url = url.replace("{report_id}", "1").replace("{benefit_id}", "1")
        url = url.replace("{lesson_id}", "1").replace("{stakeholder_id}", "1")
        url = url.replace("{assumption_id}", "1").replace("{gate_id}", "go_ahead")
        assert "{" not in url, url
        # A role without the route's permission gets the route's own 403, not the 409.
        for role in _roles(guards, passing=False):
            response = client_for(role).request(method, url, json={})
            assert response.status_code == 403, (method, url, role, response.status_code)
            assert response.json()["detail"] != IMPORTED_READ_ONLY
        # Each role that holds the route's permission is told the project is read-only.
        holders = _roles(guards, passing=True)
        assert holders, (method, path, guards)
        for role in holders:
            response = client_for(role).request(method, url, json={})
            assert response.status_code == 409, (method, url, role, response.status_code)
            assert response.json()["detail"] == IMPORTED_READ_ONLY
    # Reading it still works, and a native project's writes are not refused for this reason.
    manager = client_for(Role.PROJECT_MANAGER)
    assert manager.get(f"/api/v1/projects/{result.project_id}").status_code == 200
    response = manager.patch(f"/api/v1/projects/{native.id}/brief", json={})
    assert response.status_code != 409 or response.json()["detail"] != IMPORTED_READ_ONLY
    assert native.origin == NATIVE


def test_without_the_write_permission_a_write_is_403_not_409(db, inputs, sign_in):
    result = _import(db, inputs)
    url = f"/api/v1/projects/{result.project_id}/risks"
    # An auditor may read the project but not write to it: the route's own 403 comes first.
    auditor = TestClient(app)
    sign_in(auditor, db, "auditor")
    response = auditor.post(url, json={})
    assert response.status_code == 403
    assert response.json()["detail"] != IMPORTED_READ_ONLY
    # Its gate decision too, where the refusal is audited as before.
    response = auditor.post(f"/api/v1/projects/{result.project_id}/gate", json={})
    assert response.status_code == 403
    # A project manager holds the permission, so is told the project is imported, read-only.
    manager = TestClient(app)
    sign_in(manager, db, "project_manager")
    response = manager.post(url, json={})
    assert response.status_code == 409
    assert response.json()["detail"] == IMPORTED_READ_ONLY


def test_the_gate_api_shows_v1s_gate_as_decided_by_v1_governance(db, inputs, client, sign_in):
    result = _import(db, inputs)
    sign_in(client, db, "auditor")
    gate = client.get(f"/api/v1/projects/{result.project_id}/gate").json()
    decision = gate["latest_decision"]
    assert decision["outcome"] == "pass"
    assert decision["decided_by"] is None
    assert decision["decided_by_v1"] is True
    assert decision["decided_by_name"] == "v1 governance"
    assert decision["policy_version"] == decisions.V1_RECORD


def test_without_a_session_a_write_is_401_not_409(db, inputs):
    result = _import(db, inputs)
    response = TestClient(app).post(
        f"/api/v1/projects/{result.project_id}/delivery/spend",
        json={},
        headers={"X-CSRF-Token": "x"},
        cookies={"pmo_csrf": "x"},
    )
    assert response.status_code in (401, 403)


def test_the_portfolio_marks_the_imported_project(db, inputs, client, sign_in):
    result = _import(db, inputs)
    sign_in(client, db, "auditor")
    rows = client.get("/api/v1/portfolio/summary").json()["items"]
    [row] = [r for r in rows if r["id"] == result.project_id]
    assert row["imported"] is True
    assert row["baseline_number"] == 1
    assert row["spend_to_date"] == "1.64"


# --- Item 9.5: acceptance, dropped spend days and the closure report from v1's record


def test_every_done_deliverable_has_an_acceptance_from_v1s_record(db, inputs, client, sign_in):
    result = _import(db, inputs)
    done = list(db.scalars(select(PlanDeliverable).where(PlanDeliverable.status == "accepted")))
    assert len(done) == 4  # issues 1, 2, 3 and 5 closed
    rows = {r.deliverable_id: r for r in db.scalars(select(DeliverableAcceptance))}
    assert set(rows) == {d.id for d in done}
    for deliverable in done:
        row = rows[deliverable.id]
        assert (row.kind, row.answer, row.source) == ("answer", "accepted", "v1_record")
        assert row.recorded_by is None and row.round == 1
    issue_1 = next(d for d in done if d.name.startswith("#1 "))
    assert rows[issue_1.id].answered_on == date(2026, 1, 20)

    # The delivery view shows each as from v1's record, naming no person.
    sign_in(client, db, "auditor")
    view = client.get(f"/api/v1/projects/{result.project_id}/delivery").json()
    [shown] = [d for d in view["deliverables"] if d["id"] == issue_1.id]
    assert [(a["source"], a["recorded_by"]) for a in shown["acceptance"]] == [("v1_record", None)]


def test_a_dropped_spend_day_is_superseded_by_a_zero_entry(db, inputs):
    result = _import(db, inputs)
    before = list(db.scalars(select(ProjectSpend).order_by(ProjectSpend.id)))
    [dropped] = [e for e in before if e.as_of == date(2026, 1, 12)]
    _drop_decisions(inputs, 4)  # the only run on 12 January

    again = _import(db, inputs)
    # 0.123456 + 0.010004 + 0.004999 to the cent.
    assert again.spend_total == Decimal("0.14")
    assert newest_spend(db, result.project_id).amount == Decimal("0.14")
    after = list(db.scalars(select(ProjectSpend).order_by(ProjectSpend.id)))
    # Nothing is changed or deleted: the earlier entries are all still there as they were.
    assert [(e.id, e.as_of, e.amount) for e in after[: len(before)]] == [
        (e.id, e.as_of, e.amount) for e in before
    ]
    new = after[len(before) :]
    assert [(e.as_of, e.amount, e.supersedes_id) for e in new] == [
        (date(2026, 1, 12), Decimal("0.00"), dropped.id),
        (date(2026, 2, 3), Decimal("0.14"), before[-1].id),
    ]
    assert all(e.created_by is None for e in new)
    assert (again.counts.spend_days_dropped, again.counts.spend_entries) == (1, 1)
    # Importing the same export again changes nothing.
    state = _state(db)
    assert not _import(db, inputs).counts.changed
    assert _state(db) == state


def test_a_dropped_last_spend_day_writes_the_last_day_left_again(db, inputs):
    result = _import(db, inputs)
    before = list(db.scalars(select(ProjectSpend).order_by(ProjectSpend.id)))
    _drop_decisions(inputs, 7)  # the only run on 3 February, the last day

    again = _import(db, inputs)
    new = list(db.scalars(select(ProjectSpend).order_by(ProjectSpend.id)))[len(before) :]
    # The zero entry first, then 12 January again, so the newest entry is the export's total.
    assert [(e.as_of, e.amount) for e in new] == [
        (date(2026, 2, 3), Decimal("0.00")),
        (date(2026, 1, 12), Decimal("1.63")),
    ]
    assert newest_spend(db, result.project_id).amount == Decimal("1.63") == again.spend_total
    assert len(list(db.scalars(select(ProjectSpend)))) == len(before) + 2
    assert not _import(db, inputs).counts.changed


def test_the_closed_project_has_a_frozen_closure_report_from_v1s_record(
    db, inputs, client, sign_in
):
    first = _import(db, inputs)
    assert db.scalar(select(ClosureReport)) is None  # not closed yet: no report
    _close_everything(inputs)
    result = _import(db, inputs)
    assert result.counts.closure_report

    sign_in(client, db, "auditor")
    body = client.get(f"/api/v1/projects/{first.project_id}/closure").json()
    report = body["report"]
    assert report["frozen_at"] is not None
    assert report["flags"] == []
    figures = {f["key"]: f["value"] for f in report["figures"]}
    assert figures["milestones_reached"] == figures["milestones_total"] == 3
    assert figures["deliverables_accepted"] == 5
    assert figures["final_spend"] == "1.64"
    delivered = report["sections"]["delivered"]
    assert delivered.startswith("From v1's record")
    assert "3 of 3 milestones" in delivered and "$1.64" in delivered
    assert "close-out gates were passed by v1's record" in report["sections"]["remaining"]
    # Lessons stay empty, labelled as not recorded in v1.
    assert body["lessons"] == []
    assert body["lessons_note"] == "Not recorded in v1."
    # Importing again leaves the report as it was.
    state = _state(db)
    assert not _import(db, inputs).counts.changed
    assert _state(db) == state


def test_a_native_projects_closure_has_no_lessons_note(db, client, sign_in):
    project = Project(name="Native", stage="closure", sponsor="S", pm="P", status="on_track")
    db.add(project)
    db.commit()
    sign_in(client, db, "auditor")
    body = client.get(f"/api/v1/projects/{project.id}/closure").json()
    assert body["lessons_note"] is None


# --- Item 11.2: no live checks shown as failures on the imported project

GATE_PATHS = ("gate", "acceptance-gate", "close-out-gate")


def _nothing_shown_as_failing(client: TestClient, project_id: int) -> None:
    plan = client.get(f"/api/v1/projects/{project_id}/plan").json()
    assert plan["missing"] == []
    assert plan["not_recorded"] == ["estimate lines", "reporting plan"]
    for path in GATE_PATHS:
        gate = client.get(f"/api/v1/projects/{project_id}/{path}").json()
        assert gate["criteria"] == [], path
        assert gate["criteria_checked"] is False, path
        assert gate["checks_met"] is True, path


def test_the_imported_plan_names_what_v1_never_recorded(db, inputs, client, sign_in):
    result = _import(db, inputs)
    sign_in(client, db, "auditor")
    plan = client.get(f"/api/v1/projects/{result.project_id}/plan").json()
    assert plan["missing"] == []
    assert plan["not_recorded"] == ["estimate lines", "reporting plan"]


def test_the_imported_close_out_gate_runs_no_criteria(db, inputs, client, sign_in):
    result = _import(db, inputs)
    sign_in(client, db, "auditor")
    gate = client.get(f"/api/v1/projects/{result.project_id}/close-out-gate").json()
    assert gate["criteria"] == []
    assert not [c for c in gate["criteria"] if c["met"] is False]
    assert gate["criteria_checked"] is False
    # A gate v1 decided still shows its decision, without criteria run against it.
    go_ahead = client.get(f"/api/v1/projects/{result.project_id}/gate").json()
    assert go_ahead["criteria"] == []
    assert go_ahead["latest_decision"]["decided_by_v1"] is True


def test_after_a_reset_the_imported_project_shows_nothing_missing(db, inputs, client, sign_in):
    _import(db, inputs)
    result = _import(db, inputs, reset=True)
    sign_in(client, db, "auditor")
    _nothing_shown_as_failing(client, result.project_id)
