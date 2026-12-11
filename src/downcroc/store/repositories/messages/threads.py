from __future__ import annotations

import json

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from downcroc.domain.errors import ThreadNotFound
from downcroc.domain.messages import MessageSummary, Thread, ThreadView
from downcroc.store.db.models.messages import AttachmentRow, MessageRow, ThreadRow
from downcroc.store.db.models.thread_state import ThreadStateRow
from downcroc.store.repositories.messages.query import _message_search, _summary


def _thread(row: ThreadRow) -> Thread:
    return Thread(
        id=row.id,
        root_message_id=row.root_message_id,
        subject=row.subject,
        batch_id=row.batch_id,
        message_count=row.message_count,
        reply_count=row.reply_count,
        first_seen=row.first_seen,
        last_seen=row.last_seen,
    )


def _row_participants(row: MessageRow) -> list[str]:
    try:
        targets = json.loads(row.to_json or "[]")
    except json.JSONDecodeError:
        targets = []
    found: list[str] = []
    for address in (row.from_address, *targets):
        normalized = str(address).strip().lower()
        if normalized and normalized not in found:
            found.append(normalized)
    return found


def _view(
    row: ThreadRow,
    messages: list[MessageRow],
    state_row: ThreadStateRow | None,
) -> ThreadView:
    participants: list[str] = []
    for message in messages:
        for address in _row_participants(message):
            if address not in participants:
                participants.append(address)
    last = messages[-1] if messages else None
    snippet_source = (last.body_text or last.subject) if last else row.subject
    return ThreadView(
        thread=_thread(row),
        participants=tuple(participants),
        last_from=last.from_address if last else None,
        last_from_name=last.from_name if last else None,
        last_message_at=last.date if last else row.last_seen,
        snippet=snippet_source[:280],
        account_id=messages[0].account_id if messages else None,
        read=bool(state_row and state_row.read_at),
        handled=bool(state_row and state_row.handled_at),
    )


def _thread_search(q: str):
    needle = f"%{q.strip()[:200].lower()}%"
    return or_(
        ThreadRow.subject.ilike(needle),
        ThreadRow.id.in_(
            select(MessageRow.thread_id).where(
                MessageRow.thread_id.is_not(None), _message_search(q)
            )
        ),
    )


class ThreadQueryMixin:
    _sessions: sessionmaker[Session]

    def list_threads(
        self,
        *,
        account_id: str | None = None,
        batch_id: str | None = None,
        q: str | None = None,
        limit: int = 100,
        offset: int = 0,
        newest_first: bool = True,
    ) -> list[Thread]:
        query = select(ThreadRow)
        if account_id is not None:
            query = query.where(
                ThreadRow.id.in_(
                    select(MessageRow.thread_id).where(
                        MessageRow.account_id == account_id,
                        MessageRow.thread_id.is_not(None),
                    )
                )
            )
        if batch_id is not None:
            query = query.where(ThreadRow.batch_id == batch_id)
        if q:
            query = query.where(_thread_search(q))
        if newest_first:
            query = query.order_by(ThreadRow.last_seen.desc(), ThreadRow.id.desc())
        else:
            query = query.order_by(ThreadRow.last_seen.asc(), ThreadRow.id.asc())
        query = query.limit(limit).offset(offset)
        with self._sessions() as session:
            return [_thread(row) for row in session.execute(query).scalars()]

    def count_threads(
        self,
        *,
        account_id: str | None = None,
        batch_id: str | None = None,
        q: str | None = None,
    ) -> int:
        query = select(func.count()).select_from(ThreadRow)
        if account_id is not None:
            query = query.where(
                ThreadRow.id.in_(
                    select(MessageRow.thread_id).where(
                        MessageRow.account_id == account_id,
                        MessageRow.thread_id.is_not(None),
                    )
                )
            )
        if batch_id is not None:
            query = query.where(ThreadRow.batch_id == batch_id)
        if q:
            query = query.where(_thread_search(q))
        with self._sessions() as session:
            return int(session.scalar(query) or 0)

    def list_thread_views(
        self,
        *,
        account_id: str | None = None,
        batch_id: str | None = None,
        q: str | None = None,
        newest_first: bool = True,
        offset: int = 0,
        limit: int = 100,
        state: str = "all",
    ) -> tuple[list[ThreadView], int]:
        def filtered(query):
            if account_id is not None:
                query = query.where(
                    ThreadRow.id.in_(
                        select(MessageRow.thread_id).where(
                            MessageRow.account_id == account_id,
                            MessageRow.thread_id.is_not(None),
                        )
                    )
                )
            if batch_id is not None:
                query = query.where(ThreadRow.batch_id == batch_id)
            if q:
                query = query.where(_thread_search(q))
            if state == "unread":
                query = query.where(ThreadStateRow.read_at.is_(None))
            elif state == "handled":
                query = query.where(ThreadStateRow.handled_at.is_not(None))
            return query

        joined = filtered(
            select(ThreadRow, ThreadStateRow).outerjoin(
                ThreadStateRow, ThreadStateRow.thread_id == ThreadRow.id
            )
        )
        total_query = filtered(
            select(func.count())
            .select_from(ThreadRow)
            .outerjoin(ThreadStateRow, ThreadStateRow.thread_id == ThreadRow.id)
        )
        if newest_first:
            joined = joined.order_by(ThreadRow.last_seen.desc(), ThreadRow.id.desc())
        else:
            joined = joined.order_by(ThreadRow.last_seen.asc(), ThreadRow.id.asc())
        joined = joined.limit(limit).offset(offset)
        with self._sessions() as session:
            total = int(session.scalar(total_query) or 0)
            page = [(row, state) for row, state in session.execute(joined).all()]
            if not page:
                return [], total
            ids = [row.id for row, _state in page]
            messages = session.scalars(
                select(MessageRow)
                .where(MessageRow.thread_id.in_(ids))
                .order_by(MessageRow.thread_id, MessageRow.date, MessageRow.id)
            ).all()
        grouped: dict[str, list[MessageRow]] = {}
        for message in messages:
            grouped.setdefault(message.thread_id or "", []).append(message)
        views = [
            _view(row, grouped.get(row.id, []), state_row) for row, state_row in page
        ]
        return views, total

    def thread_view(self, thread_id: str) -> ThreadView:
        with self._sessions() as session:
            row = session.get(ThreadRow, thread_id)
            if row is None:
                raise ThreadNotFound(f"no thread {thread_id}")
            state_row = session.get(ThreadStateRow, thread_id)
            messages = session.scalars(
                select(MessageRow)
                .where(MessageRow.thread_id == thread_id)
                .order_by(MessageRow.date, MessageRow.id)
            ).all()
            return _view(row, list(messages), state_row)

    def get_thread(self, thread_id: str) -> tuple[Thread, list[MessageSummary]]:
        count = (
            select(func.count())
            .select_from(AttachmentRow)
            .where(AttachmentRow.message_id == MessageRow.id)
            .scalar_subquery()
        )
        with self._sessions() as session:
            row = session.get(ThreadRow, thread_id)
            if row is None:
                raise ThreadNotFound(f"no thread {thread_id}")
            messages = session.execute(
                select(MessageRow, count.label("attachment_count"))
                .where(MessageRow.thread_id == thread_id)
                .order_by(MessageRow.date, MessageRow.id)
            ).all()
            return _thread(row), [_summary(item, total) for item, total in messages]

    def find_thread_by_root(self, root_message_id: str) -> Thread | None:
        with self._sessions() as session:
            row = session.scalar(
                select(ThreadRow).where(ThreadRow.root_message_id == root_message_id)
            )
            return None if row is None else _thread(row)
