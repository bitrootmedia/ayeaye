"""Intake: a pasted list, sorted into tasks — and how often each came up.

    users ──► intake_mentions ◄── tasks

Intake itself stores nothing: the pasted text is proposed against and then
thrown away, and what it creates are ordinary tasks and ordinary comments.
The one thing it remembers is **that a line pointed at a task**, every time
it did — created from it, commented on because of it, or acknowledged as
"yes, that one again". Counting those rows is how the screen can say "you
have brought this up four times now", which nothing else in the schema could
answer: a comment doesn't know why it was written.

Personal, like a spark: `user_id` is whose list it was, every read filters
on it, and nobody else ever sees the count.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

MAX_LINE_LENGTH = 2000


class IntakeMention(Base):
    __tablename__ = "intake_mentions"
    __table_args__ = (
        # The only question ever asked of this table: "how many times has
        # this person brought up these tasks?"
        Index("ix_intake_mentions_user_task", "user_id", "task_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()")
    )
    # CASCADE both ways: a count about a person who left, or a task that was
    # deleted, answers nothing.
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # The words as pasted, so "you said this before" can show how.
    line: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
