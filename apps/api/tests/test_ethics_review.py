"""The ethics reviewer seat (item 8.4): when it applies, the gate's 409 while it isn't clear (at
the approval and go-ahead gates), a real reviewer taking the seat, objections (one inbox item
each), the one re-review, the overrule by the subject's own sponsor, a review round that holds
while the inputs change and a new one once it has ended, no seat once no trigger holds, the
fallback when the agent is off, and the review cap."""

import json
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from test_gates import _decide, _status, _submitted
from test_go_ahead_gate import _add_risk, _from_request
from test_go_ahead_gate import _decide as _go_ahead
from test_go_ahead_gate import _project as _ready_project
from test_intake import add_readiness

from app import ethics, orchestrator
from app import policy as policies
from app.agent_registry import effective_autonomy
from app.agents.risk_agent import ClaudeReply
from app.api.intake import readiness_of
from app.db import engine
from app.main import app
from app.models import (
    AuditDecision,
    Base,
    EthicsReview,
    InboxItem,
    PlanDeliverable,
    PlanMilestone,
    Project,
    ProjectPlan,
    ProjectRequest,
    Risk,
    User,
)
from app.models.ethics import SIMULATED
from app.policy import EthicsReviewRule
from app.roles import Role
from app.snapshot import Snapshot

URL = "/api/v1/requests"
PROJECTS = "/api/v1/projects"
ALL = EthicsReviewRule(
    gates=("approval", "go_ahead"),
    triggers=("readiness_not_green", "needs_judgement_risk", "high_impact_flag"),
)
OBJECTION = {"point": "People scored by the model are not told", "change": "Tell them and why"}
OVERRULE = "The client's legal team has signed off the notice wording"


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
def pm(web, db, sign_in) -> User:
    return sign_in(web, db, "project_manager")


def _as(db, sign_in, role: str, email: str | None = None) -> tuple[TestClient, User]:
    other = TestClient(app, base_url="http://localhost")
    return other, sign_in(other, db, role, email)


@pytest.fixture
def sponsor(db, sign_in, pm) -> TestClient:
    return _as(db, sign_in, "sponsor")[0]


def _seat(db, rid: int) -> ethics.Seat:
    db.expire_all()
    return ethics.seat(db, "request", db.get(ProjectRequest, rid), ALL)


def _green(rid, pm):
    return add_readiness(rid, pm.id, pm.id, approach_rating="green")


def _project(db, rid: int, **fields) -> Project:
    project = Project(
        name="Forecasting",
        stage="planning",
        sponsor="S",
        pm="P",
        status="on_track",
        **fields,
    )
    db.add(project)
    db.flush()
    db.get(ProjectRequest, rid).project_id = project.id
    db.commit()
    return project


# --- When the seat applies: one test per trigger, and none without one


def test_a_yellow_readiness_area_marks_the_work_high_impact(web, db, pm):
    rid = _submitted(web, pm, uses_ai=True)  # approach is yellow
    found = _seat(db, rid)
    assert found.status == ethics.MISSING
    assert found.triggers == ["a readiness area is rated yellow or red (approach)"]


def test_the_high_impact_flag_marks_the_work_high_impact(web, db, pm, sponsor):
    rid = _create_green(web, db, pm)
    assert _seat(db, rid).status == ethics.NOT_NEEDED
    response = web.put(f"{URL}/{rid}/high-impact", json={"high_impact": True})
    assert response.status_code == 200, response.text
    assert _seat(db, rid).triggers == ["it is flagged high-impact"]
    row = db.scalar(
        select(AuditDecision).where(
            AuditDecision.agent == "ethics_review", AuditDecision.status == "ok"
        )
    )
    assert row.action_taken["action"] == "high_impact_set"


def test_an_open_risk_needing_judgement_marks_a_project_high_impact(web, db, pm):
    rid = _create_green(web, db, pm)
    project = _project(db, rid)
    found = ethics.seat(db, "project", project, ALL)
    assert found.status == ethics.NOT_NEEDED
    db.add(
        Risk(
            project_id=project.id,
            title="Unfair scoring",
            kind="threat",
            cause="c",
            effect="e",
            category="ai",
            objectives=["quality"],
            response="reduce",
            response_plan="p",
            status="open",
            needs_judgement=True,
            source="person",
        )
    )
    db.commit()
    found = ethics.seat(db, "project", project, ALL)
    assert found.triggers == ["an open risk needs a person's judgement"]
    assert found.status == ethics.MISSING


def test_work_with_no_trigger_gets_no_seat(web, db, pm, sponsor):
    rid = _create_green(web, db, pm)
    assert _seat(db, rid).applies is False
    assert sponsor.get(f"{URL}/{rid}/gate").json()["ethics_review"] is None
    assert _decide(sponsor, rid).status_code == 200


def test_work_that_does_not_use_ai_gets_no_seat_even_when_flagged(web, db, pm):
    rid = _submitted(web, pm)
    db.get(ProjectRequest, rid).high_impact = True
    db.commit()
    assert _seat(db, rid).applies is False


def _create_green(web, db, pm) -> int:
    from test_intake import _create, _move, add_value_case

    rid = _create(web, uses_ai=True).json()["id"]
    add_value_case(rid, pm.id)
    _green(rid, pm)
    assert _move(web, rid, "submit", 1).status_code == 200
    return rid


# --- The gate refuses while the review is missing or an objection is open


def test_the_gate_refuses_with_the_reason_while_the_review_is_missing(web, db, pm, sponsor):
    rid = _submitted(web, pm, uses_ai=True)
    response = _decide(sponsor, rid)
    assert response.status_code == 409
    unmet = {c["id"]: c for c in response.json()["detail"]["unmet"]}
    assert set(unmet) == {"ethics_review"}
    assert "needs an ethics review first" in unmet["ethics_review"]["detail"]
    gate = sponsor.get(f"{URL}/{rid}/gate").json()
    assert gate["ethics_review"]["status"] == "missing"
    assert gate["ethics_review"]["next_reviewer"] == "sponsor"  # no reviewer, agents off


def test_a_real_reviewer_takes_the_seat_and_objections_go_round(web, db, pm, sponsor, sign_in):
    rid = _submitted(web, pm, uses_ai=True)
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    assert sponsor.get(f"{URL}/{rid}/ethics-review").json()["next_reviewer"] == "ethics_reviewer"
    # With a reviewer on staff, the sponsor may not review in their place.
    body = {"outcome": "objections", "objections": [OBJECTION]}
    assert sponsor.post(f"{URL}/{rid}/ethics-review", json=body).status_code == 403

    seat = reviewer.post(f"{URL}/{rid}/ethics-review", json=body).json()
    assert seat["status"] == "waiting_answers"
    review = seat["reviews"][0]
    assert (review["reviewer"], review["simulated"], review["label"]) == (
        "person",
        False,
        "Ethics review",
    )
    response = _decide(sponsor, rid)
    assert response.status_code == 409
    assert "waiting for the project manager" in response.json()["detail"]["unmet"][0]["detail"]

    answer = {"answer": "changed", "text": "A notice now goes to everyone scored"}
    seat = web.post(f"{URL}/{rid}/ethics-review/objections/o1/answer", json=answer).json()
    assert seat["status"] == "re_review"
    # The one re-review keeps the objection: it goes to the sponsor.
    seat = reviewer.post(f"{URL}/{rid}/ethics-review", json=body).json()
    assert seat["status"] == "with_sponsor"
    assert [r["pass_number"] for r in seat["reviews"]] == [1, 2]
    assert _decide(sponsor, rid).status_code == 409

    # A third review is refused: the seat is with the sponsor.
    assert reviewer.post(f"{URL}/{rid}/ethics-review", json=body).status_code == 409


