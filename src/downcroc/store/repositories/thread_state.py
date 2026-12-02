from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from downcroc.runtime.clock import utc_now
from downcroc.store.db.models.thread_state import ThreadStateRow


class ThreadStateRepo:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def get(self, thread_id: str) -> ThreadStateRow | None:
        with self._sessions() as session:
            return session.get(ThreadStateRow, thread_id)

    def set(self, thread_id: str, read: bool | None, handled: bool | None) -> None:
        now = utc_now()
        with self._sessions.begin() as session:
            row = session.get(ThreadStateRow, thread_id)
            if row is None:
                row = ThreadStateRow(thread_id=thread_id)
                session.add(row)
            if read is not None:
                row.read_at = now if read else None
            if handled is not None:
                row.handled_at = now if handled else None

    def read(self, thread_id: str) -> bool:
        row = self.get(thread_id)
        return bool(row and row.read_at)

    def handled(self, thread_id: str) -> bool:
        row = self.get(thread_id)
        return bool(row and row.handled_at)

    def states(self, thread_ids: list[str]) -> dict[str, tuple[bool, bool]]:
        if not thread_ids:
            return {}
        with self._sessions() as session:
            rows = session.scalars(
                select(ThreadStateRow).where(ThreadStateRow.thread_id.in_(thread_ids))
            )
            return {
                row.thread_id: (bool(row.read_at), bool(row.handled_at)) for row in rows
            }
