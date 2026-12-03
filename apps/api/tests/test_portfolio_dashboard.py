"""The portfolio dashboard (item 8.1): each row's figures match the project's own pages, a sponsor
never sees a draft, the "needs attention" filter, the totals, the other filters and who may read
it. No test calls a model."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_orchestrator import _project, _published, _report, _risk, _user
from test_status_reports import TARGET
from test_status_reports import _project as delivery_project

from app import delivery, portfolio
from app import policy as policy_module
from app import reports as report_rules
from app.db import engine
from app.main import app
from app.models import Base, PlanMilestone, Project, ProjectSpend, User
from app.seed import seed

URL = "/api/v1/portfolio/summary"
# Monday 19 January 2027: the first weekly period (4 to 10 January) was due on the 11th, so its
# report isn't overdue yet, and one published on the 11th is 6 working days old.
TODAY = date(2027, 1, 19)
FIRST = report_rules.Period(date(2027, 1, 4), date(2027, 1, 10), date(2027, 1, 11))
SECOND = report_rules.Period(date(2027, 1, 11), date(2027, 1, 17), date(2027, 1, 18))


@pytest.fixture
def db():
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as session:
            yield session
    finally:
        Base.metadata.drop_all(engine)


@pytest.fixture
def web(db, gates_policy) -> TestClient:
    return TestClient(app, base_url="http://localhost")


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(delivery, "today", lambda: TODAY)
    return TODAY


def _get(web: TestClient, **params) -> dict:
    response = web.get(URL, params={"limit": 100, **params})
    assert response.status_code == 200, response.text
    return response.json()


def _rows(web: TestClient, **params) -> dict[int, dict]:
    return {row["id"]: row for row in _get(web, **params)["items"]}


def _named(db: Session, name: str, stage: str = "planning", **fields) -> Project:
    """A project called `name`, with its other text fields (`sponsor`, `pm`) set after."""
    project = _project(db, stage=stage)
    project.name = name
    for key, value in fields.items():
        setattr(project, key, value)
    db.commit()
    return project


def _in_delivery(db: Session, owner: User, name: str) -> Project:
    project = db.get(Project, delivery_project(db, owner)["pid"])
    project.name = name
    db.commit()
    return project


def _rated(db: Session, project: Project, owner: User, rating: str, period=FIRST):
    report = _published(db, project, owner, period)
    report.ratings = {**report.ratings, "overall": {**report.ratings["overall"], "rating": rating}}
    db.commit()
    return report


# --- Each row matches the project's own pages


def test_each_seeded_projects_row_matches_its_own_pages(db, web, sign_in):
    """Health, budget, schedule, risk and next gate, for a seeded project in every stage."""
    seed(db)
    db.commit()
    sign_in(web, db, "auditor")
    rows = _get(web)
    assert {row["stage"] for row in rows["items"]} == set(portfolio.STAGES)
    board = web.get("/api/v1/board").json()
    cards = {c["key"]: c for column in board["columns"] for c in column["cards"]}
    for row in rows["items"]:
        pid = row["id"]
        page = web.get(f"/api/v1/projects/{pid}/delivery").json()
        assert row["baseline_number"] == page["baseline_number"]
        assert row["baseline_total"] == page["baseline_total"]
        spend = page["current_spend"]
        assert row["spend_to_date"] == (spend["amount"] if spend else None)
        late = sum(1 for m in page["milestones"] if (m["days_late"] or 0) > 0)
        assert row["late_milestones"] == (late if page["baseline_number"] else None)
        if spend and page["baseline_total"]:
            pct = Decimal(spend["amount"]) * 100 / Decimal(page["baseline_total"])
            assert Decimal(row["spent_pct"]) == pct.quantize(Decimal("0.01"))

        risks = web.get(f"/api/v1/projects/{pid}/risks?status=open&limit=100").json()["items"]
        assert row["risks"] == {
            band: sum(1 for r in risks if r["band"] == band) for band in ("High", "Medium", "Low")
        }
        assert row["escalations"] == sum(1 for r in risks if r["escalated_to"] == "sponsor")

        card = cards[f"project-{pid}"]
        assert row["report_rating"] == card["report_rating"]
        assert row["report_age_days"] == card["report_age_days"]
        flags = [w["text"] for w in card["waiting"] if w["step"] in portfolio.FLAG_STEPS]
        others = [w["text"] for w in card["waiting"] if w["step"] not in portfolio.FLAG_STEPS]
        assert [w["text"] for w in row["gate_waiting"]] == others
        assert [w["text"] for w in row["flags"]] == flags
        assert row["simulated"] == card["simulated"]
        gate = portfolio.NEXT_GATE.get(row["stage"])
        assert row["next_gate"] == gate
    # The seeded projects in delivery and after it were measured against a baseline.
    assert any(row["baseline_total"] for row in rows["items"] if row["stage"] == "delivery")
    assert all(row["baseline_total"] is None for row in rows["items"] if row["stage"] == "planning")
    sync = next(row for row in rows["items"] if row["name"] == "PragMattie Sync")
    assert sync["imported"] is True
    assert sum(row["imported"] for row in rows["items"]) == 1


def test_budget_schedule_and_risk_come_from_the_delivery_page_and_risk_register(
    db, web, sign_in, today
):
    pm = _user(db)
    project = _in_delivery(db, pm, "Forecast")
    db.add(
        ProjectSpend(
            project_id=project.id,
            amount=Decimal("250.00"),
            as_of=TODAY,
            note="Jan",
            created_by=pm.id,
        )
    )
    db.add(
        ProjectSpend(
            project_id=project.id,
            amount=Decimal("400.00"),
            as_of=TODAY,
            note="Fix",
            created_by=pm.id,
        )
    )
    first = db.scalar(select(PlanMilestone).where(PlanMilestone.target_date == TARGET))
    first.reached_on = TARGET + timedelta(days=3)
    _risk(db, project, status="open", band="High", score=20, probability=4, impact=5)
    _risk(db, project, status="open", band="Medium", score=8, probability=2, impact=4)
    _risk(db, project, status="open", band="Medium", score=8, escalated_to="sponsor")
    _risk(db, project, status="closed", band="High", score=20)
    db.commit()

    sign_in(web, db, "sponsor")
    row = _rows(web)[project.id]
    assert (row["baseline_number"], row["baseline_total"]) == (1, "1000.00")
    assert (row["spend_to_date"], row["spent_pct"]) == ("400.00", "40.00")
    assert row["late_milestones"] == 1
    assert row["risks"] == {"High": 1, "Medium": 2, "Low": 0}
    assert row["escalations"] == 1
    assert row["report_rating"] is None
    assert (row["next_gate"], row["next_gate_name"]) == ("acceptance", "acceptance gate")


def test_before_the_go_ahead_gate_a_row_has_no_baseline(db, web, sign_in):
    _named(db, "Early")
    sign_in(web, db, "project_manager")
    [row] = _get(web)["items"]
    assert row["baseline_total"] is None and row["spend_to_date"] is None
    assert row["late_milestones"] is None and row["spent_pct"] is None
    assert row["next_gate"] == "go_ahead"
    assert row["gate_waiting"], "a planning project waits on its plan"


def test_a_sponsors_row_ignores_a_draft_report(db, web, sign_in, today):
    pm = _user(db)
    project = _in_delivery(db, pm, "Forecast")
    _rated(db, project, pm, "amber")
    draft = _report(db, project, pm, SECOND)
    draft.ratings = {**draft.ratings, "overall": {**draft.ratings["overall"], "rating": "red"}}
    db.commit()
    sign_in(web, db, "sponsor")
    row = _rows(web)[project.id]
    assert (row["report_rating"], row["report_age_days"]) == ("amber", 8)
    assert row["attention"] == ["health"]


def test_no_intake_project_is_listed(db, web, sign_in):
    _project(db, stage="intake")
    sign_in(web, db, "auditor")
    assert _get(web)["items"] == []


# --- Needs attention


def _attention_world(db: Session) -> dict[str, int]:
    """One project in delivery meeting exactly each condition, and one meeting none."""
    pm = _user(db)
    sponsor = _user(db, role="sponsor", name="named-sponsor")
    ids = {}
    ids["none"] = _in_delivery(db, pm, "Calm").id
    _rated(db, db.get(Project, ids["none"]), pm, "green")

    red = _in_delivery(db, pm, "Red")
    _rated(db, red, pm, "red")
    ids["red"] = red.id
    amber = _in_delivery(db, pm, "Amber")
    _rated(db, amber, pm, "amber")
    ids["amber"] = amber.id

    late = _in_delivery(db, pm, "Late")
    plan_milestone = db.scalars(select(PlanMilestone).order_by(PlanMilestone.id.desc())).first()
    plan_milestone.reached_on = plan_milestone.target_date + timedelta(days=7)
    db.commit()
    ids["late"] = late.id

    high = _in_delivery(db, pm, "High risk")
    _risk(db, high, status="open", band="High", score=20, probability=4, impact=5)
    ids["high"] = high.id

    escalated = _in_delivery(db, pm, "Escalated")
    _risk(db, escalated, status="open", band="Medium", score=8, escalated_to="sponsor")
    ids["escalation"] = escalated.id

    # A green report the project's sponsor hasn't opened in 5 working days: the unread flag.
    unread = _in_delivery(db, pm, "Unread")
    unread.sponsor_user_id = sponsor.id
    _rated(db, unread, pm, "green")
    ids["flag"] = unread.id
    return ids


REASONS = {
    "red": "health",
    "amber": "health",
    "late": "schedule",
    "high": "risk",
    "escalation": "risk",
    "flag": "flags",
}


def test_needs_attention_returns_exactly_the_projects_meeting_a_condition(db, web, sign_in, today):
    ids = _attention_world(db)
    sign_in(web, db, "auditor")
    every = _rows(web)
    assert every[ids["none"]]["attention"] == []
    for name, reason in REASONS.items():
        assert every[ids[name]]["attention"] == [reason], name
    assert [line["text"] for line in every[ids["flag"]]["flags"]] == [
        "Waiting on the sponsor: status report to read"
    ]
    shown = _rows(web, needs_attention="true")
    assert set(shown) == {ids[name] for name in REASONS}


@pytest.mark.parametrize("condition", list(REASONS))
def test_each_condition_alone_needs_attention(db, web, sign_in, today, condition):
    ids = _attention_world(db)
    # Cancel every other project that needs attention, so only this condition is left.
    for name, pid in ids.items():
        if name not in ("none", condition):
            db.get(Project, pid).status = "cancelled"
    db.commit()
    sign_in(web, db, "sponsor")
    assert set(_rows(web, needs_attention="true")) == {ids[condition]}


# --- Totals


def test_totals_equal_the_sum_of_the_rows_without_stopped_projects(db, web, sign_in, today):
    ids = _attention_world(db)
    pm = db.scalar(select(User).where(User.role == "project_manager"))
    _named(db, "Planning one")
    _named(db, "Done", "closed")
    stopped = _in_delivery(db, pm, "Stopped")
    stopped.status = "cancelled"
    db.add(
        ProjectSpend(
            project_id=stopped.id, amount=Decimal("99.00"), as_of=TODAY, note="x", created_by=pm.id
        )
    )
    _risk(db, stopped, status="open", band="High", score=20)
    _rated(db, stopped, pm, "red")
    db.add(
        ProjectSpend(
            project_id=ids["red"], amount=Decimal("120.50"), as_of=TODAY, note="x", created_by=pm.id
        )
    )
    db.commit()
    sign_in(web, db, "auditor")

    body = _get(web, show_stopped="true")
    rows = body["items"]
    assert any(r["stopped"] for r in rows)
    live = [r for r in rows if not r["stopped"]]
    totals = body["totals"]
    assert totals["by_stage"] == {
        stage: sum(1 for r in live if r["stage"] == stage) for stage in portfolio.STAGES
    }
    assert totals["by_stage"]["delivery"] == len(ids)
    money = Decimal("0.00")
    assert totals["baseline_total"] == str(
        sum((Decimal(r["baseline_total"]) for r in live if r["baseline_total"]), money)
    )
    assert totals["spend_to_date"] == "120.50"
    assert totals["red"] == sum(1 for r in live if r["report_rating"] == "red") == 1
    assert totals["amber"] == 1
    assert totals["high_risks"] == sum(r["risks"]["High"] for r in live) == 1
    # Hidden, the stopped project changes no total.
    hidden = _get(web)
    assert all(not r["stopped"] for r in hidden["items"])
    assert hidden["totals"] == totals

    # Totals cover every row under the filters, not only the page.
    paged = _get(web, limit=2)
    assert len(paged["items"]) == 2 and paged["total"] == len(hidden["items"])
    assert paged["totals"] == totals


# --- Order, filters and access


def test_rows_are_grouped_by_stage_and_paged_in_a_stable_order(db, web, sign_in):
    _named(db, "A closed", "closed")
    _named(db, "B delivery", "delivery")
    _named(db, "Z planning", "planning")
    _named(db, "A planning", "planning")
    _named(db, "C closure", "closure")
    sign_in(web, db, "auditor")
    names = [r["name"] for r in _get(web)["items"]]
    assert names == ["A planning", "Z planning", "B delivery", "C closure", "A closed"]
    pages = [r["name"] for offset in (0, 2, 4) for r in _get(web, limit=2, offset=offset)["items"]]
    assert pages == names


def test_the_filters(db, web, sign_in, today):
    ids = _attention_world(db)
    other = _named(db, "Elsewhere", sponsor="Dana", pm="Lee")
    sign_in(web, db, "auditor")
    assert set(_rows(web, stage="planning")) == {other.id}
    assert set(_rows(web, sponsor="Dana")) == {other.id}
    assert set(_rows(web, project_manager="Lee")) == {other.id}
    assert set(_rows(web, health="red")) == {ids["red"]}
    assert set(_rows(web, health="green")) == {ids["none"], ids["flag"]}
    assert other.id in _rows(web, health="none")
    body = _get(web, stage="planning")
    # The choices come from every row, so a filter never hides its own options.
    assert body["sponsors"] == ["Dana", "S"]
    assert body["project_managers"] == ["Lee", "P"]
    assert web.get(URL, params={"stage": "intake"}).status_code == 422
    assert web.get(URL, params={"health": "blue"}).status_code == 422


def test_a_simulated_clients_project_is_labelled(db, web, sign_in):
    simulated = _project(db, client=True, client_email="buyer@client.example")
    real = _project(db, client=True, client_email="buyer@client.test")
    sign_in(web, db, "auditor")
    rows = _rows(web)
    assert rows[simulated.id]["simulated"] is True
    assert rows[real.id]["simulated"] is False
    assert rows[real.id]["client_name"] == "Client Co"


@pytest.mark.parametrize(
    "role", ["admin", "sponsor", "project_manager", "ethics_reviewer", "auditor"]
)
def test_every_role_with_project_read_sees_the_dashboard(db, web, sign_in, role):
    _project(db)
    sign_in(web, db, role)
    assert _get(web)["total"] == 1


def test_the_route_needs_a_session(db, web):
    assert web.get(URL).status_code == 401


def test_the_route_says_when_a_policy_is_missing(db, web, sign_in, monkeypatch):
    def broken():
        raise policy_module.PolicyError("no file")

    monkeypatch.setattr(policy_module, "get_autonomy", broken)
    sign_in(web, db, "sponsor")
    response = web.get(URL)
    assert response.status_code == 503
    assert "autonomy" in response.json()["detail"]


def test_the_dashboard_changes_nothing(db, web, sign_in, today):
    _attention_world(db)
    sign_in(web, db, "admin")
    before = [(p.id, p.version, p.status, p.stage) for p in db.scalars(select(Project))]
    _get(web)
    db.expire_all()
    assert [(p.id, p.version, p.status, p.stage) for p in db.scalars(select(Project))] == before
    assert web.post(URL).status_code == 405
