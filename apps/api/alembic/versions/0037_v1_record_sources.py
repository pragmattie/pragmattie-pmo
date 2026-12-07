"""An acceptance from v1's record (item 9.5).

`deliverable_acceptances.source` may now be `v1_record`: an imported project's deliverable that
v1 recorded as done gets one `accepted` answer from v1's record, and, like the simulated client's
answer, it names no person (`recorded_by` is empty).

Only the two check constraints change. The downgrade drops nothing: it restores the old checks,
so it refuses, with a clear error, on a database that already holds an answer from v1's record
(the table is append-only, so those rows are never deleted or changed here).

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.migrations_filter import table_name

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACCEPTANCES = table_name("deliverable_acceptances")
KEEP_IDS = {"sqlite_autoincrement": True}
SOURCE = "ck_deliverable_acceptances_source"
PERSON = "ck_deliverable_acceptances_person"


def _checks(sources: str, no_person: str) -> None:
    with op.batch_alter_table(ACCEPTANCES, table_kwargs=KEEP_IDS) as batch:
        batch.drop_constraint(SOURCE, type_="check")
        batch.drop_constraint(PERSON, type_="check")
        batch.create_check_constraint(SOURCE, f"source IN ({sources})")
        batch.create_check_constraint(
            PERSON, f"recorded_by IS NOT NULL OR (source IN ({no_person}) AND kind = 'answer')"
        )


def upgrade() -> None:
    _checks("'person', 'simulated', 'v1_record'", "'simulated', 'v1_record'")


def downgrade() -> None:
    left = op.get_bind().scalar(
        sa.text(f"SELECT COUNT(*) FROM {ACCEPTANCES} WHERE source = 'v1_record'")
    )
    if left:
        raise RuntimeError(
            f"{left} deliverable acceptance row(s) come from v1's record; downgrading past 0037 "
            "would need them removed, and the append-only rule forbids that"
        )
    _checks("'person', 'simulated'", "'simulated'")