def test_a_sponsors_overrule_with_a_reason_clears_the_seat_and_is_audited(
    web, db, pm, sponsor, sign_in
):
    rid = _submitted(web, pm, uses_ai=True)
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    body = {"outcome": "objections", "objections": [OBJECTION]}
    reviewer.post(f"{URL}/{rid}/ethics-review", json=body)
    answer = {"answer": "stands", "text": "The notice is in the contract already"}
    web.post(f"{URL}/{rid}/ethics-review/objections/o1/answer", json=answer)
    reviewer.post(f"{URL}/{rid}/ethics-review", json=body)

    short = sponsor.post(f"{URL}/{rid}/ethics-review/objections/o1/overrule", json={"reason": "ok"})
    assert short.status_code == 422
    # The project manager can't overrule.
    pm_try = web.post(
        f"{URL}/{rid}/ethics-review/objections/o1/overrule", json={"reason": OVERRULE}
    )
    assert pm_try.status_code == 403

    seat = sponsor.post(
        f"{URL}/{rid}/ethics-review/objections/o1/overrule", json={"reason": OVERRULE}
    ).json()
    assert seat["status"] == "clear"
    assert seat["reviews"][1]["objections"][0]["overrule_reason"] == OVERRULE
    # The overrule names the sponsor who made it (item 11.5).
    sponsor_name = db.scalar(select(User.display_name).where(User.role == "sponsor"))
    assert seat["reviews"][1]["objections"][0]["overrule_actor_name"] == sponsor_name
    db.expire_all()
    row = db.scalar(
        select(AuditDecision)
        .where(AuditDecision.agent == "ethics_review", AuditDecision.status == "ok")
        .order_by(AuditDecision.id.desc())
    )
    assert row.action_taken["action"] == "objection_overruled"
    assert row.action_taken["reason"] == OVERRULE
    assert row.actor_user_id is not None
    assert _decide(sponsor, rid).status_code == 200


def test_rows_are_append_only(web, db, pm, sign_in):
    rid = _submitted(web, pm, uses_ai=True)
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    reviewer.post(
        f"{URL}/{rid}/ethics-review", json={"outcome": "objections", "objections": [OBJECTION]}
    )
    web.post(
        f"{URL}/{rid}/ethics-review/objections/o1/answer",
        json={"answer": "changed", "text": "Done"},
    )
    db.expire_all()
    kinds = [r.kind for r in db.scalars(select(EthicsReview).order_by(EthicsReview.id))]
    assert kinds == ["review", "answer"]


# --- The fallback with the agent off, and the simulated reviewer


def _policy(enabled: bool = True):
    rules = policies.get_autonomy()
    switches = {**rules.enabled, ethics.AGENT: enabled}
    from dataclasses import replace
    from types import MappingProxyType

    return replace(rules, enabled=MappingProxyType(switches))


def _ethics_step(db, rid: int, policy, agent_mode: str = "enforce") -> orchestrator.NextStep:
    steps = orchestrator.subject_steps(db, policy, "request", rid, agent_mode=agent_mode)
    return next(s for s in steps if s.step == "ethics_review")


def test_with_the_agent_off_the_step_goes_to_the_sponsor_without_a_reviewer(web, db, pm):
    rid = _submitted(web, pm, uses_ai=True)
    step = _ethics_step(db, rid, _policy(enabled=False))
    assert (step.mode, step.waits_on) == ("person", "sponsor")
    assert "the sponsor reviews it in their place" in step.handoff


def test_with_the_agent_off_the_step_goes_to_the_ethics_reviewer(web, db, pm, sign_in):
    rid = _submitted(web, pm, uses_ai=True)
    _as(db, sign_in, "ethics_reviewer")
    step = _ethics_step(db, rid, _policy(enabled=False))
    assert (step.mode, step.waits_on) == ("person", "ethics_reviewer")


def test_with_the_agent_on_and_no_reviewer_the_simulated_reviewer_takes_it(web, db, pm):
    rid = _submitted(web, pm, uses_ai=True)
    step = _ethics_step(db, rid, _policy())
    assert (step.mode, step.waits_on, step.simulated) == ("agent", ethics.AGENT, True)


def test_a_real_reviewer_takes_the_seat_instead_of_the_simulated_one(web, db, pm, sign_in):
    rid = _submitted(web, pm, uses_ai=True)
    _as(db, sign_in, "ethics_reviewer")
    step = _ethics_step(db, rid, _policy())
    assert (step.mode, step.waits_on, step.simulated) == ("person", "ethics_reviewer", False)
    with pytest.raises(ethics.EthicsError):
        _run_simulated(db, rid, {"outcome": "no_objection", "objections": []})


class FakeClient:
    def __init__(self, reply: dict) -> None:
        self.reply = reply
        self.calls: list[dict] = []

    def create(self, request: dict) -> ClaudeReply:
        self.calls.append(request)
        return ClaudeReply(json.dumps(self.reply), 1000, 200, "end_turn")


def _run_simulated(db, rid: int, reply: dict):
    from app.agents import ethics_reviewer_agent
    from app.config import get_settings

    db.expire_all()
    row = db.get(ProjectRequest, rid)
    found = ethics.seat(db, "request", row)
    result = ethics_reviewer_agent.run(
        db, FakeClient(reply), found, row, settings=get_settings(), trigger="human"
    )
    db.commit()
    return result


def test_a_simulated_review_is_labelled_and_names_no_person(web, db, pm, sponsor):
    rid = _submitted(web, pm, uses_ai=True)
    result = _run_simulated(db, rid, {"outcome": "objections", "objections": [OBJECTION]})
    assert result.review.reviewer == SIMULATED
    assert result.review.actor_user_id is None
    audit = db.get(AuditDecision, result.audit_id)
    assert (audit.agent, audit.actor_user_id) == (ethics.AGENT, None)
    assert audit.action_taken["label"] == "Simulated ethics review"
    gate = sponsor.get(f"{URL}/{rid}/gate").json()["ethics_review"]
    assert (gate["simulated"], gate["label"]) == (True, "Simulated ethics review")
    review = gate["reviews"][0]
    assert (review["simulated"], review["label"], review["actor_user_id"]) == (
        True,
        "Simulated ethics review",
        None,
    )
    assert review["actor_name"] == "Simulated ethics reviewer"


