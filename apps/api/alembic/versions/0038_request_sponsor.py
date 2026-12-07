"""A request's sponsor (item 9.6).

`project_requests.sponsor_user_id` is new: the sponsor who answers for a request, chosen on the
request form from active sponsors. It is optional, and every existing request gets none, so any
sponsor may still clear its high-impact flag, as before.

On MySQL the downgrade drops the foreign key before the column (MySQL refuses to drop a column a
foreign key still names).

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.migrations_filter import table_name

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REQUESTS = table_name("project_requests")
USERS = table_name("users")
KEEP_IDS = {"sqlite_autoincrement": True}
SPONSOR_FK = "fk_project_requests_sponsor_user"


def upgrade() -> None:
    with op.batch_alter_table(REQUESTS, table_kwargs=KEEP_IDS) as batch:
        batch.add_column(sa.Column("sponsor_user_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(SPONSOR_FK, USERS, ["sponsor_user_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table(REQUESTS, table_kwargs=KEEP_IDS) as batch:
        batch.drop_constraint(SPONSOR_FK, type_="foreignkey")
        batch.drop_column("sponsor_user_id")
