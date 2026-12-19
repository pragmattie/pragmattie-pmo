import re
import subprocess
import sys
from pathlib import Path

import pytest
from policy_files import policies_dir
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db import engine
from app.models import AuditDecision, Base, Client, Project, Risk
from app.models.portfolio import STAGES, STATUSES
from app.policy import load_policies, score_risk
from app.schemas.risk import RiskFields
from app.seed import (
    BRIEFS,
    CHANGE,
    CLIENTS,
    PLANS,
    PROJECTS,
    PROPOSALS,
    REQUESTS,
    RISKS,
    SEEDED_AT,
    clear_seeded,
    demo_users,
    main,
    seed,
)

API_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = API_DIR.parents[1]
EMAIL = re.compile(r"[\w.+-]+@([\w-]+\.)+[\w-]+")
URL = re.compile(r"https?://([\w-]+\.)+[\w-]+")


@pytest.fixture
def db():
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            yield session
    finally:
        Base.metadata.drop_all(engine)


def _snapshot(db: Session) -> list[tuple]:
    """Every seeded row's values, but not `version`: it counts a row's changes, so restoring a
    drifted row moves it on."""
    clients = db.execute(select(Client).order_by(Client.id)).scalars()
    projects = db.execute(select(Project).order_by(Project.id)).scalars()
    risks = db.execute(select(Risk).order_by(Risk.id)).scalars()
    return [
        tuple(getattr(row, col) for col in row.__table__.columns.keys() if col != "version")
        for row in [*clients, *projects, *risks]
    ]


def _risk_audit(db: Session) -> list[AuditDecision]:
    """The seed's own audit rows for its risks, not the seeded history of decisions on them."""
    from app.seed import HISTORY_LABEL

    stmt = select(AuditDecision).where(AuditDecision.subject_type == "risk")
    rows = db.scalars(stmt.order_by(AuditDecision.id))
    return [row for row in rows if (row.action_taken or {}).get("label") != HISTORY_LABEL]


def _audit_rows(db: Session) -> list[tuple]:
    """Every audit row, every column, in id order."""
    db.expire_all()
    columns = AuditDecision.__table__.columns.keys()
    rows = db.scalars(select(AuditDecision).order_by(AuditDecision.id))
    return [tuple(getattr(row, col) for col in columns) for row in rows]


def _count(db: Session, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


def _own_project(client_id: int) -> Project:
    """A project a person created: no seed_key."""
    return Project(
        client_id=client_id, name="Own", stage="intake", sponsor="S", pm="P", status="on_track"
    )


def test_seed_creates_three_clients_and_an_internal_project(db):
    seed(db)
    db.commit()
    assert _count(db, Client) == 3
    assert _count(db, Project) == len(PROJECTS)
    internal = db.scalars(select(Project).where(Project.client_id.is_(None))).all()
    assert [p.name for p in internal] == ["Delivery Playbook Refresh"]
    assert internal[0].sponsor_email.endswith(".example")
    # PragMattie Sync is imported from its own record (item 8.5), not seeded.
    assert db.scalar(select(Project).where(Project.name.like("PragMattie Sync%"))) is None
    client_projects = db.scalars(select(Project).where(Project.client_id.is_not(None))).all()
    assert len({p.client_id for p in client_projects}) == 3


def test_seeded_projects_use_known_stages_and_statuses():
    for project in PROJECTS:
        assert project["stage"] in STAGES, project["seed_key"]
        assert project["status"] in STATUSES, project["seed_key"]


def _strings(value) -> list[str]:
    """Every string in a seed constant, however deeply it is nested."""
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in (*_strings(k), *_strings(v))]
    if isinstance(value, list | tuple | set):
        return [s for v in value for s in _strings(v)]
    return [value] if isinstance(value, str) else []


def test_every_email_and_website_is_on_example(db):
    seed(db)
    db.commit()
    # Check the data itself, every seed constant (so an address added to any of them later fails
    # here), and what was stored, including any address hidden in a text field.
    constants = (CLIENTS, PROJECTS, REQUESTS, BRIEFS, PLANS, PROPOSALS, CHANGE, RISKS, demo_users())
    texts = _strings(constants)
    texts += [str(v) for row in _snapshot(db) for v in row if isinstance(v, str)]
    emails = [m.group(0) for t in texts for m in EMAIL.finditer(t)]
    assert emails, "seed should include contact emails"
    assert all(email.endswith(".example") for email in emails), emails
    user_emails = [user["email"] for user in demo_users()]
    assert len(user_emails) >= 2 and all(e.endswith(".example") for e in user_emails), user_emails
    hosts = [m.group(0) for t in texts for m in URL.finditer(t)]
    assert hosts, "seed should include client websites"
    assert all(host.endswith(".example") for host in hosts), hosts
    for client in db.scalars(select(Client)):
        assert client.website.removeprefix("https://").endswith(".example")
        assert client.contact_email.endswith(".example")
    for project in db.scalars(select(Project)):
        assert project.sponsor_email.endswith(".example")
        assert project.pm_email.endswith(".example")


def test_seed_is_deterministic_and_idempotent(db):
    seed(db)
    db.commit()
    first = _snapshot(db)
    # Drift a seeded row; seeding again restores it and adds nothing.
    db.scalar(select(Project).where(Project.name == "Patient Intake Redesign")).status = "off_track"
    db.commit()
    seed(db)
    db.commit()
    assert _snapshot(db) == first


# --- Seeded risks


def test_every_project_with_seeded_risks_has_ai_and_ordinary_ones(db):
    seed(db)
    db.commit()
    keys = {values["project"] for values in RISKS}
    assert len(keys) == 3
    for project in db.scalars(select(Project).where(Project.seed_key.in_(keys))):
        risks = db.scalars(select(Risk).where(Risk.project_id == project.id)).all()
        assert len(risks) >= 2, project.name
        assert {risk.category for risk in risks} == {"ai", "project"}, project.name


def test_every_band_has_a_seeded_risk(db):
    seed(db)
    db.commit()
    bands = [band.name for band in load_policies(policies_dir()).risk.priority_bands]
    assert bands == ["Low", "Medium", "High"]
    assert set(db.scalars(select(Risk.band))) == set(bands)


def test_seeded_risks_are_scored_from_the_policy_and_valid(db):
    policy = load_policies(policies_dir()).risk
    seed(db)
    db.commit()
    seeded = {values["seed_key"]: values for values in RISKS}
    for risk in db.scalars(select(Risk)):
        assert (risk.score, risk.band) == score_risk(policy, risk.probability, risk.impact)
        values = seeded[risk.seed_key]
        # Open and a person's, but for the two with decisions behind them (item 8.6).
        expected = (values.get("status", "open"), values.get("source", "person"), False)
        assert (risk.status, risk.source, risk.needs_judgement) == expected
        RiskFields.model_validate({name: getattr(risk, name) for name in RiskFields.model_fields})
    assert len({values["seed_key"] for values in RISKS}) == len(RISKS)


def test_seeding_risks_is_idempotent_and_audited(db):
    seed(db)
    db.commit()
    first = _snapshot(db)
    created = _risk_audit(db)
    assert len(created) == len(RISKS)
    assert {row.action_taken["action"] for row in created} == {"create"}
    assert all(row.actor_user_id is None for row in created)

    # Unchanged: no new rows and no new audit rows.
    seed(db)
    db.commit()
    assert _snapshot(db) == first
    assert len(_risk_audit(db)) == len(RISKS)

    # A drifted seeded risk is set back, with one audit row.
    drifted = db.scalar(select(Risk).where(Risk.band == "High").order_by(Risk.id))
    drifted.probability, drifted.impact, drifted.score, drifted.band = 1, 1, 1, "Low"
    db.commit()
    seed(db)
    db.commit()
    db.refresh(drifted)
    assert drifted.band == "High"
    rows = _risk_audit(db)
    assert len(rows) == len(RISKS) + 1
    assert rows[-1].subject_id == str(drifted.id)
    assert rows[-1].action_taken == {"action": "seed"}
    assert rows[-1].signals["band"] == "Low" and rows[-1].output["band"] == "High"


# What a reset of the whole seed clears: every seeded client, project and request.
ALL_CLEARED = (len(CLIENTS), len(PROJECTS), len(REQUESTS))


def test_seeding_leaves_a_persons_risk_alone(db):
    seed(db)
    project = db.scalar(select(Project).where(Project.seed_key == "project-brackenfold-intake"))
    own = Risk(
        project_id=project.id,
        kind="threat",
        title="A person's own risk",
        cause="c",
        effect="e",
        category="project",
        objectives=["cost"],
        response="accept",
        response_plan="p",
        status="proposed",
        source="person",
    )
    db.add(own)
    db.commit()
    seed(db)
    db.commit()
    db.refresh(own)
    assert own.seed_key is None and own.status == "proposed" and own.version == 1

    # --reset clears everything on a seeded project, whoever added it, so it restores exactly
    # the seeded state.
    cleared = clear_seeded(db)
    assert (cleared.clients, cleared.projects, cleared.requests) == ALL_CLEARED
    db.commit()
    assert _count(db, Risk) == 0
    seed(db)
    db.commit()
    assert _count(db, Project) == len(PROJECTS) and _count(db, Risk) == len(RISKS)


