from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from downcroc.api.confirm import require
from downcroc.api.schemas.messages import (
    MailPruneOut,
    MailPruneRequest,
    MessageOut,
    MessageSummaryOut,
    ThreadDetailOut,
    ThreadOut,
    TimelineItemOut,
)
from downcroc.core.bootstrap import Services
from downcroc.core.maintenance import MAINTENANCE
from downcroc.store.content import safe_filename

router = APIRouter(tags=["mail"])


def _services(request: Request) -> Services:
    return request.app.state.services


@router.get("/api/messages", response_model=list[MessageSummaryOut])
def list_messages(
    request: Request,
    response: Response,
    account: str | None = None,
    folder: str | None = None,
    thread: str | None = None,
    reply_state: str | None = None,
    since: str | None = None,
    until: str | None = None,
    newest_first: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    q: str | None = None,
) -> list[MessageSummaryOut]:
    repo = _services(request).messages
    messages = repo.list_messages(
        account_id=account,
        folder=folder,
        thread_id=thread,
        reply_state=reply_state,
        since=since,
        until=until,
        limit=limit,
        offset=offset,
        newest_first=newest_first,
        q=q,
    )
    response.headers["X-Total-Count"] = str(
        repo.count_messages(
            account_id=account,
            folder=folder,
            thread_id=thread,
            reply_state=reply_state,
            since=since,
            until=until,
        )
    )
    return [MessageSummaryOut.of(message) for message in messages]


@router.post("/api/messages/prune", response_model=MailPruneOut)
def prune_mail(body: MailPruneRequest, request: Request) -> MailPruneOut:
    if not body.dry_run:
        require(body.confirm)
    services = _services(request)
    stats_rebuilt = True
    with MAINTENANCE:
        chosen = services.messages.prunable_self(account_id=body.account_id)
        size = sum(item.bytes for item in chosen)
        if not body.dry_run:
            for item in chosen:
                for path in item.attachment_paths:
                    services.content.discard(path)
            services.messages.delete_mail([item.message_id for item in chosen])
            try:
                services.stats.rebuild(None)
            except Exception as error:  # noqa: BLE001 - the mail is already gone
                stats_rebuilt = False
                request.app.state.log.error(
                    "mail.prune_stats_failed",
                    error=type(error).__name__,
                )
    return MailPruneOut(
        messages=len(chosen),
        bytes=size,
        dry_run=body.dry_run,
        account_id=body.account_id,
        stats_rebuilt=stats_rebuilt,
    )


@router.get("/api/messages/{message_id}", response_model=MessageOut)
def get_message(message_id: str, request: Request) -> MessageOut:
    return MessageOut.of(_services(request).messages.get_message(message_id))


@router.get("/api/messages/{message_id}/attachments/{attachment_id}")
def download_attachment(
    message_id: str, attachment_id: str, request: Request
) -> Response:
    services = _services(request)
    attachment = services.messages.get_attachment(message_id, attachment_id)
    payload = services.content.read(attachment.path, attachment.hash)
    fallback = safe_filename(attachment.filename, "attachment")
    disposition = (
        f'attachment; filename="{fallback}"; '
        f"filename*=UTF-8''{quote(attachment.filename, safe='')}"
    )
    return Response(
        content=payload,
        media_type=attachment.content_type or "application/octet-stream",
        headers={"Content-Disposition": disposition},
    )


@router.get("/api/threads", response_model=list[ThreadOut])
def list_threads(
    request: Request,
    response: Response,
    account: str | None = None,
    batch: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    newest_first: bool = Query(default=True),
    q: str | None = None,
    state: str = "all",
) -> list[ThreadOut]:
    views, total = _services(request).messages.list_thread_views(
        account_id=account,
        batch_id=batch,
        q=q,
        newest_first=newest_first,
        offset=offset,
        limit=limit,
        state=state,
    )
    response.headers["X-Total-Count"] = str(total)
    return [_view_out(view) for view in views]


@router.get("/api/threads/{thread_id}", response_model=ThreadDetailOut)
def get_thread(thread_id: str, request: Request) -> ThreadDetailOut:
    _thread, messages = _services(request).messages.get_thread(thread_id)
    return ThreadDetailOut(
        thread=_view_out(_services(request).messages.thread_view(thread_id)),
        messages=[MessageSummaryOut.of(message) for message in messages],
    )


def _view_out(view) -> ThreadOut:
    return ThreadOut.of(
        view.thread,
        participants=list(view.participants),
        last_from=view.last_from,
        last_from_name=view.last_from_name,
        last_message_at=view.last_message_at,
        snippet=view.snippet,
        account_id=view.account_id,
        read=view.read,
        handled=view.handled,
    )


class ThreadStateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    read: bool | None = None
    handled: bool | None = None


@router.post("/api/threads/{thread_id}/state", response_model=ThreadOut)
def set_thread_state(
    thread_id: str, request: Request, body: ThreadStateUpdate
) -> ThreadOut:
    services = _services(request)
    services.messages.thread_view(thread_id)
    repo = request.app.state.thread_state
    repo.set(thread_id, body.read, body.handled)
    request.app.state.log.info(
        "thread.state_changed",
        thread=thread_id,
        read=repo.read(thread_id),
        handled=repo.handled(thread_id),
    )
    return _view_out(services.messages.thread_view(thread_id))


@router.get("/api/threads/{thread_id}/timeline", response_model=list[TimelineItemOut])
def thread_timeline(thread_id: str, request: Request) -> list[TimelineItemOut]:
    services = _services(request)
    thread, summaries = services.messages.get_thread(thread_id)
    items: list[TimelineItemOut] = []
    for summary in summaries:
        message = services.messages.get_message(summary.id)
        items.append(
            TimelineItemOut(
                kind="message",
                id=message.id,
                ts=message.date,
                from_address=message.from_address,
                to=list(message.to),
                subject=message.subject,
                state=message.reply_state,
                body=message.body_text,
            )
        )
    job_ids = [summary.job_id for summary in summaries if summary.job_id]
    jobs = services.jobs.list_related(
        thread_id=thread_id,
        root_message_id=thread.root_message_id,
        job_ids=job_ids,
    )
    for job in jobs:
        items.append(
            TimelineItemOut(
                kind="job",
                id=job.id,
                ts=job.sent_at or job.created_at,
                from_address=job.account_id or "",
                to=job.recipient,
                subject=job.subject,
                state=job.state.value,
                body=None,
            )
        )
    items.sort(key=lambda item: item.ts or "")
    return items