def test_the_simulated_label_reaches_the_inbox_board_and_decision_log(
    web, db, pm, sponsor, sign_in, monkeypatch
):
    from app.config import get_settings

    rid = _submitted(web, pm, uses_ai=True)
    _run_simulated(db, rid, {"outcome": "objections", "objections": [OBJECTION]})
    settings = get_settings()
    monkeypatch.setattr(settings, "agent_mode", "enforce")
    monkeypatch.setattr(settings, "orchestrator_mode", "enforce")
    client = FakeClient({"outcome": "no_objection", "objections": []})
    with Session(engine) as session:
        orchestrator.run_pass(session, settings, client)
    assert client.calls == []  # the objections wait on the project manager, not the agent

    # Inbox: the project manager's item to answer the simulated reviewer's objection.
    items = web.get("/api/v1/inbox").json()["items"]
    found = [e for e in items if e["step"] == ethics.STEP and e["subject_id"] == rid]
    assert len(found) == 1
    assert (found[0]["simulated"], found[0]["label"]) == (True, "Simulated ethics review")
    assert "Simulated ethics review" in found[0]["reason"]

    # Board: the request's card says what it waits on is the simulated review's objection.
    columns = sponsor.get("/api/v1/board").json()["columns"]
    cards = [c for column in columns for c in column["cards"]]
    card = next(c for c in cards if c["kind"] == "request" and c["id"] == rid)
    waiting = [w for w in card["waiting"] if w["step"] == ethics.STEP]
    assert len(waiting) == 1
    assert waiting[0]["simulated"] is True
    assert "Simulated ethics review" in waiting[0]["text"]

    # Decision log: the review's actor is the simulated reviewer, never a person.
    auditor = _as(db, sign_in, "auditor")[0]
    logged = auditor.get("/api/v1/decisions", params={"kind": "ethics_review"}).json()["items"]
    assert [(d["actor"], d["actor_kind"]) for d in logged] == [
        ("Simulated ethics review", "simulated")
    ]


def test_the_review_cap_holds_one_review_and_one_re_review(web, db, pm):
    rid = _submitted(web, pm, uses_ai=True)
    _run_simulated(db, rid, {"outcome": "objections", "objections": [OBJECTION]})
    web.post(
        f"{URL}/{rid}/ethics-review/objections/o1/answer",
        json={"answer": "changed", "text": "A notice now goes out"},
    )
    _run_simulated(db, rid, {"outcome": "objections", "objections": [OBJECTION]})
    with pytest.raises(ethics.EthicsError) as caught:
        _run_simulated(db, rid, {"outcome": "no_objection", "objections": []})
    assert caught.value.refusal == "not_waiting_for_review"
    db.expire_all()
    assert len(list(db.scalars(select(EthicsReview).where(EthicsReview.kind == "review")))) == 2


def test_the_cap_counts_the_reviews_of_the_round(web, db, pm):
    rid = _submitted(web, pm, uses_ai=True)
    found = _seat(db, rid)
    for number in (1, 2):
        db.add(
            EthicsReview(
                gate_id="approval",
                subject_type="request",
                subject_id=rid,
                kind="review",
                inputs_hash=found.inputs_hash,
                pass_number=number,
                reviewer=SIMULATED,
                outcome="objections",
                objections=[{"key": "o1", **OBJECTION}],
            )
        )
    db.commit()
    found = _seat(db, rid)
    found.status = ethics.RE_REVIEW  # as if every objection were answered
    with pytest.raises(ethics.EthicsError) as caught:
        ethics.check_can_review(found)
    assert caught.value.refusal == "review_cap"


def test_the_orchestrator_runs_the_simulated_review_once(web, db, pm, monkeypatch):
    from app.config import get_settings

    rid = _submitted(web, pm, uses_ai=True)
    settings = get_settings()
    monkeypatch.setattr(settings, "agent_mode", "enforce")
    monkeypatch.setattr(settings, "orchestrator_mode", "enforce")
    client = FakeClient({"outcome": "no_objection", "objections": []})
    for _ in range(2):
        with Session(engine) as session:
            orchestrator.run_pass(session, settings, client)
    assert len(client.calls) == 1
    db.expire_all()
    assert _seat(db, rid).status == ethics.CLEAR


def test_sponsor_reviews_in_place_when_the_agent_cant_act(web, db, pm, sponsor):
    rid = _submitted(web, pm, uses_ai=True)
    seat = sponsor.post(f"{URL}/{rid}/ethics-review", json={"outcome": "no_objection"}).json()
    review = seat["reviews"][0]
    assert review["reviewer"] == "sponsor"
    assert review["label"] == ethics.SPONSOR_LABEL
    # The seat is clear; the gate's own decision is still the sponsor's (R1).
    assert _decide(sponsor, rid).status_code == 200


def test_refusals_are_audited(web, db, pm):
    rid = _submitted(web, pm, uses_ai=True)
    response = web.post(
        f"{URL}/{rid}/ethics-review/objections/o1/answer",
        json={"answer": "changed", "text": "x"},
    )
    assert response.status_code == 409
    db.expire_all()
    row = db.scalar(select(AuditDecision).where(AuditDecision.status == "rejected"))
    assert row.action_taken["refusal"] == "not_waiting_for_answers"


def _enforce(monkeypatch):
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "agent_mode", "enforce")
    monkeypatch.setattr(settings, "orchestrator_mode", "enforce")
    return settings


def _open_ethics_items(db) -> list[InboxItem]:
    db.expire_all()
    stmt = select(InboxItem).where(InboxItem.step == ethics.STEP, InboxItem.status == "open")
    return list(db.scalars(stmt.order_by(InboxItem.id)))


def _objection_facts(entry: dict) -> list[str]:
    return [f["key"] for f in entry["facts"] if f["key"].startswith("objection_")]


def test_each_objection_is_its_own_inbox_item_and_closes_when_answered(web, db, pm, monkeypatch):
    rid = _submitted(web, pm, uses_ai=True)
    second = {"point": "Errors fall hardest on one group", "change": "Test the errors by group"}
    _run_simulated(db, rid, {"outcome": "objections", "objections": [OBJECTION, second]})
    settings = _enforce(monkeypatch)
    client = FakeClient({"outcome": "no_objection", "objections": []})

    def run_pass():
        with Session(engine) as session:
            orchestrator.run_pass(session, settings, client)

    run_pass()
    run_pass()  # each item is opened once
    review_id = _seat(db, rid).latest.id
    key = f"ethics_review:request:{rid}:{review_id}"
    items = _open_ethics_items(db)
    assert [i.open_key for i in items] == [f"{key}:o1", f"{key}:o2"]
    assert {i.who for i in items} == {"project_manager"}
    entries = [e for e in web.get("/api/v1/inbox").json()["items"] if e["step"] == ethics.STEP]
    assert [_objection_facts(e) for e in entries] == [["objection_o1"], ["objection_o2"]]
    for entry in entries:
        assert (entry["simulated"], entry["label"]) == (True, "Simulated ethics review")
        assert "Simulated ethics review" in entry["reason"]

    # Answering one objection closes its item only.
    answer = {"answer": "changed", "text": "A notice now goes to everyone scored"}
    response = web.post(f"{URL}/{rid}/ethics-review/objections/o1/answer", json=answer)
    assert response.status_code == 200, response.text
    run_pass()
    assert [i.open_key for i in _open_ethics_items(db)] == [f"{key}:o2"]
    closed = db.get(InboxItem, items[0].id)
    assert (closed.status, closed.closed_reason) == ("done", orchestrator.NO_LONGER_NEEDED)
    entries = [e for e in web.get("/api/v1/inbox").json()["items"] if e["step"] == ethics.STEP]
    assert [_objection_facts(e) for e in entries] == [["objection_o2"]]
    assert entries[0]["label"] == "Simulated ethics review"
    assert client.calls == []  # the objections wait on the project manager, not the agent


# --- The go-ahead gate, a review's inputs, and the project's own sponsor


def _ai_project(web, db, pm, sponsor_user: User) -> int:
    """A project ready for the go-ahead gate, made from an AI request (approach yellow, so the
    seat applies), with `sponsor_user` as its sponsor."""
    pid = _ready_project(db, pm)
    _from_request(web, db, pm, pid, uses_ai=True)
    # A plain UPDATE, so the project's version (which the gate's decision names) stays 1.
    db.execute(update(Project).where(Project.id == pid).values(sponsor_user_id=sponsor_user.id))
    db.commit()
    return pid


