"""Standards traceability map: read `docs/standards-map.yaml`, validate it, return a frozen model.

The map says which of our own rules (`policies/project-rules.md`) each feature follows and which
web screens it shows up on (item 10.2). Entries stay short, a rule reference must be one of
`RULE_IDS`, and a screen must be one the map's `screens` lists: the web app's route names, which
a web test keeps in step with its router. A missing or invalid file raises `StandardsError`. The
map loads on first use and is cached for the life of the process.

Each rule's short title is read from `policies/project-rules.md` (read only, never written) when
the app starts. If that file can't be read, the rules are served with their ids only.
"""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.config import get_settings
from app.policy import read_rules_text

SCHEMA_VERSION = 1
MAX_PROSE_CHARS = 200
PLAN_MILESTONES = ("P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "P9", "P10", "P11")

# The rules in `policies/project-rules.md`; a test keeps this in step with that file.
RULE_IDS = tuple(f"R{number}" for number in range(1, 13))

ID_PATTERN = re.compile(r"^(P[1-9][0-9]?)-[a-z0-9]+(?:-[a-z0-9]+)*$")
SCREEN_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

MAX_RULE_TITLE_CHARS = 90
# A rule in the rules file: "- **R1.** Text", which may wrap onto indented lines.
RULE_PATTERN = re.compile(r"^- \*\*(R\d+)\.\*\*\s+(.*?)(?=^\S|^\s*$|\Z)", re.M | re.S)


class StandardsError(ValueError):
    """The standards map is missing, unreadable or breaks a validation rule."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Feature(_Strict):
    id: str
    title: str = Field(min_length=1)
    rules: tuple[str, ...]
    notes: str = ""
    # Route names of the web screens the feature shows up on; none for a feature with no screen.
    screens: tuple[str, ...] = ()

    @field_validator("id")
    @classmethod
    def _id_names_a_milestone(cls, value: str) -> str:
        if not ID_PATTERN.match(value):
            raise ValueError("must be P<1-99>-<lower-case-slug>, e.g. P1-audit-trail")
        return value

    @field_validator("rules")
    @classmethod
    def _known_rules(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = [rule for rule in value if rule not in RULE_IDS]
        if unknown:
            raise ValueError(f"unknown rules: {', '.join(unknown)}")
        if len(set(value)) != len(value):
            raise ValueError("a rule is listed twice")
        return value

    @field_validator("screens")
    @classmethod
    def _screens_once(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("a screen is listed twice")
        return value

    @property
    def milestone(self) -> str:
        return self.id.split("-", 1)[0]

    @model_validator(mode="after")
    def _prose_is_short(self) -> "Feature":
        length = len(self.title) + len(self.notes)
        if length > MAX_PROSE_CHARS:
            raise ValueError(
                f"prose (title, notes) is {length} characters; the limit is {MAX_PROSE_CHARS}"
            )
        return self


class StandardsMap(_Strict):
    version: Literal[1]
    # The web app's route names, each with the title the Standards page links it by.
    screens: dict[str, str] = Field(default_factory=dict)
    features: tuple[Feature, ...] = Field(min_length=1)

    @field_validator("screens")
    @classmethod
    def _screen_names(cls, value: dict[str, str]) -> dict[str, str]:
        for name, title in value.items():
            if not SCREEN_PATTERN.match(name):
                raise ValueError(f"screen {name!r} is not a route name (lower-case-slug)")
            if not title.strip():
                raise ValueError(f"screen {name!r} needs a title")
        return value

    @model_validator(mode="after")
    def _unique_ids(self) -> "StandardsMap":
        seen: set[str] = set()
        for feature in self.features:
            if feature.id in seen:
                raise ValueError(f"duplicate feature id {feature.id!r}")
            seen.add(feature.id)
        return self

    @model_validator(mode="after")
    def _known_screens(self) -> "StandardsMap":
        for feature in self.features:
            unknown = [name for name in feature.screens if name not in self.screens]
            if unknown:
                raise ValueError(f"{feature.id}: unknown screens: {', '.join(unknown)}")
        return self


class Rule(_Strict):
    id: str
    # The rule's first sentence, shortened; None when the rules file could not be read.
    title: str | None = None


class StandardsView(_Strict):
    """What `GET /api/v1/standards` serves: the map plus each rule's id and short title."""

    version: Literal[1]
    screens: dict[str, str]
    rules: tuple[Rule, ...]
    features: tuple[Feature, ...]


def parse_standards(data: object, where: str = "standards-map.yaml") -> StandardsMap:
    try:
        return StandardsMap.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, err['loc'])) or '(root)'}: {err['msg']}" for err in exc.errors()
        )
        raise StandardsError(f"{where}: {problems}") from None


def load_standards(path: Path | str) -> StandardsMap:
    path = Path(path)
    where = path.name
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise StandardsError(f"{where}: standards map not found at {path}") from None
    except UnicodeDecodeError:
        raise StandardsError(f"{where}: not valid UTF-8 text") from None
    except OSError as exc:
        raise StandardsError(f"{where}: cannot read {path}: {exc.strerror}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise StandardsError(f"{where}: not valid YAML: {exc}") from None
    return parse_standards(data, where)


@lru_cache
def get_standards() -> StandardsMap:
    return load_standards(get_settings().standards_map_path)


def short_title(text: str) -> str:
    """A rule's first sentence on one line, cut at a word to `MAX_RULE_TITLE_CHARS`."""
    sentence = " ".join(text.split())
    end = sentence.find(". ")
    if end != -1:
        sentence = sentence[: end + 1]
    if len(sentence) <= MAX_RULE_TITLE_CHARS:
        return sentence
    cut = sentence[: MAX_RULE_TITLE_CHARS - 1].rsplit(" ", 1)[0].rstrip(",;:")
    return f"{cut}…"


def parse_rules(text: str | None) -> tuple[Rule, ...]:
    """Every rule in `RULE_IDS` with its short title from the rules file's text. If there is no
    text (the file couldn't be read), or a rule isn't in it, that rule has its id only."""
    titles = {match[1]: short_title(match[2]) for match in RULE_PATTERN.finditer(text or "")}
    return tuple(Rule(id=rule, title=titles.get(rule)) for rule in RULE_IDS)


def load_rules(directory: Path | str) -> tuple[Rule, ...]:
    """The rules from `project-rules.md` in `directory`, read (only) by the policy loader."""
    return parse_rules(read_rules_text(directory))


@lru_cache
def get_rules() -> tuple[Rule, ...]:
    """The rules from the configured policies directory, read once."""
    return parse_rules(read_rules_text())


def standards_view() -> StandardsView:
    standards = get_standards()
    return StandardsView(
        version=standards.version,
        screens=standards.screens,
        rules=get_rules(),
        features=standards.features,
    )
