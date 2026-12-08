import copy
import re
from pathlib import Path

import pytest
import yaml
from sqlalchemy.orm import Session

import app.standards as standards_module
from app.authz import Role
from app.config import Settings
from app.db import engine
from app.models import Base
from app.standards import (
    MAX_PROSE_CHARS,
    PLAN_MILESTONES,
    RULE_IDS,
    StandardsError,
    get_rules,
    get_standards,
    load_rules,
    load_standards,
    parse_standards,
    short_title,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
MAP_PATH = REPO_ROOT / "docs" / "standards-map.yaml"
RULES_PATH = REPO_ROOT / "policies" / "project-rules.md"


def _valid() -> dict:
    return {
        "version": 1,
        "features": [
            {
                "id": "P1-audit-trail",
                "title": "Append-only audit trail",
                "rules": ["R5"],
                "notes": "One row per decision.",
            }
        ],
    }


def _with(change) -> dict:
    data = copy.deepcopy(_valid())
    change(data["features"][0])
    return data


def _set(key, value):
    def change(feature):
        feature[key] = value

    return change


# --- The real file


def test_repository_map_is_valid():
    standards = load_standards(MAP_PATH)
    assert len(standards.features) >= len(PLAN_MILESTONES)


def test_every_plan_milestone_has_an_entry():
    covered = {feature.milestone for feature in load_standards(MAP_PATH).features}
    assert covered == set(PLAN_MILESTONES)


def test_repository_map_keeps_prose_short():
    for feature in load_standards(MAP_PATH).features:
        assert len(feature.title) + len(feature.notes) <= MAX_PROSE_CHARS, feature.id


def test_the_orchestrator_maps_the_rules_it_follows():
    features = {feature.id: feature for feature in load_standards(MAP_PATH).features}
    assert features["P6-orchestrator"].rules == ("R1", "R2", "R3", "R4", "R5")


def test_rule_ids_match_the_rules_file():
    written = re.findall(r"^- \*\*(R\d+)\.\*\*", RULES_PATH.read_text(encoding="utf-8"), re.M)
    assert tuple(written) == RULE_IDS


def test_the_standards_lens_has_its_own_entry():
    features = {feature.id: feature for feature in load_standards(MAP_PATH).features}
    assert "P9-standards-lens" not in features
    lens = features["P10-standards-lens"]
    assert lens.rules
    assert lens.screens == ("standards",)


def test_repository_map_places_features_on_the_main_screens():
    standards = load_standards(MAP_PATH)
    shown = {name for feature in standards.features for name in feature.screens}
    for name in ("board", "inbox", "project", "risks", "request", "standards"):
        assert name in shown, name


def test_standards_map_path_defaults_to_repository_docs():
    assert Settings(_env_file=None, app_env="test").standards_map_path == MAP_PATH


# --- Validator


def test_valid_minimal_map_parses_into_a_frozen_model():
    standards = parse_standards(_valid())
    feature = standards.features[0]
    assert feature.milestone == "P1"
    assert feature.rules == ("R5",)
    with pytest.raises(Exception, match="frozen"):
        feature.title = "changed"


@pytest.mark.parametrize(
    ("rules", "message"),
    [
        (["R13"], "unknown rules: R13"),
        (["r1"], "unknown rules: r1"),
        (["R1", "R1"], "listed twice"),
    ],
)
def test_rejects_bad_rule_references(rules, message):
    with pytest.raises(StandardsError, match=message):
        parse_standards(_with(_set("rules", rules)))


def test_rules_are_required_but_may_be_empty():
    assert parse_standards(_with(_set("rules", []))).features[0].rules == ()

    def drop_rules(feature):
        del feature["rules"]

    with pytest.raises(StandardsError, match="rules"):
        parse_standards(_with(drop_rules))


def test_a_feature_without_screens_is_allowed():
    standards = parse_standards(_valid())
    assert standards.features[0].screens == ()
    assert standards.screens == {}


def _with_screens(screens: list[str]) -> dict:
    data = _with(_set("screens", screens))
    data["screens"] = {"board": "Board", "risks": "Risk register"}
    return data


def test_screens_must_be_known_route_names():
    feature = parse_standards(_with_screens(["board", "risks"])).features[0]
    assert feature.screens == ("board", "risks")
    with pytest.raises(StandardsError, match="unknown screens: boards"):
        parse_standards(_with_screens(["board", "boards"]))
    with pytest.raises(StandardsError, match="listed twice"):
        parse_standards(_with_screens(["board", "board"]))


def test_screens_without_a_list_of_route_names_fail():
    with pytest.raises(StandardsError, match="unknown screens: board"):
        parse_standards(_with(_set("screens", ["board"])))


@pytest.mark.parametrize("name", ["Board", "board view", "", "board_view"])
def test_rejects_screen_names_that_are_not_route_names(name):
    data = _valid()
    data["screens"] = {name: "Board"}
    with pytest.raises(StandardsError, match="screen"):
        parse_standards(data)


def test_rejects_entries_over_the_prose_limit():
    # Title and notes together: one character over the limit.
    used = len("Append-only audit trail")
    over = "x" * (MAX_PROSE_CHARS - used + 1)
    with pytest.raises(StandardsError, match="limit is 200"):
        parse_standards(_with(_set("notes", over)))
    exact = "x" * (MAX_PROSE_CHARS - used)
    parse_standards(_with(_set("notes", exact)))


def test_prose_limit_counts_the_title_too():
    with pytest.raises(StandardsError, match="limit is 200"):
        parse_standards(_with(_set("title", "t" * (MAX_PROSE_CHARS + 1))))


@pytest.mark.parametrize(
    "bad_id",
    ["P0-thing", "P01-thing", "P100-thing", "P1", "p1-thing", "P1-Thing", "P1_thing", "X1-a"],
)
def test_rejects_ids_that_do_not_name_a_plan_milestone(bad_id):
    with pytest.raises(StandardsError, match="id"):
        parse_standards(_with(_set("id", bad_id)))


def test_accepts_a_two_digit_milestone():
    feature = parse_standards(_with(_set("id", "P10-demo-reset-check"))).features[0]
    assert feature.milestone == "P10"


def test_rejects_unknown_and_missing_keys():
    with pytest.raises(StandardsError, match="quote"):
        parse_standards(_with(_set("quote", "pasted text")))

    def drop_title(feature):
        del feature["title"]

    with pytest.raises(StandardsError, match="title"):
        parse_standards(_with(drop_title))


def test_rejects_duplicate_ids_wrong_version_and_empty_list():
    data = _valid()
    data["features"].append(copy.deepcopy(data["features"][0]))
    with pytest.raises(StandardsError, match="duplicate feature id"):
        parse_standards(data)
    with pytest.raises(StandardsError, match="version"):
        parse_standards({**_valid(), "version": 2})
    with pytest.raises(StandardsError, match="features"):
        parse_standards({"version": 1, "features": []})


def test_load_reports_missing_and_malformed_files(tmp_path):
    with pytest.raises(StandardsError, match="not found"):
        load_standards(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("features: [unclosed", encoding="utf-8")
    with pytest.raises(StandardsError, match="not valid YAML"):
        load_standards(bad)
    good = tmp_path / "good.yaml"
    good.write_text(yaml.safe_dump(_valid()), encoding="utf-8")
    assert load_standards(good).features[0].id == "P1-audit-trail"


# --- Rule titles


def test_rule_titles_come_from_the_rules_file():
    rules = load_rules(RULES_PATH)
    assert [rule.id for rule in rules] == list(RULE_IDS)
    titles = {rule.id: rule.title for rule in rules}
    assert titles["R1"] == "Agent output is a proposal."
    assert titles["R2"] == "A person can stop, change or overrule an agent at any time."
    assert all(title and len(title) <= 90 for title in titles.values())


def test_a_rules_file_that_cannot_be_read_gives_ids_only(tmp_path):
    rules = load_rules(tmp_path / "missing.md")
    assert [rule.id for rule in rules] == list(RULE_IDS)
    assert all(rule.title is None for rule in rules)


def test_a_rule_missing_from_the_file_has_its_id_only(tmp_path):
    path = tmp_path / "project-rules.md"
    path.write_text("# Rules\n\n- **R2.** Two lines\n  of text. More.\n", encoding="utf-8")
    titles = {rule.id: rule.title for rule in load_rules(path)}
    assert titles["R2"] == "Two lines of text."
    assert titles["R1"] is None


def test_short_title_cuts_a_long_sentence_at_a_word():
    title = short_title("word " * 40)
    assert len(title) <= 90
    assert title.endswith("word…")


def test_reading_rules_never_writes_the_file(tmp_path):
    path = tmp_path / "project-rules.md"
    path.write_text(RULES_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    before = path.stat().st_mtime_ns
    load_rules(path)
    assert path.stat().st_mtime_ns == before


# --- Endpoint


@pytest.fixture
def db():
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            yield session
    finally:
        Base.metadata.drop_all(engine)


def test_endpoint_needs_a_login(db, client):
    assert client.get("/api/v1/standards").status_code == 401


@pytest.mark.parametrize("role", list(Role))
def test_endpoint_serves_the_file_privately_to_every_role(db, client, sign_in, role):
    sign_in(client, db, role)
    response = client.get("/api/v1/standards")
    assert response.status_code == 200
    expected = yaml.safe_load(MAP_PATH.read_text(encoding="utf-8"))
    body = response.json()
    assert body["version"] == expected["version"]
    assert body["screens"] == expected["screens"]
    # Every feature as written, with an empty screens list where the map gives none.
    assert body["features"] == [{"screens": [], **feature} for feature in expected["features"]]
    # Behind a login, so only the browser may keep it; never a shared cache.
    assert response.headers["cache-control"] == "private, max-age=3600"


def test_endpoint_is_cached_and_read_only(db, client, sign_in, monkeypatch):
    sign_in(client, db, "auditor")
    get_standards.cache_clear()
    calls = []
    real = standards_module.load_standards

    def counting(path):
        calls.append(path)
        return real(path)

    monkeypatch.setattr(standards_module, "load_standards", counting)
    try:
        assert client.get("/api/v1/standards").status_code == 200
        assert client.get("/api/v1/standards").status_code == 200
        assert len(calls) == 1
    finally:
        get_standards.cache_clear()
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)("/api/v1/standards").status_code == 405


def _rules_from(monkeypatch, directory: Path) -> None:
    monkeypatch.setattr(
        standards_module,
        "get_settings",
        lambda: Settings(_env_file=None, app_env="test", policies_dir=directory),
    )
    get_rules.cache_clear()


def test_endpoint_includes_rule_titles(db, client, sign_in, monkeypatch):
    sign_in(client, db, "sponsor")
    # The test run's policies directory holds the YAML files only; read the repository's.
    _rules_from(monkeypatch, RULES_PATH.parent)
    try:
        rules = client.get("/api/v1/standards").json()["rules"]
    finally:
        get_rules.cache_clear()
    assert [rule["id"] for rule in rules] == list(RULE_IDS)
    assert rules[0] == {"id": "R1", "title": "Agent output is a proposal."}


def test_endpoint_gives_rule_ids_only_without_the_rules_file(
    db, client, sign_in, monkeypatch, tmp_path
):
    sign_in(client, db, "auditor")
    _rules_from(monkeypatch, tmp_path)
    try:
        response = client.get("/api/v1/standards")
    finally:
        get_rules.cache_clear()
    assert response.status_code == 200
    assert response.json()["rules"] == [{"id": rule, "title": None} for rule in RULE_IDS]
    assert len(response.json()["features"]) == len(load_standards(MAP_PATH).features)