def _project_seat(db, pid: int) -> ethics.Seat:
    db.expire_all()
    return ethics.seat(db, "project", db.get(Project, pid), ALL)


def _unmet(response) -> dict[str, str]:
    assert response.status_code == 409, response.text
    return {c["id"]: c["detail"] for c in response.json()["detail"]["unmet"]}


def _last_ethics_audit(db, status: str) -> AuditDecision:
    db.expire_all()
    stmt = select(AuditDecision).where(
        AuditDecision.agent == "ethics_review", AuditDecision.status == status
    )
    return db.scalar(stmt.order_by(AuditDecision.id.desc()).limit(1))


def test_the_go_ahead_gate_refuses_until_its_sponsor_overrules(web, db, pm, sign_in):
    sponsor, sponsor_user = _as(db, sign_in, "sponsor")
    other, other_user = _as(db, sign_in, "sponsor", "other.sponsor@pmo.example")
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    pid = _ai_project(web, db, pm, sponsor_user)
    seat_url = f"{PROJECTS}/{pid}/ethics-review"

    # The review is missing: a 409 naming the seat, with the reason.
    unmet = _unmet(_go_ahead(sponsor, pid))
    assert set(unmet) == {"ethics_review"}
    assert "the go-ahead gate needs an ethics review first" in unmet["ethics_review"]

    # An objection is open: still a 409.
    body = {"outcome": "objections", "objections": [OBJECTION]}
    assert reviewer.post(seat_url, json=body).status_code == 200
    unmet = _unmet(_go_ahead(sponsor, pid))
    assert set(unmet) == {"ethics_review"}
    assert "waiting for the project manager's answer" in unmet["ethics_review"]

    answer = {"answer": "stands", "text": "The notice is in the contract already"}
    assert web.post(f"{seat_url}/objections/o1/answer", json=answer).status_code == 200
    assert reviewer.post(seat_url, json=body).json()["status"] == "with_sponsor"
    unmet = _unmet(_go_ahead(sponsor, pid))
    assert set(unmet) == {"ethics_review"}
    assert "still open after the re-review" in unmet["ethics_review"]

    # A sponsor who isn't this project's may not overrule: refused, audited, nothing changed.
    overrule_url = f"{seat_url}/objections/o1/overrule"
    assert other.post(overrule_url, json={"reason": OVERRULE}).status_code == 403
    refused = _last_ethics_audit(db, "rejected")
    assert refused.action_taken["refusal"] == "not_the_sponsor"
    assert refused.actor_user_id == other_user.id
    assert _project_seat(db, pid).status == ethics.WITH_SPONSOR

    # The project's own sponsor overrules with a reason: audited, and the gate passes.
    response = sponsor.post(overrule_url, json={"reason": OVERRULE})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "clear"
    row = _last_ethics_audit(db, "ok")
    assert row.action_taken["action"] == "objection_overruled"
    assert row.action_taken["reason"] == OVERRULE
    assert row.actor_user_id == sponsor_user.id
    assert _go_ahead(sponsor, pid).status_code == 200


def test_only_the_projects_sponsor_reviews_in_the_reviewers_place(web, db, pm, sign_in):
    sponsor, sponsor_user = _as(db, sign_in, "sponsor")
    other, other_user = _as(db, sign_in, "sponsor", "other.sponsor@pmo.example")
    pid = _ai_project(web, db, pm, sponsor_user)
    seat_url = f"{PROJECTS}/{pid}/ethics-review"

    assert other.post(seat_url, json={"outcome": "no_objection"}).status_code == 403
    refused = _last_ethics_audit(db, "rejected")
    assert refused.action_taken["refusal"] == "not_the_sponsor"
    assert refused.actor_user_id == other_user.id
    assert _project_seat(db, pid).status == ethics.MISSING

    seat = sponsor.post(seat_url, json={"outcome": "no_objection"}).json()
    assert (seat["status"], seat["reviews"][0]["reviewer"]) == ("clear", "sponsor")


def test_a_change_of_inputs_after_a_clear_round_starts_a_new_round(web, db, pm, sign_in):
    sponsor, sponsor_user = _as(db, sign_in, "sponsor")
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    pid = _ai_project(web, db, pm, sponsor_user)
    seat_url = f"{PROJECTS}/{pid}/ethics-review"
    assert reviewer.post(seat_url, json={"outcome": "no_objection"}).json()["status"] == "clear"
    gate = sponsor.get(f"{PROJECTS}/{pid}/gate").json()
    assert {c["id"]: c["met"] for c in gate["criteria"]}["ethics_review"] is True

    # The risks change after the round ended: a new round is due, and the gate refuses.
    _add_risk(db, pid, title="Unfair scoring", needs_judgement=True)
    found = _project_seat(db, pid)
    assert (found.status, found.reviews, len(found.history)) == (ethics.MISSING, [], 1)
    unmet = _unmet(_go_ahead(sponsor, pid))
    assert "needs a fresh ethics review" in unmet["ethics_review"]

    # A fresh review is due, with its own one re-review.
    body = {"outcome": "objections", "objections": [OBJECTION]}
    seat = reviewer.post(seat_url, json=body).json()
    assert seat["status"] == "waiting_answers"
    assert [r["pass_number"] for r in seat["reviews"]] == [1, 1]
    answer = {"answer": "stands", "text": "The notice is in the contract already"}
    assert web.post(f"{seat_url}/objections/o1/answer", json=answer).status_code == 200
    assert reviewer.post(seat_url, json=body).json()["status"] == "with_sponsor"


def _inputs_on_main(db, project: Project) -> dict:
    """A review's inputs read the way they were before the snapshot (item 9.7): the plan's
    milestone and deliverable names read with a query each, in id order."""
    data = ethics.inputs(db, "project", project)
    plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == project.id))
    milestones = db.scalars(
        select(PlanMilestone.name)
        .where(PlanMilestone.plan_id == plan.id)
        .order_by(PlanMilestone.id)
    )
    deliverables = db.scalars(
        select(PlanDeliverable.name)
        .where(PlanDeliverable.plan_id == plan.id)
        .order_by(PlanDeliverable.id)
    )
    data["plan"]["milestones"] = sorted(milestones)
    data["plan"]["deliverables"] = sorted(deliverables)
    return data


def test_a_clear_seat_stays_clear_when_milestone_dates_run_against_their_ids(web, db, pm, sign_in):
    """Item 9.7: the snapshot reads milestones in date order; the review's inputs (and so its
    hash) are what they were, on the single-subject path, the board's and the gate."""
    sponsor, sponsor_user = _as(db, sign_in, "sponsor")
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    pid = _ai_project(web, db, pm, sponsor_user)
    plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == pid))
    # Added after "Pilot live" (1 March 2027), so the ids run against the dates.
    for name, day in (("Kick-off", date(2026, 12, 15)), ("Data loaded", date(2027, 1, 20))):
        db.add(PlanMilestone(plan_id=plan.id, name=name, target_date=day, owner_user_id=pm.id))
    db.commit()
    seat_url = f"{PROJECTS}/{pid}/ethics-review"
    assert reviewer.post(seat_url, json={"outcome": "no_objection"}).json()["status"] == "clear"

    project = db.get(Project, pid)
    by_date = [m.id for m in Snapshot(db, projects=[project]).milestones(plan.id)]
    assert by_date != sorted(by_date)
    expected = ethics.inputs_hash(_inputs_on_main(db, project))
    # The single-subject path.
    found = _project_seat(db, pid)
    assert (found.status, found.inputs_hash) == (ethics.CLEAR, expected)
    # The board's path: one snapshot of every project.
    db.expire_all()
    projects = list(db.scalars(select(Project).order_by(Project.id)))
    snap = Snapshot(db, projects=projects)
    found = ethics.seat(snap, "project", db.get(Project, pid), ALL)
    assert (found.status, found.inputs_hash) == (ethics.CLEAR, expected)
    # The board itself: no ethics review waiting, and the card is at the go-ahead gate.
    shown = sponsor.get("/api/v1/board").json()
    cards = [c for column in shown["columns"] for c in column["cards"]]
    [card] = [c for c in cards if c["key"] == f"project-{pid}"]
    assert ethics.STEP not in [w["step"] for w in card["waiting"]]
    assert card["column"] == "go_ahead_gate"
    assert _go_ahead(sponsor, pid).status_code == 200


