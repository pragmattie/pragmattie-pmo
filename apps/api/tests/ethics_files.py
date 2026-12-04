"""A helper for tests about something else that pass a gate the ethics review seat (item 8.4)
covers: high-impact AI work needs a review recorded first."""

from sqlalchemy.orm import Session

from app import ethics
from app.db import engine


def add_clear_review(subject_type: str, subject_id: int) -> None:
    """A no-objection review by an ethics reviewer, straight into the database, when the seat
    needs one."""
    with Session(engine) as session:
        row = ethics.subject_row(session, subject_type, subject_id)
        found = ethics.seat(session, subject_type, row)
        if found.needs_review:
            ethics.record_review(
                session, found, reviewer="person", actor_user_id=None, objections=[], audit=False
            )
            session.commit()