def test_reset_clears_only_seeded_rows(db):
    seed(db)
    own_client = Client(name="A Person's Client Ltd", website="https://own.example")
    db.add(own_client)
    db.flush()
    db.add(_own_project(own_client.id))
    db.commit()

    cleared = clear_seeded(db)
    assert (cleared.clients, cleared.projects, cleared.requests) == ALL_CLEARED
    db.commit()
    assert db.scalars(select(Client.name)).all() == ["A Person's Client Ltd"]
    assert db.scalars(select(Project.name)).all() == ["Own"]


def _plans_per_project(db: Session) -> dict[int, int]:
    from app.models import ProjectPlan

    counts = dict(
        db.execute(
            select(ProjectPlan.project_id, func.count()).group_by(ProjectPlan.project_id)
        ).all()
    )
    return {project_id: counts.get(project_id, 0) for project_id in db.scalars(select(Project.id))}


def test_every_seeded_project_has_exactly_one_plan(db):
    """The seed gives each project its plan through `new_plan`, as for any new project (5.1):
    complete where the data has one, otherwise empty with its scope from the brief, if any."""
    from app.models import ProjectPlan
    from app.plans import missing

    seed(db)
    db.commit()
    counts = _plans_per_project(db)
    assert len(counts) == len(PROJECTS)
    assert set(counts.values()) == {1}
    for project in db.scalars(select(Project)):
        plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == project.id))
        brief = BRIEFS.get(project.seed_key, {})
        assert plan.scope_in == brief.get("scope_in"), project.seed_key
        if project.seed_key in PLANS:
            assert missing(db, plan) == [], project.seed_key
        else:
            assert (plan.contingency_pct, plan.report_period) == (0, None), project.seed_key

    seed(db)  # Seeding again adds no second plan.
    db.commit()
    assert set(_plans_per_project(db).values()) == {1}

    seed(db, reset=True)
    db.commit()
    counts = _plans_per_project(db)
    assert len(counts) == len(PROJECTS)
    assert set(counts.values()) == {1}


def test_a_seeded_projects_plan_is_prefilled_from_its_brief(db):
    from app.models import ProjectBrief, ProjectPlan

    seed(db)
    db.flush()
    # A seeded project with an empty plan loses its plan, and a person rewrites its brief.
    project = db.scalar(select(Project).where(Project.seed_key == "project-playbook-refresh"))
    db.execute(delete(ProjectPlan).where(ProjectPlan.project_id == project.id))
    db.execute(delete(ProjectBrief).where(ProjectBrief.project_id == project.id))
    db.add(
        ProjectBrief(
            project_id=project.id,
            purpose="Plan better",
            objectives="Forecast weekly",
            scope_in="Forecasts",
            scope_out="Billing",
            decision_rights=[],
        )
    )
    db.commit()
    seed(db)
    db.commit()
    plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == project.id))
    assert (plan.scope_in, plan.scope_out) == ("Forecasts", "Billing")


def test_reset_also_removes_the_plans_of_the_projects_it_deletes(db):
    """Every seeded project has a plan (item 5.1); a reset that deletes it deletes the plan."""
    from datetime import date

    from app.models import PlanDeliverable, PlanEstimateLine, PlanMilestone, ProjectPlan

    seed(db)
    db.flush()
    plan = db.scalars(select(ProjectPlan).order_by(ProjectPlan.id)).first()
    milestone = PlanMilestone(plan_id=plan.id, name="Pilot", target_date=date(2027, 3, 1))
    db.add(milestone)
    db.flush()
    db.add_all(
        [
            PlanDeliverable(plan_id=plan.id, name="Forecast", milestone_id=milestone.id),
            PlanEstimateLine(plan_id=plan.id, description="Team", category="people", amount=1),
        ]
    )
    db.commit()

    clear_seeded(db)
    db.commit()
    for model in (ProjectPlan, PlanMilestone, PlanDeliverable, PlanEstimateLine):
        assert db.scalar(select(func.count()).select_from(model)) == 0, model.__name__


def test_reset_removes_a_persons_proposal_on_a_seeded_project(db):
    """A reset restores exactly the seeded state: a proposal a person added to the seeded project
    whose plan waits for one is removed, so the orchestrator drafts it again."""
    from app.models import ProjectPlan, ProjectProposal, User
    from app.proposals import plan_facts, refresh_from_plan

    seed(db)
    db.flush()
    person = User(email="pm@pmo.example", display_name="PM", password_hash="x", role="sponsor")
    project = db.scalar(select(Project).where(Project.seed_key == "project-brackenfold-intake"))
    plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == project.id))
    db.add(person)
    db.flush()
    proposal = ProjectProposal(project_id=project.id, status="draft", created_by=person.id)
    refresh_from_plan(proposal, plan_facts(db, plan))
    db.add(proposal)
    db.commit()

    seed(db, reset=True)
    db.commit()
    intake = db.scalar(select(Project).where(Project.seed_key == "project-brackenfold-intake"))
    proposals = select(ProjectProposal).where(ProjectProposal.project_id == intake.id)
    assert db.scalar(proposals) is None
    assert db.get(User, person.id) is not None


def test_reset_keeps_a_seeded_client_that_a_persons_project_uses(db):
    seed(db)
    db.commit()
    quillmere = db.scalar(select(Client).where(Client.seed_key == "client-quillmere"))
    db.add(_own_project(quillmere.id))
    db.commit()

    cleared = clear_seeded(db)
    assert (cleared.clients, cleared.projects) == (2, len(PROJECTS))
    db.commit()
    assert db.scalars(select(Client.seed_key)).all() == ["client-quillmere"]
    # Seeding again reuses that client rather than duplicating it.
    seed(db, reset=True)
    db.commit()
    assert _count(db, Client) == 3 and _count(db, Project) == len(PROJECTS) + 1


def test_reset_then_seed_gives_the_same_data(db):
    seed(db)
    db.commit()
    names = sorted(db.scalars(select(Project.name)))
    result = seed(db, reset=True)
    db.commit()
    assert (result.cleared.clients, result.cleared.projects) == (3, len(PROJECTS))
    assert result.cleared.requests == len(REQUESTS)
    assert sorted(db.scalars(select(Project.name))) == names
    assert _count(db, Client) == 3


def test_seeded_names_are_in_american_english(db):
    # Item 11.9: after a demo reset the portfolio shows the American spelling.
    seed(db, reset=True)
    db.commit()
    names = set(db.scalars(select(Project.name)))
    assert "Depot Routing Modernization" in names
    assert not [name for name in names if "isation" in name]


def test_main_seeds_and_resets(db, capsys):
    assert main([]) == 0
    assert main([]) == 0
    assert main(["--reset"]) == 0
    out = capsys.readouterr().out
    assert f"Cleared 3 clients, {len(PROJECTS)} projects, {len(REQUESTS)} requests, " in out
    assert "0 orchestrator actions and 0 inbox items." in out
    seeded = f"Seeded 3 clients, {len(PROJECTS)} projects, {len(REQUESTS)} requests and "
    assert f"{seeded}{len(RISKS)} risks." in out
    assert _count(db, Client) == 3 and _count(db, Project) == len(PROJECTS)
    assert _count(db, Risk) == len(RISKS)


def test_main_reports_a_policy_failure_without_writing(db, capsys, monkeypatch):
    import app.seed as seed_module
    from app.policy import PolicyError

    def broken():
        raise PolicyError("risk.yaml: not valid YAML")

    monkeypatch.setattr(seed_module, "risk_policy", broken)
    assert main([]) == 1
    assert "a policy could not be loaded" in capsys.readouterr().err
    assert _count(db, Client) == 0 and _count(db, Risk) == 0


