from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from downcroc.store.db.models.accounts import AccountRow
from downcroc.store.db.models.messages import AttachmentRow, MessageRow, ThreadRow
from downcroc.store.repositories.messages.signals import keep_signal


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


class MessagePruneMixin:
    _sessions: sessionmaker[Session]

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
            removed = session.execute(
                select(
                    MessageRow.thread_id, MessageRow.is_dsn, MessageRow.reply_state
                ).where(MessageRow.id.in_(message_ids))
            ).all()
            signals: dict[str, tuple[bool, bool]] = {}
            for thread_id, is_dsn, reply_state in removed:
                if thread_id is None:
                    continue
                replied, bounced = signals.get(thread_id, (False, False))
                signals[thread_id] = (
                    replied or reply_state in {"confirmed", "probable"},
                    bounced or bool(is_dsn),
                )
            thread_ids = {thread_id for thread_id, _, _ in removed if thread_id}
            result = session.execute(
                delete(MessageRow).where(MessageRow.id.in_(message_ids))
            )
            for thread_id in thread_ids:
                thread = session.get(ThreadRow, thread_id)
                if thread is None:
                    continue
                replied, bounced = signals.get(thread_id, (False, False))
                if replied or bounced:
                    keep_signal(session, thread.root_message_id, replied, bounced)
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
