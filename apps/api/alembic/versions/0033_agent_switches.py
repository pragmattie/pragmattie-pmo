"""The agent registry's off switches (item 8.3).

`agent_switches` is new: one row per agent an admin has switched off or on again, by name
(`UNIQUE(name)`), with the reason, who and when. An agent with no row is on. Every change is also
an audit row.

On MySQL the downgrade drops the table rather than its indexes (foreign-key indexes can't be
dropped first).

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.migrations_filter import table_name

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SWITCHES = table_name("agent_switches")
USERS = table_name("users")


def upgrade() -> None:
    op.create_table(
        SWITCHES,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("switched_on", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("changed_by", sa.Integer(), nullable=False),
        sa.Column("changed_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["changed_by"], [f"{USERS}.id"], name="fk_agent_switches_changed_by"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_agent_switches_name"),
        sqlite_autoincrement=True,
    )
    op.create_index(f"ix_{SWITCHES}_changed_by", SWITCHES, ["changed_by"])


def downgrade() -> None:
    op.drop_table(SWITCHES)