def test_main_reports_a_missing_schema_without_a_traceback(capsys):
    # No tables (the fixture is not used), so the seed fails cleanly.
    assert main([]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Seed failed:") and "Traceback" not in err


def test_runs_as_a_module(tmp_path):
    env = {"APP_ENV": "test", "DATABASE_URL": f"sqlite:///{tmp_path / 'm.db'}"}
    result = subprocess.run(
        [sys.executable, "-m", "app.seed", "--help"],
        cwd=API_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0 and "--reset" in result.stdout


def test_api_lists_are_paged_and_stable(db, client, sign_in):
    sign_in(client, db, "auditor")
    seed(db)
    db.commit()
    body = client.get("/api/v1/clients").json()
    assert body["total"] == 3 and body["limit"] == 50 and body["offset"] == 0
    names = [c["name"] for c in body["items"]]
    assert names == sorted(names)
    assert "seed_key" not in body["items"][0]

    seen = []
    for offset in range(0, len(PROJECTS), 2):
        page = client.get("/api/v1/projects", params={"limit": 2, "offset": offset}).json()
        assert page["total"] == len(PROJECTS)
        seen += [p["id"] for p in page["items"]]
    assert len(seen) == len(set(seen)) == len(PROJECTS)


@pytest.mark.parametrize("path", ["/api/v1/clients", "/api/v1/projects"])
def test_api_lists_are_read_only_and_validate_paging(db, client, sign_in, path):
    sign_in(client, db, "auditor")
    assert client.get(path, params={"limit": 101}).status_code == 422
    assert client.get(path, params={"offset": -1}).status_code == 422
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(path).status_code == 405


# --- The agentic flow (item 6.9): board columns, next steps, two project managers, reset


def _seed_key_of(db: Session, subject_type: str, subject_id: int) -> str | None:
    """The seed_key of a next step's request or project; a proposal, change request, status
    report or deliverable gives its project's."""
    from app.models import (
        ChangeRequest,
        PlanDeliverable,
        ProjectPlan,
        ProjectProposal,
        ProjectRequest,
        StatusReport,
    )

    if subject_type == "request":
        return db.get(ProjectRequest, subject_id).seed_key
    owners = {
        "proposal": ProjectProposal,
        "change_request": ChangeRequest,
        "status_report": StatusReport,
    }
    if subject_type in owners:
        subject_id = db.get(owners[subject_type], subject_id).project_id
    elif subject_type == "deliverable":
        plan_id = db.get(PlanDeliverable, subject_id).plan_id
        subject_id = db.get(ProjectPlan, plan_id).project_id
    elif subject_type != "project":
        return None
    return db.get(Project, subject_id).seed_key


def _steps_by_seed_key(db: Session) -> dict[str, set[tuple[str, str]]]:
    from app import policy as policy_module
    from app.orchestrator import next_steps
    from app.risks import risk_policy

    db.expire_all()
    rules = policy_module.get_autonomy()
    found: dict[str, set[tuple[str, str]]] = {}
    for step in next_steps(db, rules, agent_mode="enforce", risk_rules=risk_policy()):
        key = _seed_key_of(db, step.subject_type, step.subject_id)
        found.setdefault(key, set()).add((step.subject_type, step.step))
    return found


def _board_columns(db: Session) -> dict[str, list[str]]:
    from app import board
    from app import policy as policy_module
    from app.board import Filters
    from app.risks import risk_policy

    db.expire_all()
    found = board.board(
        db,
        policy_module.get_autonomy(),
        Filters(),
        agent_mode="enforce",
        risk_rules=risk_policy(),
    )
    return {column: [card.key for card in cards] for column, cards in found.columns.items()}


def _demo_user(db: Session, key: str):
    from app.models import User
    from app.seed import demo_users

    email = next(u["email"] for u in demo_users() if u["key"] == key)
    return db.scalar(select(User).where(User.email == email))


def _drift(db: Session) -> None:
    """Move the demo on: work the orchestrator and people might have done since the seed."""
    from app.models import ChangeRequest, InboxItem, OrchestratorAction, ProjectRequest

    db.execute(delete(ChangeRequest))
    queues = db.scalar(
        select(ProjectRequest).where(ProjectRequest.seed_key == "request-larchwick-queues")
    )
    queues.status = "withdrawn"
    db.scalar(select(Project).where(Project.seed_key == "project-quillmere-yard")).stage = "closed"
    action = OrchestratorAction(
        step="draft_plan",
        subject_type="project",
        subject_id="4",
        mode="agent",
        agent="planner",
        who="agent",
        reason="the plan is incomplete",
        due_at=SEEDED_AT,
        policy_digest="0" * 64,
        open_key="draft_plan:project:4",
    )
    db.add(action)
    db.flush()
    db.add(
        InboxItem(
            step="pass_gate",
            subject_type="request",
            subject_id="2",
            who="sponsor",
            reason="the request is waiting at the approval gate",
            policy_digest="0" * 64,
            open_key="pass_gate:request:2",
            action_id=action.id,
        )
    )
    db.commit()


# The orchestrator's next steps for each seeded item, as (subject type, step).
EXPECTED_STEPS = {
    # A draft request with no value case: the intake agent drafts one.
    "request-brackenfold-referrals": {("request", "draft_value_case")},
    # A submitted request at its approval gate; its yellow data readiness makes it high-impact AI
    # work, so the simulated ethics reviewer reviews it first (item 8.6).
    "request-larchwick-queues": {("request", "ethics_review"), ("request", "pass_gate")},
    # In planning with an empty plan: the planner agent drafts it.
    "project-playbook-refresh": {("project", "draft_plan")},
    # A complete plan and no proposal: the proposal agent drafts one.
    "project-brackenfold-intake": {("project", "draft_proposal")},
    # A sent proposal: the simulated client answers it.
    "project-brackenfold-rota": {("proposal", "client_answer")},
    # Ready for its go-ahead gate.
    "project-larchwick-onboarding": {("project", "pass_gate")},
    # In delivery (item 7.8): a pending change request, decided by a project manager; the
    # current period's report, due now, for the status report agent; and a deliverable offered
    # to the simulated client, which answers it.
    "project-quillmere-routing": {
        ("change_request", "decide_change_pm"),
        ("project", "draft_status_report"),
        ("deliverable", "client_acceptance"),
    },
    # In closure with every close-out check met: the sponsor's tick at the close-out gate.
    "project-quillmere-yard": {("project", "pass_gate")},
}


# The steps a status report waits on a person for; none applies to the seeded reports.
REPORT_FLAG_STEPS = (
    "publish_status_report",
    "report_unread",
    "report_overdue_pm",
    "report_overdue_sponsor",
)


def test_after_a_reset_every_board_column_has_a_card(db):
    from app.board import COLUMNS

    seed(db)
    db.commit()
    _drift(db)
    seed(db, reset=True)
    db.commit()
    columns = _board_columns(db)
    assert list(columns) == list(COLUMNS)
    assert all(columns.values()), columns


def test_after_a_reset_the_orchestrators_next_steps_match_the_seeded_states(db):
    seed(db)
    db.commit()
    _drift(db)
    seed(db, reset=True)
    db.commit()
    found = _steps_by_seed_key(db)
    for seed_key, expected in EXPECTED_STEPS.items():
        assert expected <= found.get(seed_key, set()), (seed_key, found.get(seed_key))
    # The project in closure waits only on the close-out gate, and the closed one on nobody.
    assert found["project-quillmere-yard"] == EXPECTED_STEPS["project-quillmere-yard"]
    assert "project-larchwick-statements" not in found
    # No seeded status report waits to be published or read.
    names = {step for steps in found.values() for _, step in steps}
    assert not names & set(REPORT_FLAG_STEPS), names
    # Nothing waits on anything but the seeded items.
    assert set(found) <= set(EXPECTED_STEPS)


def test_reset_restores_the_same_board_and_next_steps(db):
    seed(db)
    db.commit()
    columns, steps = _board_columns(db), _steps_by_seed_key(db)
    _drift(db)
    assert _steps_by_seed_key(db) != steps
    seed(db, reset=True)
    db.commit()
    # Ids move on (they are never reused), so compare each card's column by count.
    assert {c: len(keys) for c, keys in _board_columns(db).items()} == {
        c: len(keys) for c, keys in columns.items()
    }
    assert _steps_by_seed_key(db) == steps


def test_reset_clears_orchestrator_actions_and_inbox_items_and_keeps_every_audit_row(db):
    from app.models import InboxItem, OrchestratorAction

    seed(db)
    db.commit()
    _drift(db)
    before = _audit_rows(db)
    result = seed(db, reset=True)
    db.commit()
    assert (result.cleared.orchestrator_actions, result.cleared.inbox_items) == (1, 1)
    assert _count(db, OrchestratorAction) == 0 and _count(db, InboxItem) == 0
    after = _audit_rows(db)
    # Every earlier row is still there, unchanged in every column; the reset only appended.
    assert len(after) > len(before)
    assert after[: len(before)] == before
    row = db.scalar(
        select(AuditDecision)
        .where(AuditDecision.subject_type == "demo_portfolio")
        .order_by(AuditDecision.id.desc())
    )
    assert row.action_taken["action"] == "reset_portfolio"
    assert row.action_taken["cleared"]["orchestrator_actions"] == 1
    assert row.action_taken["cleared"]["inbox_items"] == 1
    assert row.action_taken["cleared"]["projects"] == len(PROJECTS)
    assert row.actor_user_id is None


def test_seeded_clients_are_simulated(db):
    seed(db)
    db.commit()
    assert [c.simulated for c in db.scalars(select(Client))] == [True] * len(CLIENTS)


def test_two_project_managers_exist_and_each_seeded_request_names_a_demo_user(db):
    from app.models import ProjectRequest, User

    seed(db, reset=True)
    db.commit()
    managers = db.scalars(select(User).where(User.role == "project_manager")).all()
    assert len(managers) == 2
    assert all(m.email.endswith(".example") and m.is_active for m in managers)
    ids = {m.id for m in managers}
    assert {p.pm_user_id for p in db.scalars(select(Project))} == ids
    assert {r.requested_by for r in db.scalars(select(ProjectRequest))} <= ids


def test_demo_users_have_distinct_personal_names_with_their_role():
    """Item 11.3: the two project managers no longer read as the same person."""
    from app.seed import demo_users

    names = [u["display_name"] for u in demo_users()]
    assert len(set(names)) == len(names)
    assert not any("2" in name or name.startswith("Demo ") for name in names)
    for user in demo_users():
        assert user["display_name"].endswith(f"({user['role'].replace('_', ' ').title()})")
    assert {u["email"] for u in demo_users() if u["role"] == "project_manager"} == {
        "demo.project.manager@pragmattie.example",
        "demo.project.manager.2@pragmattie.example",
    }


def test_the_demo_follows_one_project_manager(db):
    """Item 11.3: every project but the yard pilot belongs to the first project manager, and
    the seeded change request is raised by the other one."""
    from app.models import ChangeRequest, PlanMilestone, ProjectPlan

    seed(db, reset=True)
    db.commit()
    first, second = _demo_user(db, "project_manager"), _demo_user(db, "project_manager_2")
    owners = {p.seed_key: p.pm_user_id for p in db.scalars(select(Project))}
    expected = {
        "project-quillmere-routing": first.id,
        "project-brackenfold-intake": first.id,
        "project-larchwick-onboarding": first.id,
        "project-playbook-refresh": first.id,
        "project-brackenfold-rota": first.id,
        "project-larchwick-statements": first.id,
        "project-quillmere-yard": second.id,
    }
    assert {key: owners[key] for key in expected} == expected
    for key in ("project-brackenfold-intake", "project-larchwick-onboarding"):
        project = db.scalar(select(Project).where(Project.seed_key == key))
        assert project.pm == first.display_name and project.pm_email == first.email
        plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == project.id))
        milestones = db.scalars(select(PlanMilestone).where(PlanMilestone.plan_id == plan.id))
        assert {m.owner_user_id for m in milestones} == {first.id}
    change = db.scalar(select(ChangeRequest).where(ChangeRequest.status == "submitted"))
    assert change.raised_by == second.id != first.id


