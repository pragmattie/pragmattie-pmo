"""`python -m app.imports.pragmattie_sync.snapshot [--out FILE]`: take the rebuild repository's
milestones and issues once, for the import (item 8.5).

A person runs it, never CI (it refuses when `CI` is set). It reads the public GitHub API with no
token and writes `milestones.json` beside it: each milestone's number, title, state, due, opened
and closed dates, and each issue's number, title, milestone title, state, labels, opened and
closed dates. Pull requests are left out. Nothing it writes names a person or holds a secret.
"""

import argparse
import json
import os
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPOSITORY = "pragmattie/pragmattie-sync-agentic"
API = "https://api.github.com/repos/{repository}/{what}?state=all&per_page=100&page={page}"
OUT = Path(__file__).resolve().parent / "milestones.json"
MAX_PAGES = 50
TIMEOUT_SECONDS = 30


def _get(repository: str, what: str) -> list[dict[str, Any]]:
    """Every item of a paged list, unauthenticated."""
    items: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        url = API.format(repository=repository, what=what, page=page)
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "pmo-snapshot"},
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            batch = json.load(response)
        if not batch:
            break
        items.extend(batch)
    return items


def _milestone(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "number": raw["number"],
        "title": raw["title"],
        "state": raw["state"],
        "due_on": raw.get("due_on"),
        "created_at": raw.get("created_at"),
        "closed_at": raw.get("closed_at"),
    }


def _issue(raw: dict[str, Any]) -> dict[str, Any]:
    milestone = raw.get("milestone") or {}
    return {
        "number": raw["number"],
        "title": raw["title"],
        "milestone": milestone.get("title"),
        "state": raw["state"],
        "labels": sorted(label["name"] for label in raw.get("labels") or []),
        "created_at": raw.get("created_at"),
        "closed_at": raw.get("closed_at"),
    }


def take(repository: str = REPOSITORY) -> dict[str, Any]:
    milestones = [_milestone(m) for m in _get(repository, "milestones")]
    issues = [_issue(i) for i in _get(repository, "issues") if "pull_request" not in i]
    return {
        "taken_at": datetime.now(UTC).replace(tzinfo=None, microsecond=0).isoformat(),
        "repository": repository,
        "milestones": sorted(milestones, key=lambda m: m["number"]),
        "issues": sorted(issues, key=lambda i: i["number"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.imports.pragmattie_sync.snapshot")
    parser.add_argument("--out", type=Path, default=OUT, help="where to write the snapshot")
    args = parser.parse_args(argv)
    if os.environ.get("CI"):
        print("The snapshot is taken by a person, not in CI.", file=sys.stderr)
        return 2
    snapshot = take()
    args.out.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    print(
        f"Wrote {len(snapshot['milestones'])} milestones and {len(snapshot['issues'])} issues "
        f"to {args.out}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