def _change_inputs(db, rid: int, problem: str) -> None:
    """The project manager's change made: the request's problem is rewritten."""
    db.expire_all()
    db.get(ProjectRequest, rid).problem = problem
    db.commit()


def _decide_now(client: TestClient, db, rid: int):
    """A pass at the request's gate, naming the version it has now (each edit bumps it)."""
    db.expire_all()
    return _decide(client, rid, version=db.get(ProjectRequest, rid).version)


def test_the_round_survives_the_project_managers_change(web, db, pm, sponsor):
    rid = _submitted(web, pm, uses_ai=True)
    _run_simulated(db, rid, {"outcome": "objections", "objections": [OBJECTION]})
    before = _seat(db, rid).inputs_hash

    # The project manager answers "change made", and makes the change: the inputs change.
    answer = {"answer": "changed", "text": "A notice now goes to everyone scored"}
    response = web.post(f"{URL}/{rid}/ethics-review/objections/o1/answer", json=answer)
    assert response.status_code == 200, response.text
    _change_inputs(db, rid, "Scored people now get a notice explaining the score")
    found = _seat(db, rid)
    assert found.inputs_hash != before
    # The round holds: the re-review is due, not a fresh first review.
    assert (found.status, found.next_pass) == (ethics.RE_REVIEW, 2)

    # The re-review reads the current inputs and objects again on the same point.
    result = _run_simulated(db, rid, {"outcome": "objections", "objections": [OBJECTION]})
    assert (result.review.pass_number, result.review.inputs_hash) == (2, found.inputs_hash)
    found = _seat(db, rid)
    assert found.status == ethics.WITH_SPONSOR
    assert [o["point"] for o in found.open_objections()] == [OBJECTION["point"]]
    unmet = _unmet(_decide_now(sponsor, db, rid))
    assert set(unmet) == {"ethics_review"}
    assert "still open after the re-review, with the sponsor" in unmet["ethics_review"]

    # Still the same round: further changes don't restart it, and no third review is allowed.
    _change_inputs(db, rid, "Scored people get a notice and can ask for a person to look")
    assert _seat(db, rid).status == ethics.WITH_SPONSOR
    with pytest.raises(ethics.EthicsError) as caught:
        _run_simulated(db, rid, {"outcome": "no_objection", "objections": []})
    assert caught.value.refusal == "not_waiting_for_review"

    # The sponsor decides: the round has ended, and the gate's seat is clear.
    overrule = {"reason": OVERRULE}
    response = sponsor.post(f"{URL}/{rid}/ethics-review/objections/o1/overrule", json=overrule)
    assert response.json()["status"] == "clear"

    # Only now does a later change of inputs start a new round.
    _change_inputs(db, rid, "Scored people get a notice, a person to ask, and an appeal")
    found = _seat(db, rid)
    assert (found.status, found.reviews, len(found.history)) == (ethics.MISSING, [], 2)
    result = _run_simulated(db, rid, {"outcome": "no_objection", "objections": []})
    assert result.review.pass_number == 1
    assert _seat(db, rid).status == ethics.CLEAR


def _open_round(db, rid: int) -> None:
    _run_simulated(db, rid, {"outcome": "objections", "objections": [OBJECTION]})
    assert _seat(db, rid).status == ethics.WAITING_ANSWERS


def test_readiness_back_to_green_removes_the_seat(web, db, pm, sponsor):
    rid = _submitted(web, pm, uses_ai=True)  # approach is yellow
    _open_round(db, rid)
    db.expire_all()
    readiness_of(db, rid).approach_rating = "green"
    db.commit()
    found = _seat(db, rid)
    assert (found.applies, found.triggers, len(found.history)) == (False, [], 1)
    assert sponsor.get(f"{URL}/{rid}/gate").json()["ethics_review"] is None
    assert _decide_now(sponsor, db, rid).status_code == 200


def test_the_flag_unset_by_the_sponsor_removes_the_seat(web, db, pm, sponsor):
    rid = _create_green(web, db, pm)
    assert web.put(f"{URL}/{rid}/high-impact", json={"high_impact": True}).status_code == 200
    assert _seat(db, rid).status == ethics.MISSING  # no round open yet
    assert sponsor.put(f"{URL}/{rid}/high-impact", json={"high_impact": False}).status_code == 200
    assert _seat(db, rid).applies is False
    assert _decide_now(sponsor, db, rid).status_code == 200


# --- The flag can't switch off a review, and only the requester's side acts on a request


def test_a_project_manager_clearing_the_flag_is_refused(web, db, pm, sponsor):
    rid = _create_green(web, db, pm)
    assert web.put(f"{URL}/{rid}/high-impact", json={"high_impact": True}).status_code == 200
    response = web.put(f"{URL}/{rid}/high-impact", json={"high_impact": False})
    assert response.status_code == 403
    assert response.json()["detail"] == "only the sponsor clears the high-impact flag"
    refused = _last_ethics_audit(db, "rejected")
    assert refused.action_taken["refusal"] == "not_the_sponsor"
    assert refused.actor_user_id == pm.id
    assert db.get(ProjectRequest, rid).high_impact is True


def test_a_projects_flag_is_cleared_only_by_its_own_sponsor(web, db, pm, sign_in):
    sponsor, sponsor_user = _as(db, sign_in, "sponsor")
    other, _ = _as(db, sign_in, "sponsor", "other.sponsor@pmo.example")
    rid = _create_green(web, db, pm)
    project = _project(db, rid, sponsor_user_id=sponsor_user.id, pm_user_id=pm.id)
    url = f"{PROJECTS}/{project.id}/high-impact"
    assert web.put(url, json={"high_impact": True}).status_code == 200  # the PM may set it
    assert web.put(url, json={"high_impact": False}).status_code == 403
    assert other.put(url, json={"high_impact": False}).status_code == 403
    assert _last_ethics_audit(db, "rejected").action_taken["refusal"] == "not_the_sponsor"
    assert sponsor.put(url, json={"high_impact": False}).status_code == 200