def test_the_seeded_change_is_decided_by_the_other_project_manager(db, client):
    from app.models import ChangeRequest
    from app.security import CSRF_COOKIE, SESSION_COOKIE, issue_token

    seed(db, reset=True)
    db.commit()
    # The submitted one: the closed project's was decided in the past (item 8.6).
    change = db.scalar(select(ChangeRequest).where(ChangeRequest.status == "submitted"))
    project = db.get(Project, change.project_id)
    raiser, own_pm = _demo_user(db, "project_manager_2"), _demo_user(db, "project_manager")
    assert change.status == "submitted" and change.decider == "project_manager"
    assert change.raised_by == raiser.id and project.pm_user_id == own_pm.id

    def decide_as(user):
        client.cookies.set(SESSION_COOKIE, issue_token(user.id, user.role).token)
        client.cookies.set(CSRF_COOKIE, "test-csrf-value")
        client.headers["X-CSRF-Token"] = "test-csrf-value"
        return client.post(
            f"/api/v1/projects/{project.id}/changes/{change.id}/decide",
            json={
                "version": change.version,
                "outcome": "approve",
                "reason": "The stock count week can't be moved; three days is fine.",
            },
        )

    # The project manager who raised it can't decide it; the project's own one can.
    assert decide_as(raiser).status_code == 403
    response = decide_as(own_pm)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"


def _sign_in_as(client, user) -> None:
    from app.security import CSRF_COOKIE, SESSION_COOKIE, issue_token

    client.cookies.set(SESSION_COOKIE, issue_token(user.id, user.role).token)
    client.cookies.set(CSRF_COOKIE, "test-csrf-value")
    client.headers["X-CSRF-Token"] = "test-csrf-value"


def test_after_a_reset_the_sent_proposals_contributors_exclude_its_approver(db, client):
    """Item 6.10: the seeded copies record the project manager who wrote them, so the demo
    sponsor who approved them did not contribute, and a non-contributor records the answer."""
    from app.models import ProjectProposal, ProposalEvent, ProposalVersion

    seed(db, reset=True)
    db.commit()
    sponsor, pm = _demo_user(db, "sponsor"), _demo_user(db, "project_manager")
    for copy in db.scalars(select(ProposalVersion)):
        assert copy.contributors == [copy.submitted_by]
        approval = db.scalar(
            select(ProposalEvent).where(
                ProposalEvent.version_id == copy.id, ProposalEvent.kind == "approve"
            )
        )
        assert approval.actor_user_id == sponsor.id
        assert sponsor.id not in copy.contributors
    rota = db.scalar(select(Project).where(Project.seed_key == "project-brackenfold-rota"))
    proposal = db.scalar(select(ProjectProposal).where(ProjectProposal.project_id == rota.id))
    assert proposal.status == "sent"
    _sign_in_as(client, pm)
    body = client.get(f"/api/v1/projects/{rota.id}/proposal").json()
    assert body["contributors"] == [pm.id] and sponsor.id not in body["contributors"]
    _sign_in_as(client, _demo_user(db, "project_manager_2"))
    response = client.post(
        f"/api/v1/projects/{rota.id}/proposal/answer",
        json={
            "version": body["version"],
            "answer": "accepted",
            "answered_on": SEEDED_AT.date().isoformat(),
            "note": "Accepted by phone",
        },
    )
    assert response.status_code == 200, response.text


def test_after_a_reset_the_demo_sponsor_decides_the_proposal_waiting_for_approval(db, client):
    """The orchestrator drafts and submits the waiting project's proposal after the project
    manager reviews it: the project manager is its only contributor, so the demo sponsor may
    approve it."""
    from app import proposals as rules
    from app.models import ProjectPlan, ProjectProposal
    from app.models.base import utcnow
    from app.models.proposal import TEXT_SECTIONS

    seed(db, reset=True)
    db.commit()
    from app.models import User

    sponsor = _demo_user(db, "sponsor")
    project = db.scalar(select(Project).where(Project.seed_key == "project-brackenfold-intake"))
    pm = db.get(User, project.pm_user_id)
    assert pm.role == "project_manager"
    plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == project.id))
    proposal = rules.new_proposal(db, plan, None)
    for name in TEXT_SECTIONS:
        setattr(proposal, name, f"The proposal agent's {name.replace('_', ' ')}, reviewed")
        rules.mark_section(
            proposal, name, source="agent", reviewed_by=pm.id, reviewed_at=utcnow().isoformat()
        )
    db.flush()
    assert rules.submit_refusal(db, proposal) is None
    rules.submit(db, proposal, actor_user_id=None, trigger="orchestrator")
    db.commit()
    assert rules.latest_version(db, proposal.id).contributors == [pm.id]

    url = f"/api/v1/projects/{project.id}/proposal"
    _sign_in_as(client, sponsor)
    body = client.get(url).json()
    assert body["status"] == "submitted" and sponsor.id not in body["contributors"]
    response = client.post(
        f"{url}/approve",
        json={"version": body["version"], "reason": "Matches the plan and the client's brief"},
    )
    assert response.status_code == 200, response.text
    db.expire_all()
    assert db.get(ProjectProposal, proposal.id).status == "approved"


# --- Delivery and closure history (item 7.8)


def _project(db: Session, seed_key: str) -> Project:
    return db.scalar(select(Project).where(Project.seed_key == seed_key))


