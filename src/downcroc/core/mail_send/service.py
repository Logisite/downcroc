from __future__ import annotations

import json
import mimetypes
from dataclasses import dataclass
from datetime import UTC, datetime

from downcroc.api.schemas.mail import MailPreview, MailSend
from downcroc.core.accounts.eligibility import AccountEligibility
from downcroc.core.bootstrap import Services
from downcroc.core.dispatch.eligibility import inside_window
from downcroc.core.mail_send.errors import (
    HoldActive,
    IdempotencyConflict,
    MailRejected,
    MailSuppressed,
    QuotaExhausted,
    WindowClosed,
)
from downcroc.core.outbound.jobs.create import require_usable
from downcroc.domain.accounts import Account
from downcroc.domain.errors import (
    AccountNotFound,
    InvalidAccount,
    JobNotFound,
    MessageNotFound,
)
from downcroc.domain.jobs import Job
from downcroc.domain.messages import Message
from downcroc.mail.mime.builder import OutgoingAttachment
from downcroc.runtime.logging.setup import EventLogger


@dataclass(frozen=True)
class SendResult:
    job: Job
    idempotent: bool


class MailService:
    """One browser send path that reuses the existing outbound pipeline."""

    def __init__(self, services: Services, log: EventLogger) -> None:
        self._services = services
        self._log = log

    async def send(self, body: MailSend) -> SendResult:
        fingerprint = _fingerprint(body)
        existing = self._services.jobs.get_by_client_request_id(body.client_request_id)
        if existing is not None:
            previous = _previous_fingerprint(existing.vars_json)
            if previous != fingerprint:
                raise IdempotencyConflict(
                    "client_request_id was used for a different message"
                )
            self._log.info(
                "mail.idempotent_hit",
                job=existing.id,
                request=body.client_request_id,
            )
            return SendResult(job=existing, idempotent=True)

        reply = self._resolve_reply(body)
        account = self._account(body, reply)
        recipient = _recipient(body, reply, account)
        self._assert_sendable(account, recipient, is_reply=body.thread_id is not None)
        self._assert_send_ready(account, recipient, body, reply)
        attachments = self._attachments(body.attachment_ids)

        self._log.info(
            "mail.send_requested",
            thread=body.thread_id,
            account=account.id,
            send_now=body.send_now,
        )
        job = self._services.outbound.create(
            account_id=account.id,
            recipient=recipient,
            recipient_name=body.recipient_name,
            subject=_subject(body, reply),
            text=body.text,
            html=body.html,
            batch_id="manual",
            client_request_id=body.client_request_id,
            cc=tuple(_cc_addresses(body, reply, account, recipient)),
            bcc=tuple(_normalize(item) for item in body.bcc),
            in_reply_to=reply.in_reply_to if reply else None,
            references=reply.references if reply else (),
            thread_root_job_id=reply.thread_root_job_id if reply else None,
            parent_job_id=reply.parent_job_id if reply else None,
            attachments=attachments,
            vars_json=json.dumps({"request_fingerprint": fingerprint}, sort_keys=True),
        )
        if reply is not None:
            self._log.info(
                "mail.reply_resolved",
                thread=body.thread_id,
                account=account.id,
                recipient=recipient,
                parent_job=reply.parent_job_id,
            )
        if body.send_now:
            self._services.holds.ensure_can_send(
                job_id=job.id,
                account_id=job.account_id,
                batch_id=None,
            )
            job = await self._services.outbound.send(job.id)
        return SendResult(job=job, idempotent=False)

    # -- reply resolution --------------------------------------------------

    def _resolve_reply(self, body: MailSend):
        if body.thread_id is None:
            return None
        thread, summaries = self._services.messages.get_thread(body.thread_id)
        inbound = _last_inbound(summaries, self._services.messages)
        if inbound is None:
            return _Reply(
                recipient=None,
                parent_job_id=None,
                thread_root_job_id=None,
                in_reply_to=None,
                references=(),
                account_id=None,
                subject=thread.subject,
            )
        parent_job_id = inbound.job_id
        parent = None
        if parent_job_id is not None:
            try:
                parent = self._services.jobs.get(parent_job_id)
            except JobNotFound:
                parent = None
        in_reply_to = inbound.message_id or (parent.message_id if parent else None)
        references = tuple(inbound.references) + (
            (inbound.message_id,) if inbound.message_id else ()
        )
        root = (parent.thread_root_job_id or parent.id) if parent is not None else None
        account_id = inbound.account_id or (parent.account_id if parent else None)
        return _Reply(
            recipient=inbound.from_address,
            parent_job_id=parent_job_id,
            thread_root_job_id=root,
            in_reply_to=in_reply_to,
            references=references,
            account_id=account_id,
            subject=thread.subject,
            own_addresses=_own_addresses(inbound),
            participants=_participants(inbound),
        )

    def _account(self, body: MailSend, reply) -> Account:
        account_id = body.account_id or (reply.account_id if reply else None)
        if account_id is None:
            raise MailRejected("account_id is required for new mail")
        account = self._services.accounts.get(account_id)
        return account

    def _assert_sendable(
        self, account: Account, recipient: str, *, is_reply: bool = False
    ) -> None:
        self._services.vault.ensure_unlocked()
        if account.paused_at is not None:
            raise HoldActive("the account is paused")
        require_usable(account)
        eligibility = AccountEligibility(self._services.policy, self._services.presence)
        if not eligibility.sendable(account):
            raise MailRejected("the account cannot send right now")
        if not is_reply:
            suppressed = {
                address.casefold()
                for address in self._services.messages.suppressed_addresses(account.id)
            }
            if recipient.casefold() in suppressed:
                raise MailSuppressed("the recipient is suppressed")

    def _assert_send_ready(
        self,
        account: Account,
        recipient: str,
        body: MailSend,
        reply,
    ) -> None:
        holds = self._services.holds.holds(account_id=account.id)
        if holds:
            raise HoldActive("sending is paused")
        policy = self._services.policy.effective(account)
        day = datetime.now(UTC).date().isoformat()
        available = self._services.quota.available(
            account.id, day, policy.daily_allowance
        )
        if available <= 0:
            raise QuotaExhausted("the account has no quota left today")
        if not inside_window(policy, datetime.now(UTC)):
            raise WindowClosed("the send window is closed right now")

    def _attachments(self, ids: list[str]) -> tuple[OutgoingAttachment, ...]:
        parts: list[OutgoingAttachment] = []
        for attachment_id in ids:
            payload = self._services.content.read_bytes(attachment_id)
            filename = attachment_id.rsplit("/", 1)[-1].split("-", 1)[-1]
            content_type = (
                mimetypes.guess_type(filename)[0] or "application/octet-stream"
            )
            parts.append(
                OutgoingAttachment(
                    filename=filename,
                    content_type=content_type,
                    payload=payload,
                )
            )
        return tuple(parts)

    async def preview(self, body: MailPreview) -> dict[str, object]:
        reply = self._resolve_reply(body)  # type: ignore[arg-type]
        account = self._preview_account(body, reply)
        recipient = _recipient(body, reply, account)  # type: ignore[arg-type]
        subject = _subject(body, reply)  # type: ignore[arg-type]
        attachments = self._attachments(body.attachment_ids)
        cc = tuple(_cc_addresses(body, reply, account, recipient))  # type: ignore[arg-type]
        blockers = self._preview_blockers(account, recipient, body, reply)
        eta = None
        if account is not None:
            eta = self._services.capacity.selection(
                1,
                account_ids=[account.id],
                pinned=account.id is not None,
            )
        return {
            "subject": subject,
            "text": body.text,
            "html": body.html,
            "recipient": recipient,
            "cc": list(cc),
            "bcc": [_normalize(item) for item in body.bcc],
            "attachments": [
                {
                    "filename": item.filename,
                    "content_type": item.content_type,
                    "size": len(item.payload),
                    "inline": item.inline,
                    "content_id": item.content_id,
                }
                for item in attachments
            ],
            "warnings": [],
            "blockers": [b.model_dump() for b in blockers],
            "eta": eta,
            "in_reply_to": reply.in_reply_to if reply else None,
            "references": list(reply.references) if reply else [],
            "thread_root_job_id": reply.thread_root_job_id if reply else None,
            "parent_job_id": reply.parent_job_id if reply else None,
        }

    def _preview_account(self, body: MailPreview, reply) -> Account | None:
        account_id = body.account_id or (reply.account_id if reply else None)
        if account_id is None:
            return None
        try:
            return self._services.accounts.get(account_id)
        except AccountNotFound, InvalidAccount:
            return None

    def _preview_blockers(
        self, account: Account | None, recipient: str, body: MailPreview, reply
    ) -> list:
        blockers: list = []
        if self._services.vault.status().state != "unlocked":
            blockers.append(
                _blocker("vault_locked", "unlock the vault before sending", "unlock")
            )
        if account is None:
            blockers.append(_blocker("account_state", "no sending account", "accounts"))
            return blockers
        if account.paused_at is not None:
            blockers.append(_blocker("hold_active", "the account is paused", "resume"))
        if account.archived_at is not None:
            blockers.append(
                _blocker("account_state", "the account is archived", "unarchive")
            )
        if account.status.value != "connected":
            blockers.append(
                _blocker("account_state", "connect the account first", "connect")
            )
        if self._services.holds.service_state().paused:
            blockers.append(_blocker("hold_active", "sending is paused", "resume"))
        if self._services.holds.holds(account_id=account.id):
            blockers.append(_blocker("hold_active", "sending is paused", "resume"))
        policy = self._services.policy.effective(account)
        day = datetime.now(UTC).date().isoformat()
        available = self._services.quota.available(
            account.id, day, policy.daily_allowance
        )
        if available <= 0:
            blockers.append(
                _blocker("quota_exhausted", "no quota left today", "policy")
            )
        if not inside_window(policy, datetime.now(UTC)):
            blockers.append(
                _blocker("window_closed", "the send window is closed", "policy")
            )
        return blockers


