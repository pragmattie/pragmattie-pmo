"""The demo data's seed runs (item 9.1).

`pmo_seed_runs` is new: one row per seed run that wrote history rows, naming the run id those
rows carry in `action_taken["seed_run"]`. The newest row is the current run, so finding it no
longer reads the audit table.

A database seeded before this change has seed runs in its audit trail and none here. The upgrade
finds the latest of them once, the old way (the newest audit row naming a run), and adds one row
for it with that row's time, so the same history stays current. It only reads the audit table.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.migrations_filter import table_name

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEED_RUNS = table_name("pmo_seed_runs")
AUDIT = table_name("pmo_audit")


def upgrade() -> None:
    seed_runs = op.create_table(
        SEED_RUNS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("run", name="uq_pmo_seed_runs_run"),
    )
    audit = sa.table(
        AUDIT,
        sa.column("id", sa.Integer()),
        sa.column("action_taken", sa.JSON()),
        sa.column("created_at", sa.DateTime()),
    )
    found = audit.c.action_taken["seed_run"].as_string()
    latest = (
        op.get_bind()
        .execute(
            sa.select(found, audit.c.created_at)
            .where(found.is_not(None))
            .order_by(audit.c.id.desc())
            .limit(1)
        )
        .first()
    )
    if latest is not None:
        op.bulk_insert(seed_runs, [{"run": latest[0], "created_at": latest[1]}])


def downgrade() -> None:
    op.drop_table(SEED_RUNS)
