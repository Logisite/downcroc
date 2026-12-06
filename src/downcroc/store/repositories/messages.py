from __future__ import annotations

import json
from dataclasses import dataclass, field

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from downcroc.domain.errors import (
    AttachmentNotFound,
    MessageNotFound,
    ThreadNotFound,
)
from downcroc.domain.messages import (
    Attachment,
    Message,
    MessageSummary,
    Thread,
    ThreadView,
)
from downcroc.store.db.models.accounts import AccountRow
from downcroc.store.db.models.messages import (
    AttachmentRow,
    MessageRow,
    ThreadRow,
)
from downcroc.store.db.models.thread_state import ThreadStateRow
from downcroc.store.repositories.message_inbound import (
    InboundMixin,
    IngestResult,
)

__all__ = ["IngestResult", "MessageRepo", "PrunableMail"]


@dataclass(frozen=True)
class PrunableMail:
    message_id: str
    thread_id: str | None
    bytes: int
    attachment_paths: tuple[str, ...] = field(default_factory=tuple)


@dataclass
class _MailAccumulator:
    thread_id: str | None
    bytes: int
    attachment_paths: list[str] = field(default_factory=list)


def _summary(row: MessageRow, attachment_count: int) -> MessageSummary:
    return MessageSummary(
        id=row.id,
        account_id=row.account_id,
        folder=row.folder,
        uid=row.uid,
        message_id=row.message_id,
        subject=row.subject,
        from_address=row.from_address,
        from_name=row.from_name,
        date=row.date,
        size=row.size,
        is_dsn=row.is_dsn,
        reply_state=row.reply_state,
        thread_id=row.thread_id,
        job_id=row.job_id,
        ingested_at=row.ingested_at,
        attachment_count=attachment_count,
    )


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


def _attachment(row: AttachmentRow) -> Attachment:
    return Attachment(
        id=row.id,
        message_id=row.message_id,
        filename=row.filename,
        content_type=row.content_type,
        size=row.size,
        path=row.path,
        hash=row.hash,
        inline=row.inline,
        content_id=row.content_id,
    )