def test_a_requests_flag_is_cleared_only_by_the_sponsor_it_names(web, db, pm, sign_in):
    """Item 9.6: a request naming a sponsor has its flag cleared by that sponsor only, and the
    set and the clear are both in the decision log."""
    named, named_user = _as(db, sign_in, "sponsor")
    other, other_user = _as(db, sign_in, "sponsor", "other.sponsor@pmo.example")
    auditor, _ = _as(db, sign_in, "auditor")
    rid = _create_green(web, db, pm)
    db.execute(
        update(ProjectRequest).where(ProjectRequest.id == rid).values(sponsor_user_id=named_user.id)
    )
    db.commit()
    url = f"{URL}/{rid}/high-impact"
    assert web.put(url, json={"high_impact": True}).status_code == 200
    response = other.put(url, json={"high_impact": False})
    assert response.status_code == 403
    assert response.json()["detail"] == "only this request's sponsor clears the high-impact flag"
    refused = _last_ethics_audit(db, "rejected")
    assert refused.action_taken["refusal"] == "not_the_sponsor"
    assert refused.actor_user_id == other_user.id
    assert db.get(ProjectRequest, rid).high_impact is True
    assert named.put(url, json={"high_impact": False}).status_code == 200
    db.expire_all()
    assert db.get(ProjectRequest, rid).high_impact is False

    log = auditor.get("/api/v1/decisions", params={"kind": "high_impact_flag"}).json()["items"]
    assert [(d["summary"], d["outcome"], d["actor"], d["request_id"]) for d in log] == [
        ("Cleared the high-impact flag before the approval gate", "cleared", "Sponsor", rid),
        (
            "Flagged the work high-impact before the approval gate",
            "flagged",
            "Project Manager",
            rid,
        ),
    ]
    cleared = auditor.get("/api/v1/decisions", params={"outcome": "cleared"}).json()["items"]
    assert [d["kind"] for d in cleared] == ["high_impact_flag"]


def test_any_sponsor_clears_the_flag_on_a_request_naming_none(web, db, pm, sign_in):
    _as(db, sign_in, "sponsor")
    other, _ = _as(db, sign_in, "sponsor", "other.sponsor@pmo.example")
    rid = _create_green(web, db, pm)
    assert db.get(ProjectRequest, rid).sponsor_user_id is None
    url = f"{URL}/{rid}/high-impact"
    assert web.put(url, json={"high_impact": True}).status_code == 200
    assert other.put(url, json={"high_impact": False}).status_code == 200


@pytest.mark.parametrize("left", ["deactivated", "no_longer_a_sponsor"])
def test_any_sponsor_clears_the_flag_once_the_named_sponsor_has_left(web, db, pm, sign_in, left):
    """Item 9.6: the named sponsor counts only while still an active sponsor; otherwise any
    sponsor clears the flag, so a request is never left with nobody able to."""
    _, named_user = _as(db, sign_in, "sponsor")
    other, _ = _as(db, sign_in, "sponsor", "other.sponsor@pmo.example")
    rid = _create_green(web, db, pm)
    db.execute(
        update(ProjectRequest).where(ProjectRequest.id == rid).values(sponsor_user_id=named_user.id)
    )
    db.commit()
    url = f"{URL}/{rid}/high-impact"
    assert web.put(url, json={"high_impact": True}).status_code == 200
    assert web.get(f"{URL}/{rid}").json()["sponsor_active"] is True
    if left == "deactivated":
        named_user.is_active = False
    else:
        named_user.role = Role.PROJECT_MANAGER
    db.commit()
    assert web.get(f"{URL}/{rid}").json()["sponsor_active"] is False
    assert other.put(url, json={"high_impact": False}).status_code == 200
    db.expire_all()
    assert db.get(ProjectRequest, rid).high_impact is False


def test_nobody_clears_the_flag_while_a_round_is_open(web, db, pm, sponsor):
    rid = _create_green(web, db, pm)
    assert web.put(f"{URL}/{rid}/high-impact", json={"high_impact": True}).status_code == 200
    _open_round(db, rid)
    response = sponsor.put(f"{URL}/{rid}/high-impact", json={"high_impact": False})
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "can't be cleared while an ethics review round is open" in detail
    assert "waiting for the project manager's answer" in detail
    refused = _last_ethics_audit(db, "rejected")
    assert refused.action_taken["refusal"] == "round_open"
    db.expire_all()
    assert db.get(ProjectRequest, rid).high_impact is True
    assert _seat(db, rid).status == ethics.WAITING_ANSWERS

    # The re-review due and the objection with the sponsor are still an open round.
    answer = {"answer": "stands", "text": "The notice is in the contract already"}
    response = web.post(f"{URL}/{rid}/ethics-review/objections/o1/answer", json=answer)
    assert response.status_code == 200, response.text
    assert _seat(db, rid).status == ethics.RE_REVIEW
    assert sponsor.put(f"{URL}/{rid}/high-impact", json={"high_impact": False}).status_code == 409
    _run_simulated(db, rid, {"outcome": "objections", "objections": [OBJECTION]})
    assert _seat(db, rid).status == ethics.WITH_SPONSOR
    assert sponsor.put(f"{URL}/{rid}/high-impact", json={"high_impact": False}).status_code == 409


def test_only_the_requester_sets_the_flag_on_a_request(web, db, pm, sign_in):
    other, other_user = _as(db, sign_in, "project_manager", "other.pm@pmo.example")
    rid = _create_green(web, db, pm)
    response = other.put(f"{URL}/{rid}/high-impact", json={"high_impact": True})
    assert response.status_code == 403
    refused = _last_ethics_audit(db, "rejected")
    assert refused.action_taken["refusal"] == "not_the_requester"
    assert refused.actor_user_id == other_user.id
    db.expire_all()
    assert db.get(ProjectRequest, rid).high_impact is False
    assert web.put(f"{URL}/{rid}/high-impact", json={"high_impact": True}).status_code == 200


def test_only_the_requester_answers_an_objection_on_a_request(web, db, pm, sign_in):
    other, other_user = _as(db, sign_in, "project_manager", "other.pm@pmo.example")
    rid = _submitted(web, pm, uses_ai=True)
    _open_round(db, rid)
    answer = {"answer": "changed", "text": "A notice now goes to everyone scored"}
    url = f"{URL}/{rid}/ethics-review/objections/o1/answer"
    assert other.post(url, json=answer).status_code == 403
    refused = _last_ethics_audit(db, "rejected")
    assert refused.action_taken["refusal"] == "not_the_requester"
    assert refused.actor_user_id == other_user.id
    assert _seat(db, rid).status == ethics.WAITING_ANSWERS
    assert web.post(url, json=answer).status_code == 200
    assert _seat(db, rid).status == ethics.RE_REVIEW


def test_two_simulated_objections_group_on_the_board_and_keep_the_label(
    web, db, pm, sponsor, monkeypatch
):
    rid = _submitted(web, pm, uses_ai=True)
    second = {"point": "Errors fall hardest on one group", "change": "Test the errors by group"}
    _run_simulated(db, rid, {"outcome": "objections", "objections": [OBJECTION, second]})
    settings = _enforce(monkeypatch)
    with Session(engine) as session:
        orchestrator.run_pass(session, settings, FakeClient({"outcome": "no_objection"}))

    columns = sponsor.get("/api/v1/board").json()["columns"]
    cards = [c for column in columns for c in column["cards"]]
    card = next(c for c in cards if c["kind"] == "request" and c["id"] == rid)
    waiting = [w for w in card["waiting"] if w["step"] == ethics.STEP]
    assert len(waiting) == 1
    line = waiting[0]
    assert (line["count"], line["simulated"]) == (2, True)
    assert line["text"] == (
        "Waiting on the project manager: 2 ethics reviews (Simulated ethics review)"
    )
    assert "Simulated client" not in line["text"]