def _history(db: Session) -> dict[str, dict]:
    """Each seeded project's delivery and closure records, without ids or read-now times, so two
    seeds can be compared."""
    from app.models import (
        ClosureBenefit,
        ClosureReport,
        DeliverableAcceptance,
        Lesson,
        ProjectSpend,
        StatusReport,
    )
    from app.plans import milestones_of

    db.expire_all()
    found = {}
    for project in db.scalars(select(Project).order_by(Project.seed_key)):
        plan = _plan_of(db, project)
        reports = db.scalars(
            select(StatusReport)
            .where(StatusReport.project_id == project.id)
            .order_by(StatusReport.period_start)
        )
        closure = db.scalar(select(ClosureReport).where(ClosureReport.project_id == project.id))
        found[project.seed_key] = {
            "stage": project.stage,
            "milestones": [
                (m.name, m.target_date, m.reached_on, m.reached_note)
                for m in milestones_of(db, plan.id)
            ],
            "deliverables": [(d.name, d.status) for d in _deliverables(db, project)],
            "spend": [
                (s.as_of, s.amount)
                for s in db.scalars(
                    select(ProjectSpend)
                    .where(ProjectSpend.project_id == project.id)
                    .order_by(ProjectSpend.as_of)
                )
            ],
            "acceptance": [
                (a.deliverable_name, a.kind, a.offered_on, a.answered_on)
                for a in db.scalars(
                    select(DeliverableAcceptance)
                    .where(DeliverableAcceptance.project_id == project.id)
                    .order_by(DeliverableAcceptance.id)
                )
            ],
            "reports": [
                (r.period_start, r.status, r.sections, r.ratings, r.flags) for r in reports
            ],
            "closure": closure and (closure.sections, closure.flags, closure.frozen_at),
            "benefits": [
                (b.value_now, b.value_now_on, b.measure_by)
                for b in db.scalars(
                    select(ClosureBenefit)
                    .where(ClosureBenefit.project_id == project.id)
                    .order_by(ClosureBenefit.id)
                )
            ],
            "lessons": [
                (x.source, x.what_happened, x.status, x.suggest_as_risk)
                for x in db.scalars(
                    select(Lesson).where(Lesson.project_id == project.id).order_by(Lesson.id)
                )
            ],
        }
    return found


def _plan_of(db: Session, project: Project):
    from app.models import ProjectPlan

    return db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == project.id))


def _deliverables(db: Session, project: Project) -> list:
    from app.models import PlanDeliverable

    plan = _plan_of(db, project)
    stmt = select(PlanDeliverable).where(PlanDeliverable.plan_id == plan.id)
    return list(db.scalars(stmt.order_by(PlanDeliverable.id)))


def test_seed_reset_twice_gives_the_same_delivery_and_closure_history(db):
    seed(db, reset=True)
    db.commit()
    first = _history(db)
    _drift(db)
    seed(db, reset=True)
    db.commit()
    assert _history(db) == first
    seed(db, reset=True)
    db.commit()
    assert _history(db) == first


def test_the_project_in_delivery_has_its_history_and_a_draft_due_now(db):
    from app import delivery
    from app.models import DeliverableAcceptance, StatusReport
    from app.models.delivery import OFFER

    seed(db, reset=True)
    db.commit()
    project = _project(db, "project-quillmere-routing")
    history = _history(db)["project-quillmere-routing"]
    assert project.stage == "delivery"
    # Two milestones reached, the first a few days after its target.
    reached = [m for m in history["milestones"] if m[2] is not None]
    assert len(reached) == 2
    (_, late_target, late_on, note), (_, target, on, _) = reached
    assert late_on > late_target and note and on <= target
    # A deliverable in each status up to ready for acceptance.
    statuses = {status for _, status in history["deliverables"]}
    assert statuses == {"not_started", "in_progress", "ready_for_acceptance"}
    assert len(history["spend"]) == 3
    # One deliverable offered and not yet answered.
    rows = db.scalars(
        select(DeliverableAcceptance).where(DeliverableAcceptance.project_id == project.id)
    ).all()
    assert [row.kind for row in rows] == [OFFER]
    offered = next(d for d in _deliverables(db, project) if d.id == rows[0].deliverable_id)
    assert offered.status == "ready_for_acceptance"
    # Two published reports for past periods (the second amber on schedule) and a draft for the
    # current one, due now and empty, so the agent drafts it.
    reports = db.scalars(
        select(StatusReport)
        .where(StatusReport.project_id == project.id)
        .order_by(StatusReport.period_start)
    ).all()
    assert [r.status for r in reports] == ["published", "published", "draft"]
    assert [r.ratings["schedule"]["rating"] for r in reports[:2]] == ["green", "amber"]
    draft = reports[-1]
    assert draft.due_on <= delivery.today() and not any((draft.sections or {}).values())
    assert all(r.published_at.date() == r.due_on for r in reports[:2])


def test_the_project_in_closure_waits_only_on_the_sponsors_tick(db):
    from app.models import ClosureReport, GateDecision
    from app.orchestrator import close_out_checks_met

    seed(db, reset=True)
    db.commit()
    project = _project(db, "project-quillmere-yard")
    history = _history(db)["project-quillmere-yard"]
    assert (project.stage, project.status) == ("closure", "on_track")
    assert {status for _, status in history["deliverables"]} == {"accepted"}
    assert all(m[2] is not None for m in history["milestones"])
    # One benefit measured, one with an owner and a date to measure it.
    (value_now, measured_on, _), (later, _, measure_by) = history["benefits"]
    assert value_now and measured_on and later is None and measure_by
    assert len(history["lessons"]) == 2
    report = db.scalar(select(ClosureReport).where(ClosureReport.project_id == project.id))
    assert report.frozen_at is None and all(report.sections.values())
    assert close_out_checks_met(db, project)
    gates = db.scalars(
        select(GateDecision.gate_id).where(
            GateDecision.subject_type == "project", GateDecision.subject_id == project.id
        )
    ).all()
    assert "close_out" not in gates and {"go_ahead", "acceptance"} <= set(gates)


def test_the_closed_project_has_a_frozen_closure_report_and_lessons_for_the_risk_agent(db):
    from app.models import ClosureReport

    seed(db, reset=True)
    db.commit()
    project = _project(db, "project-larchwick-statements")
    history = _history(db)["project-larchwick-statements"]
    assert (project.stage, project.status) == ("closed", "complete")
    report = db.scalar(select(ClosureReport).where(ClosureReport.project_id == project.id))
    assert report.frozen_at is not None and all(report.sections.values()) and report.figures
    assert all(value_now for value_now, _, _ in history["benefits"])
    lessons = history["lessons"]
    assert len(lessons) == 3
    assert {status for _, _, status, _ in lessons} == {"recorded"}
    assert any(suggest for *_, suggest in lessons)


def test_each_published_reports_deliverable_figures_are_as_at_its_period_end(db):
    from app.models import StatusReport
    from app.models.plan import DELIVERABLE_STATUSES
    from app.reports import figure_value
    from app.seed import ROUTING

    seed(db, reset=True)
    db.commit()
    project = _project(db, "project-quillmere-routing")
    ids = [d.id for d in _deliverables(db, project)]
    published = db.scalars(
        select(StatusReport)
        .where(StatusReport.project_id == project.id, StatusReport.status == "published")
        .order_by(StatusReport.period_start)
    ).all()
    assert len(published) == len(ROUTING["reports"]) == 2
    then = [values["statuses"] for values in ROUTING["reports"]]
    for report, statuses in zip(published, then, strict=True):
        for status in DELIVERABLE_STATUSES:
            key = f"deliverables_{status}"
            figure = next(f for f in report.figures if f["key"] == key)
            expected = [ids[i] for i, s in enumerate(statuses) if s == status]
            assert figure_value(report.figures, key) == len(expected), (report.period_end, key)
            assert [s["id"] for s in figure["sources"]] == expected, (report.period_end, key)
    # The history only moves forward: no deliverable is further on in a report than it is in a
    # later report or now.
    order = {status: i for i, status in enumerate(DELIVERABLE_STATUSES)}
    for earlier, later in zip(then, [*then[1:], ROUTING["statuses"]], strict=True):
        assert all(order[a] <= order[b] for a, b in zip(earlier, later, strict=True))
    # The first report says data is still loading, so nothing was ready for acceptance; the
    # depot data feed was ready by the second, before it was offered.
    first = published[0]
    assert figure_value(first.figures, "deliverables_ready_for_acceptance") == 0
    assert "loading" in first.sections["summary"]
    assert then[1][ROUTING["offer"][0]] == "ready_for_acceptance"


def test_the_checker_finds_nothing_in_any_seeded_report(db):
    from app import reports as report_rules
    from app.models import ClosureReport, StatusReport
    from app.models.closure import CLOSURE_SECTIONS

    seed(db, reset=True)
    db.commit()
    status_reports = db.scalars(select(StatusReport)).all()
    closure_reports = db.scalars(select(ClosureReport)).all()
    assert len(status_reports) == 3 and len(closure_reports) == 2
    for report in status_reports:
        found = report_rules.check(report.sections, report.figures, report_rules.period_of(report))
        assert found == [] and report.flags == [], (report.period_start, found)
    for report in closure_reports:
        found = report_rules.check(report.sections, report.figures, None, CLOSURE_SECTIONS)
        assert found == [] and report.flags == [], (report.project_id, found)
        assert report.figures


