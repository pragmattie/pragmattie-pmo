"""A project's origin (item 8.5).

`projects.origin` is new: `native` for a project made here (every existing project), `imported`
for one an import command made from another product's record. An imported project is read-only:
no route writes to it and the orchestrator never acts on it. `projects.import_key` names the
record it was imported from, so importing again finds the same project; it is empty for a native
project.

`gate_decisions.decided_by` may now be empty: an imported project's gates were passed by v1's
record (policy version `v1-record`), and no person here decided them.

`project_spend.created_by` may now be empty too: an imported project's spend entries are v1's run
costs, entered by no person here.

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
GATE_DECISIONS = table_name("gate_decisions")
BASELINES = table_name("project_baselines")
SPEND = table_name("project_spend")
KEEP_IDS = {"sqlite_autoincrement": True}


def upgrade() -> None:
    with op.batch_alter_table(PROJECTS, table_kwargs=KEEP_IDS) as batch:
        batch.add_column(
            sa.Column("origin", sa.String(length=16), nullable=False, server_default="native")
        )
        batch.add_column(sa.Column("import_key", sa.String(length=64), nullable=True))
        batch.create_check_constraint("ck_projects_origin", "origin IN ('native', 'imported')")
        batch.create_unique_constraint("uq_projects_import_key", ["import_key"])
    with op.batch_alter_table(GATE_DECISIONS) as batch:
        batch.alter_column("decided_by", existing_type=sa.Integer(), nullable=True)
    with op.batch_alter_table(SPEND, table_kwargs=KEEP_IDS) as batch:
        batch.alter_column("created_by", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    # A spend entry no person entered (v1's) can't stay once an author is required. Its link to
    # the entry it corrects goes first, so no row is deleted while another still points at it.
    op.execute(f"UPDATE {SPEND} SET supersedes_id = NULL WHERE created_by IS NULL")
    op.execute(f"DELETE FROM {SPEND} WHERE created_by IS NULL")
    with op.batch_alter_table(SPEND, table_kwargs=KEEP_IDS) as batch:
        batch.alter_column("created_by", existing_type=sa.Integer(), nullable=False)
    # A gate record with no decider (v1's) can't stay once a decider is required: it goes, with
    # the baseline it anchors.
    op.execute(
        f"DELETE FROM {BASELINES} WHERE gate_decision_id IN "
        f"(SELECT id FROM {GATE_DECISIONS} WHERE decided_by IS NULL)"
    )
    op.execute(f"DELETE FROM {GATE_DECISIONS} WHERE decided_by IS NULL")
    with op.batch_alter_table(GATE_DECISIONS) as batch:
        batch.alter_column("decided_by", existing_type=sa.Integer(), nullable=False)
    # MySQL refuses to drop a column a check constraint names, so the constraint goes first.
    with op.batch_alter_table(PROJECTS, table_kwargs=KEEP_IDS) as batch:
        batch.drop_constraint("ck_projects_origin", type_="check")
        batch.drop_constraint("uq_projects_import_key", type_="unique")
        batch.drop_column("import_key")
        batch.drop_column("origin")