def test_a_grouped_agent_line_names_its_own_simulated_actor():
    from app import board

    lines = [
        board.Waiting(
            step=ethics.STEP,
            subject_type="request",
            subject_id=n,
            subject_ids=(n,),
            holder=board.AGENT_HOLDER,
            who=ethics.AGENT,
            text=f"{ethics.SIMULATED_LABEL} in progress",
            simulated=True,
        )
        for n in (1, 2)
    ]
    found = board.grouped(lines)
    assert len(found) == 1 and found[0].simulated is True
    assert found[0].text.startswith(ethics.SIMULATED_LABEL)
    assert "Simulated client" not in found[0].text


def test_the_risk_closed_removes_the_seat(web, db, pm, sign_in):
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    rid = _create_green(web, db, pm)
    project = _project(db, rid)
    risk = _add_risk(db, project.id, title="Unfair scoring", needs_judgement=True)
    body = {"outcome": "objections", "objections": [OBJECTION]}
    assert reviewer.post(f"{PROJECTS}/{project.id}/ethics-review", json=body).status_code == 200
    assert _project_seat(db, project.id).status == ethics.WAITING_ANSWERS
    db.get(Risk, risk.id).status = "closed"
    db.commit()
    found = _project_seat(db, project.id)
    assert (found.applies, len(found.history)) == (False, 1)
    assert ethics.criterion(found) is None


def test_effective_autonomy_switch_reaches_the_seat(web, db, pm):
    """The Agents page's switch is applied before deciding who takes the step."""
    rules = effective_autonomy(db, policies.get_autonomy())
    assert ethics.simulated_can_act(
        rules, SimpleNamespace(agent_mode="enforce", orchestrator_mode="enforce")
    )
    assert not ethics.simulated_can_act(
        rules, SimpleNamespace(agent_mode="enforce", orchestrator_mode="off")
    )


# --- One-step approval past open objections, a reason each (item 11.6)

SECOND = {"point": "Scores are kept longer than needed", "change": "Delete them after a year"}
OTHER_OVERRULE = "Retention follows the client's records schedule"


def _with_sponsor(reviewer: TestClient, pm_client: TestClient, seat_url: str) -> None:
    """Two objections, both answered as standing, both kept by the re-review."""
    body = {"outcome": "objections", "objections": [OBJECTION, SECOND]}
    assert reviewer.post(seat_url, json=body).status_code == 200
    answer = {"answer": "stands", "text": "The notice is in the contract already"}
    for key in ("o1", "o2"):
        response = pm_client.post(f"{seat_url}/objections/{key}/answer", json=answer)
        assert response.status_code == 200, response.text
    assert reviewer.post(seat_url, json=body).json()["status"] == "with_sponsor"


def _overrules(**reasons: str) -> list[dict[str, str]]:
    return [{"key": key, "reason": reason} for key, reason in reasons.items()]


BOTH = _overrules(o1=OVERRULE, o2=OTHER_OVERRULE)


def _counts(db, subject_type: str, subject_id: int) -> tuple[int, int, int, int]:
    """Overrule rows, overrule audit rows, gate decisions and gate refusals of the subject."""
    db.expire_all()
    overrules = db.scalars(
        select(EthicsReview).where(
            EthicsReview.kind == "overrule",
            EthicsReview.subject_type == subject_type,
            EthicsReview.subject_id == subject_id,
        )
    ).all()
    audits = db.scalars(
        select(AuditDecision).where(AuditDecision.subject_id == str(subject_id))
    ).all()
    overruled = [
        a
        for a in audits
        if a.subject_type == subject_type and a.action_taken.get("action") == "objection_overruled"
    ]
    gate_subject = "project_request" if subject_type == "request" else subject_type
    gate = [a for a in audits if a.agent == "gate" and a.subject_type == gate_subject]
    decided = [a for a in gate if a.status == "ok"]
    refused = [a for a in gate if a.status == "rejected"]
    return len(overrules), len(overruled), len(decided), len(refused)


def _last_gate_refusal(db, subject_id: int, subject_type: str = "project_request") -> AuditDecision:
    db.expire_all()
    stmt = select(AuditDecision).where(
        AuditDecision.agent == "gate",
        AuditDecision.subject_type == subject_type,
        AuditDecision.status == "rejected",
        AuditDecision.subject_id == str(subject_id),
    )
    return db.scalar(stmt.order_by(AuditDecision.id.desc()).limit(1))


@pytest.fixture
def request_with_sponsor(web, db, pm, sponsor, sign_in) -> int:
    rid = _submitted(web, pm, uses_ai=True)
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    _with_sponsor(reviewer, web, f"{URL}/{rid}/ethics-review")
    return rid


def test_a_pass_with_a_reason_per_objection_overrules_them_and_passes(
    web, db, sponsor, request_with_sponsor
):
    rid = request_with_sponsor
    response = _decide(sponsor, rid, overrules=BOTH)
    assert response.status_code == 200, response.text
    assert _counts(db, "request", rid) == (2, 2, 1, 0)
    # Each overrule is its own row and audit row, in order, before the decision's.
    rows = db.scalars(
        select(AuditDecision)
        .where(
            AuditDecision.subject_id == str(rid),
            AuditDecision.subject_type.in_(("request", "project_request")),
            AuditDecision.status == "ok",
        )
        .order_by(AuditDecision.id)
    ).all()
    tail = [(r.action_taken["action"], r.action_taken.get("objection")) for r in rows[-3:]]
    assert tail == [
        ("objection_overruled", "o1"),
        ("objection_overruled", "o2"),
        ("gate_pass", None),
    ]
    assert rows[-3].action_taken["reason"] == OVERRULE
    assert _seat(db, rid).status == ethics.CLEAR
    seat = sponsor.get(f"{URL}/{rid}/ethics-review").json()
    reasons = [o["overrule_reason"] for o in seat["reviews"][1]["objections"]]
    assert reasons == [OVERRULE, OTHER_OVERRULE]


@pytest.mark.parametrize(
    ("overrules", "refusal", "named"),
    [
        (_overrules(o1=OVERRULE), "overrule_missing_objection", "o2"),
        (
            _overrules(o1=OVERRULE, o2=OTHER_OVERRULE, o9=OVERRULE),
            "overrule_unknown_objection",
            "o9",
        ),
        (_overrules(o1=OVERRULE, o2="too short"), "overrule_short_reason", "o2"),
        ([{"key": "o1", "reason": OVERRULE}, {"key": "o2"}], "overrule_short_reason", "o2"),
    ],
)
def test_a_pass_with_bad_overrules_is_refused_and_saves_only_the_refusal(
    web, db, sponsor, request_with_sponsor, overrules, refusal, named
):
    rid = request_with_sponsor
    response = _decide(sponsor, rid, overrules=overrules)
    assert response.status_code == 422, response.text
    assert named in response.json()["detail"]
    assert _counts(db, "request", rid) == (0, 0, 0, 1)
    assert _last_gate_refusal(db, rid).action_taken["refusal"] == refusal
    assert _seat(db, rid).status == ethics.WITH_SPONSOR
    assert _status(db, rid) == "submitted"


def test_overrules_on_a_return_are_a_422(web, db, sponsor, request_with_sponsor):
    rid = request_with_sponsor
    response = _decide(sponsor, rid, "return", overrules=BOTH)
    assert response.status_code == 422
    assert "o1" in response.text
    assert _counts(db, "request", rid) == (0, 0, 0, 0)