def test_seeded_agent_text_is_labelled_and_reviewed(db):
    from app.models import AuditDecision, ClosureReport, Lesson, StatusReport
    from app.seed import FINISHED, ROUTING

    seed(db, reset=True)
    db.commit()
    agent_sections = 0
    reports = [*db.scalars(select(StatusReport)), *db.scalars(select(ClosureReport))]
    for report in reports:
        for name, text in (report.sections or {}).items():
            if not text:
                continue
            source = report.section_sources[name]
            assert source["source"] in ("agent", "person") and source["reviewed_by"], name
            agent_sections += source["source"] == "agent"
    lessons = db.scalars(select(Lesson)).all()
    agent_lessons = [lesson for lesson in lessons if lesson.source == "agent"]
    assert agent_lessons and all(lesson.reviewed_by for lesson in agent_lessons)
    assert all(lesson.created_by is None for lesson in agent_lessons)
    in_reports = sum(len(r["agent"]) for r in ROUTING["reports"])
    in_closures = sum(len(f["agent"]) for f in FINISHED.values())
    expected = in_reports + in_closures
    assert agent_sections == expected
    row = db.scalar(
        select(AuditDecision)
        .where(AuditDecision.agent == "seed", AuditDecision.subject_type == "demo_portfolio")
        .order_by(AuditDecision.id.desc())
    )
    labelled = row.action_taken["agent_labelled"]
    assert labelled["lessons"] == len(agent_lessons)
    assert labelled["status_report_sections"] + labelled["closure_report_sections"] == expected


def test_one_shadow_pass_over_the_seed_drafts_one_report_and_one_acceptance(db, monkeypatch):
    from collections import Counter

    from app.config import get_settings
    from app.models import (
        AuditDecision,
        DeliverableAcceptance,
        InboxItem,
        OrchestratorAction,
        StatusReport,
    )
    from app.orchestrator import run_pass

    seed(db, reset=True)
    db.commit()
    settings = get_settings()
    monkeypatch.setattr(settings, "orchestrator_mode", "shadow")
    monkeypatch.setattr(settings, "agent_mode", "enforce")
    before = (
        _count(db, StatusReport),
        db.scalar(select(func.count()).where(StatusReport.status == "published")),
        _count(db, DeliverableAcceptance),
    )
    # The seeded history has the orchestrator's past holds; the pass's own rows come after.
    last_audit = db.scalar(select(func.max(AuditDecision.id)))
    # A shadow pass calls no agent, so it needs no Claude client.
    report = run_pass(db, settings, None)
    assert report.ran and report.agent_calls == 0
    steps = Counter(outcome.step for outcome in report.outcomes)
    assert steps["draft_status_report"] == 1
    assert steps["client_acceptance"] == 1
    assert steps["publish_status_report"] == 0
    routing = _project(db, "project-quillmere-routing")
    acceptance = next(o for o in report.outcomes if o.step == "client_acceptance")
    assert acceptance.subject_id in {d.id for d in _deliverables(db, routing)}
    drafted = next(o for o in report.outcomes if o.step == "draft_status_report")
    assert drafted.subject_id == routing.id
    # Shadow changes nothing: no report, answer, inbox item or action, only audit rows.
    db.expire_all()
    after = (
        _count(db, StatusReport),
        db.scalar(select(func.count()).where(StatusReport.status == "published")),
        _count(db, DeliverableAcceptance),
    )
    assert after == before
    assert _count(db, InboxItem) == 0 and _count(db, OrchestratorAction) == 0
    rows = db.scalars(
        select(AuditDecision).where(
            AuditDecision.agent == "orchestrator", AuditDecision.id > last_audit
        )
    ).all()
    assert rows and {row.status for row in rows} == {"skipped"}


def test_every_seed_run_removes_the_retired_pragmattie_sync_placeholder(db):
    """An older seed made a placeholder "PragMattie Sync" project; the import replaces it (item
    8.5), so any seed run deletes it and its risks."""
    seed(db)
    db.commit()
    placeholder = Project(
        seed_key="project-pragmattie-sync",
        name="PragMattie Sync",
        stage="planning",
        sponsor="Rosalind Ashcombe",
        pm="Alex Morgan (Project Manager)",
        status="on_track",
    )
    db.add(placeholder)
    db.flush()
    db.add(
        Risk(
            project_id=placeholder.id,
            kind="threat",
            title="Issue text steers the build agent",
            cause="c",
            effect="e",
            category="ai",
            objectives=["quality"],
            response="reduce",
            response_plan="p",
            status="proposed",
            source="person",
            seed_key="risk-sync-hidden-instructions",
        )
    )
    db.commit()
    seed(db)
    db.commit()
    assert db.scalar(select(Project).where(Project.name == "PragMattie Sync")) is None
    assert db.scalar(select(Risk).where(Risk.seed_key == "risk-sync-hidden-instructions")) is None
    assert _count(db, Project) == len(PROJECTS)


# --- Portfolio and oversight demo data (item 8.6)

IMPORT_FIXTURES = Path(__file__).parent / "fixtures" / "pragmattie_sync"


@pytest.fixture(autouse=True)
def _no_committed_import(tmp_path, monkeypatch):
    """`seed --reset` imports PragMattie Sync from the import's own folder (item 8.5). Point it
    at an empty folder, so these tests hold whether or not a person has added the real files; a
    test that wants the import passes `import_folder`."""
    from app.imports.pragmattie_sync import importer

    empty = tmp_path / "no-import"
    empty.mkdir()
    monkeypatch.setattr(importer, "HERE", empty)


def _seeded_history(db: Session) -> list[AuditDecision]:
    from app.seed import HISTORY_LABEL

    rows = db.scalars(select(AuditDecision).order_by(AuditDecision.id))
    return [row for row in rows if (row.action_taken or {}).get("label") == HISTORY_LABEL]


def _current_history(db: Session) -> list[AuditDecision]:
    """The seeded history rows of the latest seed run, the set the views show."""
    from app.audit import SEED_RUN, current_seed_run

    run = current_seed_run(db)
    return [row for row in _seeded_history(db) if row.action_taken[SEED_RUN] == run]


def _subject_keys(db: Session) -> dict[tuple[str, str], str]:
    """Each seeded history subject's seed key (`app.seed.Past.subject`), by its type and id."""
    from app.seed import subject_ids

    return {
        (subject_type, str(id_)): key
        for subject_type, ids in subject_ids(db).items()
        for key, id_ in ids.items()
    }


def _oversight(db: Session) -> dict:
    """What 8.6 adds, without ids or read-now times, so two resets can be compared."""
    from app import agent_registry, autonomy, decisions
    from app.models import ChangeRequest, EthicsReview, GateDecision, ProjectRequest, User

    db.expire_all()
    requests = {r.id: r.seed_key for r in db.scalars(select(ProjectRequest))}
    projects = {p.id: p.seed_key for p in db.scalars(select(Project))}
    owners = {"request": requests, "project": projects}
    keys = _subject_keys(db)
    return {
        "risks": sorted(
            (r.seed_key, r.status, r.source, r.band, r.review_date)
            for r in db.scalars(select(Risk))
        ),
        "changes": sorted(
            (projects[c.project_id], c.title, c.status, c.decider)
            for c in db.scalars(select(ChangeRequest))
        ),
        "gates": sorted(
            (g.gate_id, owners[g.subject_type][g.subject_id], g.outcome)
            for g in db.scalars(select(GateDecision))
        ),
        "ethics": sorted(
            (e.kind, owners[e.subject_type][e.subject_id], e.pass_number, e.outcome, e.answer)
            for e in db.scalars(select(EthicsReview))
        ),
        # The current set, its subjects by seed key (each reset gives them new ids).
        "history": [
            (r.agent, r.subject_type, keys[r.subject_type, r.subject_id], r.status, r.created_at)
            for r in _current_history(db)
        ],
        "runs": {
            name: [(r.status, r.action, r.when) for r in agent_registry.recent_runs(db, name)]
            for name in autonomy.AGENTS
        },
        "kinds": sorted({d.kind for d in decisions.read(db)}),
        "decisions": len(decisions.read(db)),
        "active": sorted((u.role, u.is_active) for u in db.scalars(select(User))),
    }


def _portfolio_rows(db: Session):
    from app import policy, portfolio
    from app.agent_registry import effective_autonomy
    from app.risks import risk_policy

    db.expire_all()
    rules = effective_autonomy(db, policy.get_autonomy())
    return portfolio.rows(db, rules, agent_mode="enforce", risk_rules=risk_policy())


def _seed_runs(db: Session) -> list[AuditDecision]:
    stmt = select(AuditDecision).where(
        AuditDecision.agent == "seed", AuditDecision.subject_type == "demo_portfolio"
    )
    return list(db.scalars(stmt.order_by(AuditDecision.id)))


def test_seed_reset_twice_gives_the_same_oversight_data(db):
    from app.audit import SEED_RUN

    seed(db, reset=True)
    db.commit()
    first = _oversight(db)
    rows = len(_seeded_history(db))
    seed(db, reset=True)
    db.commit()
    assert _oversight(db) == first
    # Each reset appends a fresh set, tagged with its own run; the views read only the latest.
    assert len(_seeded_history(db)) == 2 * rows
    runs = _seed_runs(db)
    assert runs[-1].action_taken["history_rows"] == {"written": rows, "total": rows}
    current = _current_history(db)
    assert len(current) == rows
    assert {row.action_taken[SEED_RUN] for row in current} == {runs[-1].subject_id}


