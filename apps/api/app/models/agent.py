"""The agent registry's off switches (item 8.3).

`agent_switches`: one row per agent an admin has switched, by name (`UNIQUE(name)`): whether it is
on, the reason, who switched it and when. An agent with no row is on. The row is updated in place;
every change is also an audit row (agent `agent_registry`) with the person, the reason and before
and after, so the history is in the audit log. The switch only turns an agent off: the autonomy
policy's `enabled: false` wins whatever the row says.
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.migrations_filter import table_name
from app.models.base import Base, utcnow

SWITCHES_TABLE = table_name("agent_switches")
USERS_TABLE = table_name("users")
NAME_MAX = 64
REASON_MIN = 10
REASON_MAX = 500


class AgentSwitch(Base):
    __tablename__ = SWITCHES_TABLE
    __table_args__ = (
        UniqueConstraint("name", name="uq_agent_switches_name"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(NAME_MAX))
    # `on` is a reserved word in MySQL, so the column is `switched_on`.
    switched_on: Mapped[bool]
    reason: Mapped[str] = mapped_column(String(REASON_MAX))
    changed_by: Mapped[int] = mapped_column(
        ForeignKey(f"{USERS_TABLE}.id", name="fk_agent_switches_changed_by"), index=True
    )
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
