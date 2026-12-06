from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from downcroc.api.schemas.mail import MailPreview, MailSend
from downcroc.core.accounts.eligibility import AccountEligibility
from downcroc.core.bootstrap import Services
from downcroc.core.dispatch.eligibility import inside_window
from downcroc.core.mail_send.attachments import materialize_attachments
from downcroc.core.mail_send.errors import (
    HoldActive,
    IdempotencyConflict,
    MailRejected,
    MailSuppressed,
    QuotaExhausted,
    WindowClosed,
)
from downcroc.core.mail_send.preview import blocker, send_blockers
from downcroc.core.mail_send.reply import cc_addresses, normalize_address, resolve_reply
from downcroc.core.outbound.jobs.create import require_usable
from downcroc.domain.accounts import Account
from downcroc.domain.errors import AccountNotFound, InvalidAccount
from downcroc.domain.jobs import Job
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

        reply = (
            resolve_reply(self._services, body.thread_id) if body.thread_id else None
        )
        account = self._account(body, reply)
        recipient = _recipient(body, reply, account)
        self._assert_sendable(account, recipient, is_reply=body.thread_id is not None)
        self._assert_send_ready(account, recipient, body, reply)
        attachments = materialize_attachments(
            self._services.content, body.attachment_ids
        )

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
            cc=tuple(cc_addresses(body, reply, account, recipient)),
            bcc=tuple(normalize_address(item) for item in body.bcc),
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

    async def preview(self, body: MailPreview) -> dict[str, object]:
        reply = (
            resolve_reply(self._services, body.thread_id) if body.thread_id else None
        )
        account = self._preview_account(body, reply)
        recipient = _preview_recipient(body, reply)
        subject = _preview_subject(body, reply)
        attachments = materialize_attachments(
            self._services.content, body.attachment_ids
        )
        if account is not None:
            cc = tuple(cc_addresses(body, reply, account, recipient))
        else:
            cc = tuple(normalize_address(item) for item in body.cc)
        blockers: list = []
        if not recipient:
            blockers.append(blocker("recipient_required", "add a recipient", "compose"))
        if not subject:
            blockers.append(blocker("subject_required", "add a subject", "compose"))
        blockers.extend(send_blockers(self._services, account))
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
            "bcc": [normalize_address(item) for item in body.bcc],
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


def _recipient(body: MailSend, reply, account: Account) -> str:
    if body.recipient:
        return normalize_address(body.recipient)
    if reply is not None and reply.recipient:
        return normalize_address(reply.recipient)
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


def _preview_recipient(body: MailPreview, reply) -> str:
    if body.recipient:
        return normalize_address(body.recipient)
    if reply is not None and reply.recipient:
        return normalize_address(reply.recipient)
    return ""


def _preview_subject(body: MailPreview, reply) -> str:
    if body.subject and body.subject.strip():
        return body.subject.strip()
    if reply is not None:
        subject = reply.subject.strip()
        if subject.lower().startswith("re:"):
            return subject
        return f"Re: {subject}" if subject else "Re:"
    return ""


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
