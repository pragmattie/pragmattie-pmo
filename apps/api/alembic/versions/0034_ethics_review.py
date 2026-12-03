"""The ethics reviewer seat (item 8.4).

`project_requests.high_impact` and `projects.high_impact` are new flags (default false), set by a
sponsor or project manager. `ethics_reviews` is new and append-only: each review, answer to an
objection and sponsor's overrule is one row (`app.models.ethics`).

On MySQL the downgrade drops the table rather than its indexes (foreign-key indexes can't be
dropped first).

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.migrations_filter import table_name

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REVIEWS = table_name("ethics_reviews")
REQUESTS = table_name("project_requests")
PROJECTS = table_name("projects")
USERS = table_name("users")
KEEP_IDS = {"sqlite_autoincrement": True}


def upgrade() -> None:
    for table in (REQUESTS, PROJECTS):
        with op.batch_alter_table(table, table_kwargs=KEEP_IDS) as batch:
            batch.add_column(
                sa.Column("high_impact", sa.Boolean(), nullable=False, server_default="0")
            )
    op.create_table(
        REVIEWS,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("gate_id", sa.String(length=64), nullable=False),
        sa.Column("subject_type", sa.String(length=16), nullable=False),
        sa.Column("subject_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("inputs_hash", sa.String(length=64), nullable=False),
        sa.Column("pass_number", sa.Integer(), nullable=True),
        sa.Column("reviewer", sa.String(length=16), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("objections", sa.JSON(), nullable=True),
        sa.Column("review_id", sa.Integer(), nullable=True),
        sa.Column("objection_key", sa.String(length=16), nullable=True),
        sa.Column("answer", sa.String(length=16), nullable=True),
        sa.Column("text", sa.String(length=2000), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('review', 'answer', 'overrule')", name="ck_ethics_reviews_kind"
        ),
        sa.CheckConstraint(
            "subject_type IN ('request', 'project')", name="ck_ethics_reviews_subject_type"
        ),
        sa.CheckConstraint(
            "reviewer IS NULL OR reviewer <> 'simulated' OR actor_user_id IS NULL",
            name="ck_ethics_reviews_simulated_actor",
        ),
        sa.ForeignKeyConstraint(["review_id"], [f"{REVIEWS}.id"], name="fk_ethics_reviews_review"),
        sa.ForeignKeyConstraint(["actor_user_id"], [f"{USERS}.id"], name="fk_ethics_reviews_actor"),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_ethics_reviews_subject", REVIEWS, ["subject_type", "subject_id", "gate_id"])
    op.create_index(f"ix_{REVIEWS}_review_id", REVIEWS, ["review_id"])
    op.create_index(f"ix_{REVIEWS}_actor_user_id", REVIEWS, ["actor_user_id"])


def downgrade() -> None:
    op.drop_table(REVIEWS)
    for table in (PROJECTS, REQUESTS):
        with op.batch_alter_table(table, table_kwargs=KEEP_IDS) as batch:
            batch.drop_column("high_impact")
