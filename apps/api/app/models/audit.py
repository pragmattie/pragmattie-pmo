"""The append-only audit table: one row per agent or human decision.

Rows are never updated or deleted. A correction is a new row whose `supersedes_id` points at the
row it corrects. `trigger` is a MySQL reserved word: SQLAlchemy quotes it, hand-written SQL must.

Append-only is enforced in the ORM, below the application code: changing or deleting a loaded
row, and a bulk `update()` or `delete()` on this table through any `Session`, raise
`AppendOnlyError`. Raw SQL on a plain connection (and dropping the table, as tests do) can still
bypass these guards. Database triggers would close that gap, but they may need privileges on the
hosted database; that has not been checked, so they are left out for now.

`actor_user_id` is the person who caused the row, set only when they have proved who they are
(a signed-in action, a successful login or a logout).
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Delete,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Update,
    column,
    event,
)
from sqlalchemy.orm import Mapped, ORMExecuteState, Session, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from app.migrations_filter import table_name
from app.models.base import Base, utcnow

AUDIT_TABLE = table_name("pmo_audit")
USERS_TABLE = table_name("users")

TRIGGERS = ("agent", "human", "schedule", "trial", "orchestrator")
STATUSES = ("ok", "error", "rejected", "skipped")


def _one_of(name: str, values: tuple[str, ...]) -> ColumnElement[bool]:
    """A CHECK expression; each dialect quotes the column (so `trigger` works on MySQL)."""
    return column(name).in_(values)


class AuditDecision(Base):
    __tablename__ = AUDIT_TABLE
    __table_args__ = (
        UniqueConstraint(
            "agent", "subject_type", "subject_id", "version", "attempt", name="uq_pmo_audit_attempt"
        ),
        CheckConstraint(_one_of("trigger", TRIGGERS), name="ck_pmo_audit_trigger"),
        CheckConstraint(_one_of("status", STATUSES), name="ck_pmo_audit_status"),
        Index("ix_pmo_audit_subject", "subject_type", "subject_id"),
        Index("ix_pmo_audit_status", "status"),
        Index("ix_pmo_audit_tier", "tier"),
        Index("ix_pmo_audit_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    agent: Mapped[str] = mapped_column(String(64))
    trigger: Mapped[str] = mapped_column(String(16))
    subject_type: Mapped[str] = mapped_column(String(64))
    subject_id: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(default=1)
    attempt: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(16))
    tier: Mapped[str | None] = mapped_column(String(8))
    signals: Mapped[Any | None] = mapped_column(JSON)
    output: Mapped[Any | None] = mapped_column(JSON)
    action_taken: Mapped[Any | None] = mapped_column(JSON)
    human_override: Mapped[Any | None] = mapped_column(JSON)
    model: Mapped[str | None] = mapped_column(String(100))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    # Per-call API costs are fractions of a cent, so they are stored to 6 places (not `Money`).
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6, asdecimal=True))
    error: Mapped[str | None] = mapped_column(Text)
    supersedes_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{AUDIT_TABLE}.id", name="fk_pmo_audit_supersedes"), index=True
    )
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{USERS_TABLE}.id", name="fk_pmo_audit_actor_user"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AppendOnlyError(RuntimeError):
    """An attempt to change or delete an audit row. Record a superseding row instead."""


def _refuse(*_args: Any) -> None:
    raise AppendOnlyError(f"{AUDIT_TABLE} is append-only: record a superseding row instead")


event.listen(AuditDecision, "before_update", _refuse)
event.listen(AuditDecision, "before_delete", _refuse)


@event.listens_for(Session, "do_orm_execute")
def _refuse_bulk_changes(state: ORMExecuteState) -> None:
    """Bulk `update()` and `delete()` skip the mapper hooks above, so refuse them here. Attached
    to the `Session` class, so every session is covered, not just one sessionmaker's."""
    statement = state.statement
    # A mapped statement holds an annotated copy of the table, so match on the name.
    if isinstance(statement, Update | Delete) and statement.table.name == AUDIT_TABLE:
        _refuse()


SEED_RUNS_TABLE = table_name("pmo_seed_runs")


class SeedRun(Base):
    """One row per demo-data seed run that wrote history rows (item 9.1), added in the same
    transaction. `run` is the id those history rows carry in `action_taken["seed_run"]`; the
    newest row by id is the current run (`app.audit.current_seed_run`), so finding it never reads
    the audit table."""

    __tablename__ = SEED_RUNS_TABLE
    __table_args__ = (UniqueConstraint("run", name="uq_pmo_seed_runs_run"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
