from __future__ import annotations

from dataclasses import dataclass

from downcroc.domain.errors import JobNotFound, MessageNotFound
from downcroc.domain.messages import Message


def normalize_address(address: str) -> str:
    return address.strip().lower()


@dataclass(frozen=True)
class ReplyContext:
    recipient: str | None
    parent_job_id: str | None
    thread_root_job_id: str | None
    in_reply_to: str | None
    references: tuple[str, ...]
    account_id: str | None
    subject: str
    own_addresses: tuple[str, ...] = ()
    participants: tuple[str, ...] = ()


def resolve_reply(services, thread_id: str) -> ReplyContext:
    thread, summaries = services.messages.get_thread(thread_id)
    inbound = _last_inbound(summaries, services.messages)
    if inbound is None:
        return ReplyContext(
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
            parent = services.jobs.get(parent_job_id)
        except JobNotFound:
            parent = None
    in_reply_to = inbound.message_id or (parent.message_id if parent else None)
    references = tuple(inbound.references) + (
        (inbound.message_id,) if inbound.message_id else ()
    )
    root = (parent.thread_root_job_id or parent.id) if parent is not None else None
    account_id = inbound.account_id or (parent.account_id if parent else None)
    return ReplyContext(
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


def cc_addresses(body, reply, account, recipient: str) -> list[str]:
    cc = [normalize_address(item) for item in body.cc]
    if body.reply_all and reply is not None:
        own = {account.address.casefold(), *reply.own_addresses}
        for address in reply.participants:
            if address.casefold() in own or address == recipient or address in cc:
                continue
            cc.append(address)
    return cc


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


def _own_addresses(message: Message) -> tuple[str, ...]:
    found = {message.from_address.casefold()}
    found.update(address.casefold() for address in message.to)
    return tuple(found)


def _participants(message: Message) -> tuple[str, ...]:
    found: list[str] = []
    for address in (message.from_address, *message.to):
        normalized = normalize_address(address)
        if normalized and normalized not in found:
            found.append(normalized)
    return tuple(found)
