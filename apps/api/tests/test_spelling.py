"""The API's and web app's own text is in American English (item 11.9).

A plain scan for common British spellings in `apps/api/app` and `apps/web/src`. A word joined
to a code name (`needs_judgement`, `agent_labelled`) or quoted on its own (`'cancelled'`, a
stored status) is a code name or a value, not text, and is skipped. The allow-list holds the
other code names that keep their spelling; the imported v1 record is left as it was."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCANNED = [ROOT / "apps/api/app", ROOT / "apps/web/src"]
SKIPPED = [ROOT / "apps/api/app/imports/pragmattie_sync", ROOT / "apps/web/src/__tests__"]
SUFFIXES = {".py", ".ts", ".vue", ".json", ".yaml", ".html"}

BRITISH = re.compile(
    r"(?<![\w'\"`])("
    r"\w+isations?|\w+is(e|ed|es|ing)"
    r"|colours?|behaviours?|labour|harbours?|favour\w*|honour\w*|neighbour\w*"
    r"|centres?|metres?|litres?|theatres?|fibres?"
    r"|judgements?|cancell(ed|ing)|labell(ed|ing)|modell(ed|ing)|licences?|programmes?"
    r")(?![\w'\"`])",
    re.IGNORECASE,
)

# Words ending in -ise that are spelled the same in American English.
SAME_IN_AMERICAN = re.compile(
    r"(rais|otherwis|likewis|clockwis|promis|precis|concis|surpris|revis|ris|aris|wis|nois"
    r"|premis|enterpris|compromis|expertis|exercis|advis|advertis|devis|franchis|merchandis"
    r"|prais|chastis)(e|ed|es|ing)",
    re.IGNORECASE,
)

# Code names that keep their spelling (CLAUDE.md and issue 11.9: identifiers stay).
ALLOWED = {
    # The risk agent's output field and the local names that hold it.
    ("apps/api/app/agents/risk_agent.py", "judgement"),
    # The risk score's field, as its schema names it.
    ("apps/api/app/schemas/risk.py", "judgement"),
    # A function name.
    ("apps/api/app/board.py", "summarise"),
    # Status values named in a comment and as an object key.
    ("apps/api/app/orchestrator.py", "cancelled"),
    ("apps/web/src/lib/board.ts", "cancelled"),
}


def _files():
    for base in SCANNED:
        for path in sorted(base.rglob("*")):
            if path.suffix in SUFFIXES and not any(path.is_relative_to(s) for s in SKIPPED):
                yield path


def test_no_british_spelling_in_the_apps_text():
    found = []
    for path in _files():
        name = path.relative_to(ROOT).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for word in _british(line):
                if (name, word) not in ALLOWED:
                    found.append(f"{name}:{number}: {word}")
    assert found == []


def _british(text: str) -> list[str]:
    words = [m.group(1) for m in BRITISH.finditer(text)]
    # An all-capitals word is a constant's name, such as CANCELLED; in a camelCase name such as
    # startRaise only the last part is a word.
    return [
        w
        for w in words
        if not w.isupper()
        and not SAME_IN_AMERICAN.fullmatch(re.split(r"(?<=[a-z])(?=[A-Z])", w)[-1])
    ]


def test_the_scan_finds_a_british_word():
    assert _british("Depot Routing Modernisation")
    assert _british("prioritised by a person's judgement") == ["prioritised", "judgement"]
    assert _british("the project is cancelled.") == ["cancelled"]
    assert _british("Depot Routing Modernization, raised, otherwise, a promise") == []
    assert _british("needs_judgement, CANCELLED, startRaise and status 'cancelled'") == []
    assert _british("authorise it") == ["authorise"]