def test_a_plain_seed_over_an_unchanged_portfolio_keeps_the_current_history(db):
    from app.audit import current_seed_run

    seed(db, reset=True)
    db.commit()
    rows, run = len(_seeded_history(db)), current_seed_run(db)
    seed(db)
    db.commit()
    assert len(_seeded_history(db)) == rows
    assert current_seed_run(db) == run
    assert _seed_runs(db)[-1].action_taken["history_rows"]["written"] == 0


def test_a_reset_in_a_later_week_appends_a_fresh_history_that_matches_the_moved_records(
    db, monkeypatch
):
    from datetime import date, timedelta

    from app import agent_registry, autonomy, decisions, delivery
    from app.audit import SEED_RUN, current_seed_run
    from app.models import StatusReport
    from app.seed import DELIVERY_PROJECT, RISKS

    def reports() -> list[StatusReport]:
        project = _project(db, DELIVERY_PROJECT)
        stmt = select(StatusReport).where(StatusReport.project_id == project.id)
        return list(db.scalars(stmt.order_by(StatusReport.period_start)))

    monkeypatch.setattr(delivery, "today", lambda: date(2026, 12, 4))
    seed(db, reset=True)
    db.commit()
    first_report = reports()[0].period_start
    first_run = current_seed_run(db)
    before = _audit_rows(db)

    monkeypatch.setattr(delivery, "today", lambda: date(2026, 12, 18))
    seed(db, reset=True)
    db.commit()
    # The audit only grew: every earlier row is there, unchanged in every column.
    after = _audit_rows(db)
    assert len(after) > len(before) and after[: len(before)] == before
    run = current_seed_run(db)
    assert run != first_run and run == _seed_runs(db)[-1].subject_id

    # The registry and the decision log show exactly one set of seeded history: the latest.
    seeded = {row.id: row.action_taken[SEED_RUN] for row in _seeded_history(db)}
    shown = {
        seeded[r.id]
        for name in autonomy.AGENTS
        for r in agent_registry.recent_runs(db, name)
        if r.id in seeded
    }
    refs = (d.source_ref.partition(":") for d in decisions.read(db))
    logged = {seeded[int(i)] for kind, _, i in refs if kind == "audit" and int(i) in seeded}
    assert shown == {run} and logged == {run}
    current = _current_history(db)
    assert len(current) * 2 == len(seeded)

    # The risk rows name risks that exist now, by id, as the risk routes write them.
    risks = {r.id: r.seed_key for r in db.scalars(select(Risk))}
    route = str(_project(db, DELIVERY_PROJECT).id)
    agent_run = next(
        r
        for r in current
        if r.agent == "risk_agent" and (r.subject_type, r.subject_id) == ("project", route)
    )
    assert [risks[i] for i in agent_run.action_taken["saved_risk_ids"]] == [RISKS[-1]["seed_key"]]
    assert "saved_risks" not in agent_run.action_taken
    on_risks = [r for r in current if r.subject_type == "risk"]
    assert on_risks and all(int(r.subject_id) in risks for r in on_risks)

    # The project moved on two weeks, and the report drafts moved with its report periods.
    periods = reports()
    assert periods[0].period_start == first_report + timedelta(days=14)
    drafts = [r for r in current if r.agent == "status_report_agent"]
    assert drafts
    by_id = {str(report.id): report for report in periods}
    for row in drafts:
        report = by_id[row.subject_id]
        assert report.period_start <= row.created_at.date() <= report.period_end, row.subject_id


def test_the_portfolio_needs_attention_for_some_projects_but_not_all(db):
    from app.portfolio import STAGES as PORTFOLIO_STAGES
    from app.reports import AMBER, HIGH_BAND, RED

    seed(db, reset=True)
    db.commit()
    rows = _portfolio_rows(db)
    assert {row.stage for row in rows} == set(PORTFOLIO_STAGES)
    assert any(row.report_rating in (RED, AMBER) for row in rows)
    assert any(row.late_milestones for row in rows)
    assert any(row.risks.get(HIGH_BAND) for row in rows)
    attention = [row for row in rows if row.attention]
    assert 0 < len(attention) < len(rows)


def test_every_agent_has_past_runs_a_failure_and_a_persons_hold(db):
    from datetime import datetime

    from app import agent_registry, autonomy

    seed(db, reset=True)
    db.commit()
    for name in autonomy.AGENTS:
        runs = agent_registry.recent_runs(db, name)
        assert runs, name
        assert any(run.status == "error" for run in runs), name
        assert agent_registry.holds(db, name, datetime(2000, 1, 1)) >= 1, name
    # Every hold was a person's, and every run the orchestrator's; each row is labelled.
    for row in _seeded_history(db):
        action = row.action_taken
        if action.get("action") == "hold":
            assert row.actor_user_id is not None and row.trigger == "human"
        elif row.agent in autonomy.AGENTS:
            assert row.actor_user_id is None and row.trigger == "orchestrator"
        assert row.signals["label"] == action["label"]


def test_seeded_runs_agree_with_the_records(db):
    from app.config import get_settings
    from app.models import ClosureReport, Lesson, StatusReport
    from app.seed import FINISHED, ROUTING, _cost

    seed(db, reset=True)
    db.commit()
    settings = get_settings()
    keys = _subject_keys(db)
    for row in _seeded_history(db):
        action = row.action_taken
        if row.input_tokens is not None:
            tokens = (row.input_tokens, row.output_tokens)
            assert row.cost_usd == _cost(row.agent, tokens, settings), row.subject_id
        if row.status != "ok" or row.agent not in ("closure_agent", "status_report_agent"):
            continue
        if row.agent == "closure_agent":
            # The sections and lessons it drafted are the ones its closure report labels its own.
            key = keys[row.subject_type, row.subject_id]
            finished = FINISHED[key]
            assert tuple(action["sections"]) == finished["agent"]
            agent_lessons = [x for x in finished["lessons"] if x["source"] == "agent"]
            assert action["lessons"] == len(agent_lessons)
            report = db.get(ClosureReport, int(row.subject_id))
            project = db.get(Project, report.project_id)
            assert project.seed_key == key
            for name in action["sections"]:
                assert report.section_sources[name]["source"] == "agent"
            lessons = db.scalars(select(Lesson).where(Lesson.project_id == project.id)).all()
            assert sum(1 for x in lessons if x.source == "agent") == action["lessons"]
        else:
            key, number = keys[row.subject_type, row.subject_id].rsplit(":report-", 1)
            expected = ROUTING["reports"][int(number) - 1]["agent"]
            assert tuple(action["sections"]) == expected
            project = _project(db, key)
            reports = db.scalars(
                select(StatusReport)
                .where(StatusReport.project_id == project.id)
                .order_by(StatusReport.period_start)
            ).all()
            report = reports[int(number) - 1]
            assert str(report.id) == row.subject_id
            for name in action["sections"]:
                assert report.section_sources[name]["source"] == "agent"


def test_after_the_seed_with_the_import_the_log_has_every_kind_and_no_unmapped_agent(db):
    from test_decisions import unmapped

    from app import decisions

    result = seed(db, reset=True, import_folder=IMPORT_FIXTURES)
    db.commit()
    assert result.imported.startswith("imported:")
    found = decisions.read(db)
    assert {d.kind for d in found} == set(decisions.KINDS)
    # The decision-kind drift check from item 8.2, against what the seed wrote.
    agents = set(db.scalars(select(AuditDecision.agent).distinct()))
    assert unmapped(agents) == set()
    # The seeded history's decisions are in the log (their projects: see the test below).
    history = {f"audit:{row.id}" for row in _current_history(db)}
    assert any(d.source_ref in history for d in found)


def test_every_current_history_row_names_a_real_record_of_its_type(db):
    from datetime import date

    from app.models import (
        ClosureReport,
        Lesson,
        PlanDeliverable,
        ProjectProposal,
        ProjectRequest,
        StatusReport,
    )
    from app.seed import history

    models = {
        "project": Project,
        "request": ProjectRequest,
        "project_request": ProjectRequest,
        "risk": Risk,
        "proposal": ProjectProposal,
        "closure_report": ClosureReport,
        "status_report": StatusReport,
        "lesson": Lesson,
        "deliverable": PlanDeliverable,
    }
    seed(db, reset=True)
    db.commit()
    current = _current_history(db)
    assert {row.subject_type for row in current} == set(models)
    assert {past.subject_type for past in history(date.today())} == set(models)
    for row in current:
        assert row.subject_id.isdigit(), (row.subject_type, row.subject_id)
        assert db.get(models[row.subject_type], int(row.subject_id)), row.subject_id
        assert "seed_key" not in row.action_taken
    # Each names the record its seed key named: a lesson and a deliverable by their place.
    keys = _subject_keys(db)
    lesson = next(row for row in current if row.subject_type == "lesson")
    statements = _project(db, keys[lesson.subject_type, lesson.subject_id].split(":")[0])
    lessons = db.scalars(
        select(Lesson.id).where(Lesson.project_id == statements.id).order_by(Lesson.id)
    ).all()
    assert keys["lesson", lesson.subject_id].endswith(":lesson-2")
    assert int(lesson.subject_id) == lessons[1]


