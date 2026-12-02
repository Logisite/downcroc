from __future__ import annotations

from sqlalchemy import Text
from sqlalchemy.orm import Mapped, mapped_column

from downcroc.store.db.models.base import Base


class ThreadStateRow(Base):
    __tablename__ = "thread_state"

    thread_id: Mapped[str] = mapped_column(Text, primary_key=True)
    read_at: Mapped[str | None] = mapped_column(Text)
    handled_at: Mapped[str | None] = mapped_column(Text)
