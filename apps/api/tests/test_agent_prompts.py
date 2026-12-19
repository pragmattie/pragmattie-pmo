"""Every agent's system prompt asks for American English spelling (item 11.9)."""

import pytest

from app.agents import (
    AMERICAN_ENGLISH,
    closure_agent,
    ethics_reviewer_agent,
    intake_agent,
    planner_agent,
    proposal_agent,
    risk_agent,
    status_report_agent,
)

PROMPTS = {
    "risk": (risk_agent.SYSTEM_PROMPT, risk_agent.PROMPT_VERSION),
    "risk score": (risk_agent.SCORE_SYSTEM_PROMPT, risk_agent.SCORE_PROMPT_VERSION),
    "intake": (intake_agent.SYSTEM_PROMPT, intake_agent.PROMPT_VERSION),
    "planner": (planner_agent.SYSTEM_PROMPT, planner_agent.PROMPT_VERSION),
    "proposal": (proposal_agent.SYSTEM_PROMPT, proposal_agent.PROMPT_VERSION),
    "status report": (status_report_agent.SYSTEM_PROMPT, status_report_agent.PROMPT_VERSION),
    "closure": (closure_agent.SYSTEM_PROMPT, closure_agent.PROMPT_VERSION),
    "ethics reviewer": (ethics_reviewer_agent.SYSTEM_PROMPT, ethics_reviewer_agent.PROMPT_VERSION),
}


def test_the_line_is_the_agreed_one():
    assert AMERICAN_ENGLISH == "Write in American English spelling."


@pytest.mark.parametrize("name", PROMPTS)
def test_every_prompt_ends_with_the_spelling_line(name):
    prompt, version = PROMPTS[name]
    assert prompt.endswith("\n\n" + AMERICAN_ENGLISH)
    assert prompt.count(AMERICAN_ENGLISH) == 1
    # The line arrived on 2026-12-19, so every version is from that day or later.
    day = version.rsplit(".", 1)[0][-10:]
    assert day >= "2026-12-19"
