from __future__ import annotations

import json

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from downcroc.domain.errors import AttachmentNotFound, MessageNotFound
from downcroc.domain.messages import Attachment, Message, MessageSummary
from downcroc.store.db.models.messages import AttachmentRow, MessageRow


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


def _message_search(q: str):
    needle = f"%{q.strip()[:200].lower()}%"
    return or_(
        MessageRow.subject.ilike(needle),
        MessageRow.from_address.ilike(needle),
        MessageRow.from_name.ilike(needle),
        MessageRow.to_json.ilike(needle),
        MessageRow.body_text.ilike(needle),
    )


class MessageQueryMixin:
    _sessions: sessionmaker[Session]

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
