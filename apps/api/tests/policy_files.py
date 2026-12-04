"""Policy directories for tests that need the gates, changes or autonomy file.

The gates file is drafted in ci/proposed/policies/ and applied to policies/ by a person. Tests load
the real file from the repository (never a copy of its contents written into a test): the draft
while it is pending, the applied file once the draft is gone.
"""

import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
APPLIED_POLICIES = REPO_ROOT / "policies"
DRAFT_POLICIES = REPO_ROOT / "ci" / "proposed" / "policies"


def gates_file() -> Path:
    draft = DRAFT_POLICIES / "gates.yaml"
    return draft if draft.exists() else APPLIED_POLICIES / "gates.yaml"


def gates_policy_dir(tmp_path: Path) -> Path:
    """A policies directory: the applied files, with the gates file from `gates_file()`."""
    target = tmp_path / "gates-policies"
    target.mkdir()
    for path in APPLIED_POLICIES.glob("*.yaml"):
        shutil.copy(path, target)
    shutil.copy(gates_file(), target / "gates.yaml")
    return target


def changes_dir() -> Path:
    """Where the changes policy is: policies/ once applied, else the draft."""
    if (APPLIED_POLICIES / "changes.yaml").exists():
        return APPLIED_POLICIES
    return DRAFT_POLICIES


def autonomy_dir() -> Path:
    """Where the autonomy policy is: the draft while it is pending, else policies/."""
    if (DRAFT_POLICIES / "autonomy.yaml").exists():
        return DRAFT_POLICIES
    return APPLIED_POLICIES


def reporting_dir() -> Path:
    """Where the reporting policy is: the draft while it is pending, else policies/."""
    if (DRAFT_POLICIES / "reporting.yaml").exists():
        return DRAFT_POLICIES
    return APPLIED_POLICIES


def policies_dir() -> Path:
    """The run's policies directory (conftest): the applied files with any pending draft in its
    place, so a test reads the files the code was built for."""
    import os

    return Path(os.environ["POLICIES_DIR"])