class MessageRepo(InboundMixin):
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def list_messages(
        self,
        *,
        account_id: str | None = None,
        folder: str | None = None,
        thread_id: str | None = None,
        reply_state: str | None = None,
        since: str | None = None,
        until: str | None = None,
        q: str | None = None,
        limit: int = 100,
        offset: int = 0,
        newest_first: bool = False,
    ) -> list[MessageSummary]:
        count = (
            select(func.count())
            .select_from(AttachmentRow)
            .where(AttachmentRow.message_id == MessageRow.id)
            .scalar_subquery()
        )
        query = select(MessageRow, count.label("attachment_count"))
        if account_id is not None:
            query = query.where(MessageRow.account_id == account_id)
        if folder is not None:
            query = query.where(MessageRow.folder == folder)
        if thread_id is not None:
            query = query.where(MessageRow.thread_id == thread_id)
        if reply_state is not None:
            query = query.where(MessageRow.reply_state == reply_state)
        if since is not None:
            query = query.where(MessageRow.date >= since)
        if until is not None:
            query = query.where(MessageRow.date <= until)
        if q:
            query = query.where(_message_search(q))
        order = (
            (MessageRow.date.desc(), MessageRow.id.desc())
            if newest_first
            else (MessageRow.date, MessageRow.id)
        )
        query = query.order_by(*order)
        query = query.limit(limit).offset(offset)
        with self._sessions() as session:
            rows = session.execute(query).all()
            return [_summary(row, count) for row, count in rows]

    def count_messages(
        self,
        *,
        account_id: str | None = None,
        folder: str | None = None,
        thread_id: str | None = None,
        reply_state: str | None = None,
        since: str | None = None,
        until: str | None = None,
        q: str | None = None,
    ) -> int:
        query = select(func.count()).select_from(MessageRow)
        if account_id is not None:
            query = query.where(MessageRow.account_id == account_id)
        if folder is not None:
            query = query.where(MessageRow.folder == folder)
        if thread_id is not None:
            query = query.where(MessageRow.thread_id == thread_id)
        if reply_state is not None:
            query = query.where(MessageRow.reply_state == reply_state)
        if since is not None:
            query = query.where(MessageRow.date >= since)
        if until is not None:
            query = query.where(MessageRow.date <= until)
        if q:
            query = query.where(_message_search(q))
        with self._sessions() as session:
            return int(session.scalar(query) or 0)

    def get_message(self, message_id: str) -> Message:
        with self._sessions() as session:
            row = session.get(MessageRow, message_id)
            if row is None:
                raise MessageNotFound(f"no message {message_id}")
            attachments = session.execute(
                select(AttachmentRow)
                .where(AttachmentRow.message_id == message_id)
                .order_by(AttachmentRow.id)
            ).scalars()
            return Message(
                id=row.id,
                account_id=row.account_id,
                folder=row.folder,
                uid=row.uid,
                uidvalidity=row.uidvalidity,
                message_id=row.message_id,
                in_reply_to=row.in_reply_to,
                references=tuple(json.loads(row.references_json)),
                subject=row.subject,
                from_address=row.from_address,
                from_name=row.from_name,
                to=tuple(json.loads(row.to_json)),
                date=row.date,
                size=row.size,
                is_dsn=row.is_dsn,
                reply_state=row.reply_state,
                thread_id=row.thread_id,
                job_id=row.job_id,
                body_text=row.body_text,
                body_html=row.body_html,
                body_truncated=row.body_truncated,
                ingested_at=row.ingested_at,
                attachments=tuple(_attachment(item) for item in attachments),
            )

    def get_attachment(self, message_id: str, attachment_id: str) -> Attachment:
        with self._sessions() as session:
            row = session.get(AttachmentRow, attachment_id)
            if row is None or row.message_id != message_id:
                raise AttachmentNotFound(f"no attachment {attachment_id}")
            return _attachment(row)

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

    def activity_rows(self) -> list[tuple[str, str, bool, str, str | None]]:
        with self._sessions() as session:
            rows = session.execute(
                select(
                    MessageRow.account_id,
                    MessageRow.ingested_at,
                    MessageRow.is_dsn,
                    MessageRow.reply_state,
                    MessageRow.job_id,
                )
            )
            return [(row[0], row[1], bool(row[2]), row[3], row[4]) for row in rows]

    def prunable_mail(self, cutoff: str) -> list[PrunableMail]:
        found: dict[str, _MailAccumulator] = {}
        with self._sessions() as session:
            rows = session.execute(
                select(MessageRow, AttachmentRow)
                .outerjoin(AttachmentRow, AttachmentRow.message_id == MessageRow.id)
                .where(MessageRow.ingested_at < cutoff)
            ).all()
            for message, attachment in rows:
                item = found.setdefault(
                    message.id,
                    _MailAccumulator(
                        thread_id=message.thread_id,
                        bytes=len(message.body_text or "")
                        + len(message.body_html or ""),
                    ),
                )
                if attachment is not None:
                    item.bytes += attachment.size
                    item.attachment_paths.append(attachment.path)
        return [
            PrunableMail(
                message_id=message_id,
                thread_id=item.thread_id,
                bytes=item.bytes,
                attachment_paths=tuple(item.attachment_paths),
            )
            for message_id, item in found.items()
        ]

    def prunable_self(self, account_id: str | None = None) -> list[PrunableMail]:
        """Inbox rows that are copies of mail sent by one of our accounts."""
        accounts = select(AccountRow.address)
        query = (
            select(MessageRow, AttachmentRow)
            .outerjoin(AttachmentRow, AttachmentRow.message_id == MessageRow.id)
            .where(
                MessageRow.folder == "INBOX",
                MessageRow.from_address.in_(accounts),
                MessageRow.job_id.is_(None),
                MessageRow.reply_state == "none",
                MessageRow.is_dsn.is_(False),
            )
        )
        if account_id is not None:
            query = query.where(MessageRow.account_id == account_id)
        found: dict[str, _MailAccumulator] = {}
        with self._sessions() as session:
            for message, attachment in session.execute(query).all():
                item = found.setdefault(
                    message.id,
                    _MailAccumulator(
                        thread_id=message.thread_id,
                        bytes=len(message.body_text or "")
                        + len(message.body_html or ""),
                    ),
                )
                if attachment is not None:
                    item.bytes += attachment.size
                    item.attachment_paths.append(attachment.path)
        return [
            PrunableMail(
                message_id=message_id,
                thread_id=item.thread_id,
                bytes=item.bytes,
                attachment_paths=tuple(item.attachment_paths),
            )
            for message_id, item in found.items()
        ]

    def delete_mail(self, message_ids: list[str]) -> int:
        if not message_ids:
            return 0
        with self._sessions.begin() as session:
            thread_ids = set(
                session.scalars(
                    select(MessageRow.thread_id)
                    .where(MessageRow.id.in_(message_ids))
                    .where(MessageRow.thread_id.is_not(None))
                )
            )
            result = session.execute(
                delete(MessageRow).where(MessageRow.id.in_(message_ids))
            )
            for thread_id in thread_ids:
                thread = session.get(ThreadRow, thread_id)
                if thread is None:
                    continue
                remaining = session.execute(
                    select(MessageRow.is_dsn, MessageRow.reply_state).where(
                        MessageRow.thread_id == thread_id
                    )
                ).all()
                if not remaining:
                    session.delete(thread)
                    continue
                thread.message_count = len(remaining)
                thread.reply_count = sum(
                    1 for _, state in remaining if state == "confirmed"
                )
            return int(result.rowcount or 0)


def _message_search(q: str):
    needle = f"%{q.strip()[:200].lower()}%"
    return or_(
        MessageRow.subject.ilike(needle),
        MessageRow.from_address.ilike(needle),
        MessageRow.from_name.ilike(needle),
        MessageRow.to_json.ilike(needle),
        MessageRow.body_text.ilike(needle),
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
