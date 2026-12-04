"""`python -m app.imports.pragmattie_sync [--reset]`: import PragMattie Sync's record (item 8.5).

Run by a person, never by CI. Everything is written in one transaction: a missing or malformed
input, or a database error, leaves the database as it was.
"""

import argparse
import sys

from sqlalchemy.exc import SQLAlchemyError

from app.imports.pragmattie_sync.importer import ImportFailed, run
from app.policy import PolicyError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.imports.pragmattie_sync",
        description="Create or refresh the read-only PragMattie Sync CRM rebuild project.",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="delete the imported project and make it again (its decision rows are kept)",
    )
    args = parser.parse_args(argv)

    # Imported here: app.db builds its engine from the settings on import.
    from app.db import SessionLocal

    try:
        with SessionLocal() as db:
            result = run(db, reset=args.reset)
            db.commit()
    except ImportFailed as exc:
        print(f"Import stopped: {exc}", file=sys.stderr)
        return 2
    except PolicyError as exc:
        print(f"Import stopped: a policy could not be loaded: {exc}", file=sys.stderr)
        return 1
    except SQLAlchemyError as exc:
        name = type(exc).__name__
        print(f"Import failed: {name}. Has `alembic upgrade head` run?", file=sys.stderr)
        return 1
    c = result.counts
    if not c.changed and not args.reset:
        print(f"Nothing changed: project {result.project_id} already matches the record.")
        return 0
    print(
        f"Imported project {result.project_id} in stage {result.stage}: "
        f"{c.milestones} milestones and {c.deliverables} deliverables added, "
        f"{c.deliverables_updated} deliverables updated, {c.gates} gates recorded, "
        f"{c.spend_entries} spend entries and {c.decisions} v1 decisions added "
        f"({result.decisions_linked} linked). Spend to date: {result.spend_total} USD."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
