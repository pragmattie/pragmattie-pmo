"""Ethics reviews at the approval and go-ahead gates (item 8.4).

`ethics_reviews` is append-only: every step of a seat's life is one new row, never changed
afterwards. A row is one of:

- `review`: an ethics review of the subject at a gate, pass 1 (the review) or 2 (the one
  re-review), with its outcome (`no_objection` or `objections`) and each objection's point and
  what to change. `reviewer` is `simulated` (the simulated ethics reviewer; no user, never a
  person), `person` (a user with the ethics reviewer role) or `sponsor` (the sponsor, in the
  reviewer's place, when there is no ethics reviewer and the agent can't act).
- `answer`: the project manager's answer to one objection of a pass-1 review: a change made, or
  a reason it stands.
- `overrule`: the sponsor overruling one objection still open after the re-review, with a
  written reason.

`inputs_hash` is the SHA-256 of the subject's inputs (value case, readiness check, risks and
plan) when the row was written, so a change of inputs after a review round has ended starts a new
round (one review and one re-review each).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Index, String, column
from sqlalchemy.orm import Mapped, mapped_column

from app.migrations_filter import table_name
from app.models.base import Base, utcnow
from app.models.intake import LONG_TEXT_MAX

ETHICS_REVIEWS_TABLE = table_name("ethics_reviews")
USERS_TABLE = table_name("users")

REVIEW, ANSWER, OVERRULE = "review", "answer", "overrule"
KINDS = (REVIEW, ANSWER, OVERRULE)
SIMULATED, PERSON, SPONSOR = "simulated", "person", "sponsor"
REVIEWERS = (SIMULATED, PERSON, SPONSOR)
NO_OBJECTION, OBJECTIONS = "no_objection", "objections"
OUTCOMES = (NO_OBJECTION, OBJECTIONS)
CHANGED, STANDS = "changed", "stands"
ANSWERS = (CHANGED, STANDS)
SUBJECT_TYPES = ("request", "project")
KEY_MAX = 16


class EthicsReview(Base):
    __tablename__ = ETHICS_REVIEWS_TABLE
    __table_args__ = (
        CheckConstraint(column("kind").in_(KINDS), name="ck_ethics_reviews_kind"),
        CheckConstraint(
            column("subject_type").in_(SUBJECT_TYPES), name="ck_ethics_reviews_subject_type"
        ),
        # The simulated reviewer is never a person: its rows name no user.
        CheckConstraint(
            "reviewer IS NULL OR reviewer <> 'simulated' OR actor_user_id IS NULL",
            name="ck_ethics_reviews_simulated_actor",
        ),
        Index("ix_ethics_reviews_subject", "subject_type", "subject_id", "gate_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    gate_id: Mapped[str] = mapped_column(String(64))
    subject_type: Mapped[str] = mapped_column(String(16))
    subject_id: Mapped[int]
    kind: Mapped[str] = mapped_column(String(16))
    inputs_hash: Mapped[str] = mapped_column(String(64))
    # A review: its pass (1 or 2), who reviewed, the outcome and the objections.
    pass_number: Mapped[int | None]
    reviewer: Mapped[str | None] = mapped_column(String(16))
    outcome: Mapped[str | None] = mapped_column(String(16))
    objections: Mapped[Any | None] = mapped_column(JSON)
    # An answer or overrule: the review and the objection it is about.
    review_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{ETHICS_REVIEWS_TABLE}.id", name="fk_ethics_reviews_review"), index=True
    )
    objection_key: Mapped[str | None] = mapped_column(String(KEY_MAX))
    answer: Mapped[str | None] = mapped_column(String(16))
    # The answer's text, or the overrule's reason.
    text: Mapped[str | None] = mapped_column(String(LONG_TEXT_MAX))
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{USERS_TABLE}.id", name="fk_ethics_reviews_actor"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
