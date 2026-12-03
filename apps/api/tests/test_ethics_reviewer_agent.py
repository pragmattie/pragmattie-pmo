"""The simulated ethics reviewer (item 8.4): its strict schema, the checks code makes on its
output, and a dry run that calls nothing. No network: every client here is fake."""

import pytest
from test_agent_schemas import problems
from test_ethics_review import OBJECTION, _as, db, pm, web  # noqa: F401 (fixtures)
from test_gates import _submitted

from app import ethics
from app.agents import ethics_reviewer_agent as agent
from app.config import get_settings
from app.models import ProjectRequest


def test_the_output_schema_is_strict_and_offline():
    assert problems(agent.OUTPUT_SCHEMA) == []
    assert agent.OUTPUT_SCHEMA["additionalProperties"] is False
    assert agent.OUTPUT_SCHEMA["properties"]["objections"]["items"]["additionalProperties"] is False


def test_the_request_uses_the_strict_schema_and_no_sampling_parameters():
    request = agent.build_request({"gate": "approval"}, get_settings())
    assert request["model"] == get_settings().ethics_reviewer_agent_model == "claude-sonnet-5-5"
    assert request["output_config"]["format"] == {
        "type": "json_schema",
        "schema": agent.OUTPUT_SCHEMA,
    }
    assert not {"temperature", "top_p", "top_k"} & set(request)
    assert "<review>" in request["messages"][0]["content"]


def test_validate_keeps_good_objections_and_caps_them():
    raw = {"outcome": "objections", "objections": [OBJECTION] * 7 + [{"point": " ", "change": "x"}]}
    checked = agent.validate(raw)
    assert len(checked.objections) == agent.MAX_OBJECTIONS
    assert len(checked.dropped) == 3


@pytest.mark.parametrize(
    "raw",
    [
        {"outcome": "no_objection"},
        {"outcome": "maybe", "objections": []},
        {"outcome": "no_objection", "objections": [OBJECTION]},
        {"outcome": "objections", "objections": []},
        {"outcome": "no_objection", "objections": [], "approve_gate": True},
    ],
)
def test_validate_refuses_output_outside_the_schema(raw):
    with pytest.raises(ValueError):
        agent.validate(raw)


def test_a_dry_run_makes_no_call(web, db, pm):  # noqa: F811
    rid = _submitted(web, pm, uses_ai=True)
    row = db.get(ProjectRequest, rid)
    found = ethics.seat(db, "request", row)
    dry = agent.dry_run(db, found, row, settings=get_settings())
    assert dry.request["output_config"]["format"]["schema"] == agent.OUTPUT_SCHEMA
    assert dry.cost_ceiling > 0
    # A dry run is given no client, so it can't call one; nothing is recorded either.
    db.expire_all()
    assert ethics.seat(db, "request", row).status == ethics.MISSING