@dataclass(frozen=True)
class _Reply:
    recipient: str | None
    parent_job_id: str | None
    thread_root_job_id: str | None
    in_reply_to: str | None
    references: tuple[str, ...]
    account_id: str | None
    subject: str
    own_addresses: tuple[str, ...] = ()
    participants: tuple[str, ...] = ()


def _blocker(code: str, message: str, next_step: str | None = None):
    from downcroc.api.schemas.actions import BlockerOut

    return BlockerOut(code=code, message=message, next_step=next_step)


def _last_inbound(summaries, messages) -> Message | None:
    found: Message | None = None
    for summary in summaries:
        if summary.is_dsn:
            continue
        try:
            message = messages.get_message(summary.id)
        except MessageNotFound:
            continue
        found = message
    return found


def _recipient(body: MailSend, reply, account: Account) -> str:
    if body.recipient:
        return _normalize(body.recipient)
    if reply is not None and reply.recipient:
        return _normalize(reply.recipient)
    raise MailRejected("recipient is required")


def _subject(body: MailSend, reply) -> str:
    if body.subject and body.subject.strip():
        return body.subject.strip()
    if reply is not None:
        subject = reply.subject.strip()
        if subject.lower().startswith("re:"):
            return subject
        return f"Re: {subject}" if subject else "Re:"
    raise MailRejected("subject is required for new mail")


def _own_addresses(message: Message) -> tuple[str, ...]:
    found = {message.from_address.casefold()}
    found.update(address.casefold() for address in message.to)
    return tuple(found)


def _participants(message: Message) -> tuple[str, ...]:
    found: list[str] = []
    for address in (message.from_address, *message.to):
        normalized = _normalize(address)
        if normalized and normalized not in found:
            found.append(normalized)
    return tuple(found)


def _cc_addresses(
    body: MailSend,
    reply,
    account: Account,
    recipient: str,
) -> list[str]:
    cc = [_normalize(item) for item in body.cc]
    if body.reply_all and reply is not None:
        own = {account.address.casefold(), *reply.own_addresses}
        for address in reply.participants:
            if address.casefold() in own or address == recipient or address in cc:
                continue
            cc.append(address)
    return cc


def _normalize(address: str) -> str:
    return address.strip().lower()


def _fingerprint(body: MailSend) -> str:
    return json.dumps(
        body.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    )


def _previous_fingerprint(vars_json: str) -> str | None:
    try:
        data = json.loads(vars_json or "{}")
    except json.JSONDecodeError:
        return None
    return data.get("request_fingerprint")
