"""A project's origin (item 8.5).

`projects.origin` is new: `native` for a project made here (every existing project), `imported`
for one an import command made from another product's record. An imported project is read-only:
no route writes to it and the orchestrator never acts on it. `projects.import_key` names the
record it was imported from, so importing again finds the same project; it is empty for a native
project.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.migrations_filter import table_name

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROJECTS = table_name("projects")
KEEP_IDS = {"sqlite_autoincrement": True}


def upgrade() -> None:
    with op.batch_alter_table(PROJECTS, table_kwargs=KEEP_IDS) as batch:
        batch.add_column(
            sa.Column("origin", sa.String(length=16), nullable=False, server_default="native")
        )
        batch.add_column(sa.Column("import_key", sa.String(length=64), nullable=True))
        batch.create_check_constraint("ck_projects_origin", "origin IN ('native', 'imported')")
        batch.create_unique_constraint("uq_projects_import_key", ["import_key"])


def downgrade() -> None:
    # MySQL refuses to drop a column a check constraint names, so the constraint goes first.
    with op.batch_alter_table(PROJECTS, table_kwargs=KEEP_IDS) as batch:
        batch.drop_constraint("ck_projects_origin", type_="check")
        batch.drop_constraint("uq_projects_import_key", type_="unique")
        batch.drop_column("import_key")
        batch.drop_column("origin")