def test_the_seeded_history_shows_the_same_rows_and_projects_as_before(db):
    """The Agents page and the decision log show each row of `app.seed.history` once, with the
    project it names, as when the rows named their project by seed key."""
    from app import agent_registry, autonomy, decisions, delivery
    from app.seed import delivery_start, history

    seed(db, reset=True)
    db.commit()
    db.expire_all()
    expected = history(delivery_start(delivery.today()))
    current = _current_history(db)
    keys = _subject_keys(db)
    assert [
        (r.agent, r.subject_type, keys[r.subject_type, r.subject_id], r.status, r.created_at)
        for r in current
    ] == [(p.agent, p.subject_type, p.subject, p.status, p.at) for p in expected]
    # The decision log: each history decision once, with its project.
    projects = {p.seed_key: p.id for p in db.scalars(select(Project))}
    by_ref = {f"audit:{row.id}": past for row, past in zip(current, expected, strict=True)}
    logged = [d for d in decisions.read(db) if d.source_ref in by_ref]
    assert logged and len({d.source_ref for d in logged}) == len(logged)
    for d in logged:
        past = by_ref[d.source_ref]
        assert d.project_id == (projects[past.project] if past.project else None), past
    # The Agents page: every agent's recent runs are this run's history rows.
    rows = {row.id for row in current}
    for name in autonomy.AGENTS:
        runs = agent_registry.recent_runs(db, name)
        assert runs and {r.id for r in runs} <= rows, name


def test_reset_skips_the_import_and_says_so_without_its_files(db, tmp_path, capsys):
    from app.seed import IMPORT_SKIPPED

    result = seed(db, reset=True, import_folder=tmp_path)
    db.commit()
    assert result.imported == IMPORT_SKIPPED
    assert main(["--reset"]) == 0
    assert f"PragMattie Sync import {IMPORT_SKIPPED}." in capsys.readouterr().out


@pytest.mark.parametrize("users_last", [False, True], ids=["reset-last", "users-last"])
def test_the_demo_ethics_reviewer_stays_inactive_whichever_command_runs_last(
    db, monkeypatch, capsys, users_last
):
    from app import ethics
    from app.authz import Role
    from app.models import User
    from app.seed import INACTIVE_ROLES, seed_users

    monkeypatch.delenv("CI", raising=False)  # `seed users` refuses to print where CI is set
    commands = [lambda: seed(db, reset=True), lambda: seed_users(db)]
    for command in reversed(commands) if users_last else commands:
        command()
        db.commit()
    db.expire_all()
    reviewer = _demo_user(db, Role.ETHICS_REVIEWER.value)
    assert reviewer.is_active is False
    assert not ethics.reviewers_on_staff(db)
    others = [u for u in db.scalars(select(User)) if u.role != Role.ETHICS_REVIEWER.value]
    assert others and all(u.is_active for u in others)
    # The printed list says the demo ethics reviewer is inactive, and why.
    assert main(["users"]) == 0
    out = capsys.readouterr().out
    reason = INACTIVE_ROLES[Role.ETHICS_REVIEWER.value]
    assert f"{reviewer.email} ({Role.ETHICS_REVIEWER.value}) is inactive: {reason}." in out
    db.expire_all()
    assert _demo_user(db, Role.ETHICS_REVIEWER.value).is_active is False


def test_the_yellow_request_waits_at_its_approval_gate_on_the_ethics_review(db):
    from app import ethics
    from app.models import ProjectRequest

    seed(db, reset=True)
    db.commit()
    request = db.scalar(
        select(ProjectRequest).where(ProjectRequest.seed_key == "request-larchwick-queues")
    )
    seat = ethics.seat(db, ethics.REQUEST, request)
    assert request.status == "submitted"
    assert seat.applies and seat.needs_review and seat.next_pass == 1
    assert not ethics.reviewers_on_staff(db)
    # The approved yard request's round ended clear, as did its project's at the go-ahead.
    yard = db.scalar(
        select(ProjectRequest).where(ProjectRequest.seed_key == "request-quillmere-yard")
    )
    assert ethics.seat(db, ethics.REQUEST, yard).status == ethics.CLEAR
    project = _project(db, "project-quillmere-yard")
    assert ethics.seat(db, ethics.PROJECT, project).status == ethics.CLEAR


def test_a_shadow_pass_over_the_seed_shows_one_ethics_review_and_passes_no_gate(db, monkeypatch):
    from collections import Counter

    from app.config import get_settings
    from app.models import EthicsReview, ProjectRequest
    from app.orchestrator import run_pass

    seed(db, reset=True)
    db.commit()
    settings = get_settings()
    monkeypatch.setattr(settings, "orchestrator_mode", "shadow")
    monkeypatch.setattr(settings, "agent_mode", "enforce")
    reviews = _count(db, EthicsReview)
    report = run_pass(db, settings, None)
    assert report.ran and report.agent_calls == 0
    steps = Counter(outcome.step for outcome in report.outcomes)
    assert steps["ethics_review"] == 1
    review = next(o for o in report.outcomes if o.step == "ethics_review")
    queues = db.scalar(
        select(ProjectRequest).where(ProjectRequest.seed_key == "request-larchwick-queues")
    )
    assert review.subject_id == queues.id
    assert review.detail == "would run"  # the simulated ethics reviewer takes it
    # At the waiting request's approval gate, the pass would run the ethics review and send the
    # gate itself to a person: nothing would pass it.
    on_queues = {
        (o.step, o.detail)
        for o in report.outcomes
        if (o.subject_type, o.subject_id) == ("request", queues.id)
    }
    assert on_queues <= {("ethics_review", "would run"), ("pass_gate", "would send to a person")}
    gates = [o for o in report.outcomes if o.step == "pass_gate"]
    assert all(o.detail == "would send to a person" for o in gates)
    db.expire_all()
    assert db.get(ProjectRequest, queues.id).status == "submitted"
    assert _count(db, EthicsReview) == reviews


class _ObjectingClient:
    """Claude, answering every call with one ethics objection."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def create(self, request: dict):
        import json

        from app.agents.risk_agent import ClaudeReply

        self.calls.append(request)
        objection = {
            "point": "Rotas set from forecasts may cut staff at branches with footfall gaps.",
            "change": "Have a person check the two branches' rotas until their gaps are filled.",
        }
        reply = {"outcome": "objections", "objections": [objection]}
        return ClaudeReply(json.dumps(reply), 1000, 200, "end_turn")


def test_the_first_enforce_pass_runs_the_simulated_review_and_raises_one_objection(db, monkeypatch):
    from app import autonomy, ethics
    from app.config import get_settings
    from app.models import AgentSwitch, GateDecision, ProjectRequest
    from app.orchestrator import run_pass

    seed(db, reset=True)
    # Only the simulated ethics reviewer may call Claude in this pass.
    admin = _demo_user(db, "admin")
    for name in autonomy.AGENTS:
        if name != ethics.AGENT:
            db.add(AgentSwitch(name=name, switched_on=False, reason="test", changed_by=admin.id))
    db.commit()
    settings = get_settings()
    monkeypatch.setattr(settings, "orchestrator_mode", "enforce")
    monkeypatch.setattr(settings, "agent_mode", "enforce")
    gates_before = _count(db, GateDecision)
    client = _ObjectingClient()
    run_pass(db, settings, client)
    db.commit()
    assert len(client.calls) == 1
    db.expire_all()
    queues = db.scalar(
        select(ProjectRequest).where(ProjectRequest.seed_key == "request-larchwick-queues")
    )
    seat = ethics.seat(db, ethics.REQUEST, queues)
    assert seat.status == ethics.WAITING_ANSWERS and seat.simulated
    assert len(seat.open_objections()) == 1
    assert _count(db, GateDecision) == gates_before


def test_the_orchestrator_doesnt_count_a_seeded_run_as_an_agents_work(db):
    """The planner's seeded shadow run names the project in planning by id, yet the planner
    still drafts its empty plan: the seeded history pictures runs, it isn't one."""
    from app.agents import planner_agent
    from app.orchestrator import _agent_ran

    seed(db, reset=True)
    db.commit()
    project = _project(db, "project-playbook-refresh")
    seeded = [
        r
        for r in _current_history(db)
        if (r.agent, r.subject_id, r.status) == ("planner_agent", str(project.id), "ok")
    ]
    assert seeded
    assert not _agent_ran(db, planner_agent.AGENT, planner_agent.AUDIT_SUBJECT, project.id)
