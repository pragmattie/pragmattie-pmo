"""The ethics reviewer seat (item 8.4): when it applies, the gate's 409 while it isn't clear, a real
reviewer taking the seat, objections, the one re-review, the sponsor's overrule, the fallback
when the agent is off, and the review cap."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_gates import _decide, _submitted
from test_intake import add_readiness

from app import ethics, orchestrator
from app import policy as policies
from app.agent_registry import effective_autonomy
from app.agents.risk_agent import ClaudeReply
from app.db import engine
from app.main import app
from app.models import AuditDecision, Base, EthicsReview, Project, ProjectRequest, Risk, User
from app.models.ethics import SIMULATED
from app.policy import EthicsReviewRule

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
    response = sponsor.put(f"{URL}/{rid}/high-impact", json={"high_impact": True})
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


def test_the_cap_counts_reviews_of_the_same_inputs(web, db, pm):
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


def test_effective_autonomy_switch_reaches_the_seat(web, db, pm):
    """The Agents page's switch is applied before deciding who takes the step."""
    rules = effective_autonomy(db, policies.get_autonomy())
    assert ethics.simulated_can_act(
        rules, SimpleNamespace(agent_mode="enforce", orchestrator_mode="enforce")
    )
    assert not ethics.simulated_can_act(
        rules, SimpleNamespace(agent_mode="enforce", orchestrator_mode="off")
    )