def test_overrules_while_the_seat_is_not_with_the_sponsor_are_a_422(web, db, pm, sponsor, sign_in):
    rid = _submitted(web, pm, uses_ai=True)
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    body = {"outcome": "objections", "objections": [OBJECTION]}
    reviewer.post(f"{URL}/{rid}/ethics-review", json=body)  # waiting for the PM's answers
    response = _decide(sponsor, rid, overrules=_overrules(o1=OVERRULE))
    assert response.status_code == 422
    assert "o1" in response.json()["detail"]
    assert _counts(db, "request", rid) == (0, 0, 0, 1)
    assert _last_gate_refusal(db, rid).action_taken["refusal"] == "overrule_not_with_sponsor"


def test_overrules_with_another_criterion_unmet_save_nothing(
    web, db, sponsor, request_with_sponsor
):
    rid = request_with_sponsor
    response = _decide(sponsor, rid, overrules=BOTH, criteria=[])  # person criteria unticked
    unmet = _unmet(response)
    assert "ethics_review" not in unmet and unmet
    assert _counts(db, "request", rid) == (0, 0, 0, 1)
    assert _last_gate_refusal(db, rid).action_taken["refusal"] == "unmet_criteria"
    assert _seat(db, rid).status == ethics.WITH_SPONSOR


def test_the_go_ahead_gate_takes_overrules_from_its_own_sponsor_only(web, db, pm, sign_in):
    sponsor, sponsor_user = _as(db, sign_in, "sponsor")
    other, other_user = _as(db, sign_in, "sponsor", "other.sponsor@pmo.example")
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    pid = _ai_project(web, db, pm, sponsor_user)
    _with_sponsor(reviewer, web, f"{PROJECTS}/{pid}/ethics-review")

    # Another sponsor: refused, only the refusal saved.
    response = _go_ahead(other, pid, overrules=BOTH)
    assert response.status_code == 403
    assert _counts(db, "project", pid) == (0, 0, 0, 1)
    refused = _last_gate_refusal(db, pid, "project")
    assert refused.action_taken["refusal"] == "overrule_not_the_sponsor"
    assert refused.actor_user_id == other_user.id

    # A short reason on the go-ahead gate is refused the same way.
    response = _go_ahead(sponsor, pid, overrules=_overrules(o1=OVERRULE, o2="short"))
    assert response.status_code == 422
    assert _counts(db, "project", pid) == (0, 0, 0, 2)

    response = _go_ahead(sponsor, pid, overrules=BOTH)
    assert response.status_code == 200, response.text
    assert _counts(db, "project", pid) == (2, 2, 1, 2)
    assert _project_seat(db, pid).status == ethics.CLEAR
    db.expire_all()
    assert db.get(Project, pid).stage == "delivery"


def test_an_objection_overruled_twice_is_a_422_and_saves_nothing(
    web, db, sponsor, request_with_sponsor
):
    rid = request_with_sponsor
    twice = _overrules(o1=OVERRULE, o2=OTHER_OVERRULE) + _overrules(o1=OTHER_OVERRULE)
    response = _decide(sponsor, rid, overrules=twice)
    assert response.status_code == 422
    assert "each objection may be overruled once" in response.text
    assert _counts(db, "request", rid) == (0, 0, 0, 0)
    assert _seat(db, rid).status == ethics.WITH_SPONSOR
    assert _status(db, rid) == "submitted"


def test_the_approval_gate_refuses_overrules_from_a_non_sponsor(
    web, db, sign_in, request_with_sponsor
):
    rid = request_with_sponsor
    reviewer, reviewer_user = _as(db, sign_in, "ethics_reviewer", "second.reviewer@pmo.example")
    response = _decide(reviewer, rid, overrules=BOTH)
    assert response.status_code == 403
    assert _counts(db, "request", rid) == (0, 0, 0, 1)
    refused = _last_gate_refusal(db, rid)
    assert refused.action_taken["refusal"] == "role_not_a_decider"
    assert refused.actor_user_id == reviewer_user.id
    assert _seat(db, rid).status == ethics.WITH_SPONSOR
    assert _status(db, rid) == "submitted"


def test_the_go_ahead_gate_refuses_overrules_from_a_sponsor_who_raised_the_request(
    web, db, pm, sign_in
):
    sponsor, sponsor_user = _as(db, sign_in, "sponsor")
    reviewer, _ = _as(db, sign_in, "ethics_reviewer")
    pid = _ai_project(web, db, pm, sponsor_user)
    _with_sponsor(reviewer, web, f"{PROJECTS}/{pid}/ethics-review")
    # The project's sponsor raised the request it came from (a plain UPDATE: versions stay).
    db.execute(
        update(ProjectRequest)
        .where(ProjectRequest.project_id == pid)
        .values(requested_by=sponsor_user.id)
    )
    db.commit()
    response = _go_ahead(sponsor, pid, overrules=BOTH)
    assert response.status_code == 403
    assert response.json()["detail"] == "you cannot review or overrule on a request you raised"
    assert _counts(db, "project", pid) == (0, 0, 0, 1)
    refused = _last_gate_refusal(db, pid, "project")
    assert refused.action_taken["refusal"] == "overrule_own_submission"
    assert _project_seat(db, pid).status == ethics.WITH_SPONSOR


@pytest.fixture
def refusal_watch(monkeypatch) -> dict:
    """What the session held when a gate refusal row was written: whether the transaction that
    locked the subject was still the one in progress, and whether a savepoint was open."""
    from app.api import gates

    seen: dict = {}
    locked = gates._locked
    record = gates._record_refused

    def watch_lock(subject, db, subject_id):
        found = locked(subject, db, subject_id)
        seen["locked_in"] = db.get_transaction()
        return found

    def watch_refusal(db, *args, **kwargs):
        seen["same_transaction"] = db.get_transaction() is seen.get("locked_in")
        seen["nested"] = db.in_nested_transaction()
        seen["overrules_seen"] = len(
            db.scalars(select(EthicsReview).where(EthicsReview.kind == "overrule")).all()
        )
        return record(db, *args, **kwargs)

    monkeypatch.setattr(gates, "_locked", watch_lock)
    monkeypatch.setattr(gates, "_record_refused", watch_refusal)
    return seen


def test_a_refused_pass_with_overrules_keeps_the_lock_and_only_the_refusal(
    web, db, sponsor, request_with_sponsor, refusal_watch
):
    """The overrules are rolled back to their savepoint, not with the whole transaction, so the
    subject stays locked while the refusal row is written."""
    rid = request_with_sponsor
    response = _decide(sponsor, rid, overrules=BOTH, criteria=[])  # person criteria unticked
    assert response.status_code == 409
    assert refusal_watch == {
        "locked_in": refusal_watch["locked_in"],
        "same_transaction": True,
        "nested": False,
        "overrules_seen": 0,
    }
    assert _counts(db, "request", rid) == (0, 0, 0, 1)
    assert _seat(db, rid).status == ethics.WITH_SPONSOR


def test_an_ordinary_refusal_without_overrules_is_unchanged(
    web, db, sponsor, request_with_sponsor, refusal_watch
):
    rid = request_with_sponsor
    response = _decide(sponsor, rid)  # the objections are still open: ethics_review unmet
    assert response.status_code == 409
    assert "ethics_review" in _unmet(response)
    assert (refusal_watch["same_transaction"], refusal_watch["nested"]) == (True, False)
    assert _counts(db, "request", rid) == (0, 0, 0, 1)
    assert _last_gate_refusal(db, rid).action_taken["refusal"] == "unmet_criteria"
    assert _seat(db, rid).status == ethics.WITH_SPONSOR
