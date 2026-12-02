from __future__ import annotations

from fastapi import APIRouter, Request

from downcroc.api.actions import ActionBuilder
from downcroc.core.bootstrap import Services

router = APIRouter(prefix="/api/batches", tags=["batches"])


def _services(request: Request) -> Services:
    return request.app.state.services


@router.get("/{batch_id}/thread", response_model=None)
def batch_thread(
    batch_id: str,
    request: Request,
    recipient: str | None = None,
    all: bool = False,
) -> dict[str, object]:
    services = _services(request)
    detail = services.batches.detail(batch_id)
    batch = detail.batch
    status = services.followups.status(batch_id)
    threads = services.messages.list_threads(batch_id=batch_id, limit=500)
    reply_summary = [_thread_summary(services, thread) for thread in threads]
    reply_summary.sort(key=lambda item: str(item.get("last_seen") or ""), reverse=True)
    shown_threads = reply_summary if all or recipient else reply_summary[:10]
    payload: dict[str, object] = {
        "batch": {
            "id": batch.id,
            "name": batch.name,
            "kind": batch.kind.value,
            "state": batch.state.value,
            "created_at": batch.created_at,
            "counts": detail.counts,
            **ActionBuilder(services).batch(batch).as_kwargs(),
        },
        "steps": [
            {
                "step": step.step,
                "kind": step.kind,
                "state": step.state,
                "after_days": step.after_days,
                "when": step.when,
                "child_batch_id": step.child_batch_id,
                "counts": step.counts,
                "next_due_at": getattr(step, "next_due_at", None),
            }
            for step in status.steps
        ],
        "threads": shown_threads,
        "thread_total": len(reply_summary),
    }
    if recipient:
        payload["recipient"] = _recipient_chain(services, batch_id, recipient)
    return payload


def _thread_summary(services: Services, thread) -> dict[str, object]:
    _, messages = services.messages.get_thread(thread.id)
    last = messages[-1] if messages else None
    states = [message.reply_state for message in messages]
    has_confirmed = "confirmed" in states
    has_probable = "probable" in states
    has_bounce = any(
        message.is_dsn or message.reply_state == "bounced" for message in messages
    )
    return {
        "id": thread.id,
        "subject": thread.subject,
        "message_count": thread.message_count,
        "reply_count": thread.reply_count,
        "first_seen": thread.first_seen,
        "last_seen": thread.last_seen,
        "last_reply_state": last.reply_state if last else None,
        "has_confirmed": has_confirmed,
        "has_probable": has_probable,
        "has_bounce": has_bounce,
    }


def _recipient_chain(
    services: Services, batch_id: str, recipient: str
) -> dict[str, object] | None:
    jobs = services.jobs.list(batch_id=batch_id, limit=10_000)
    root = next(
        (
            job
            for job in jobs
            if job.recipient.casefold() == recipient.casefold() and job.step_key is None
        ),
        None,
    )
    if root is None:
        root = next(
            (job for job in jobs if job.recipient.casefold() == recipient.casefold()),
            None,
        )
    if root is None:
        return None
    root_id = root.thread_root_job_id or root.id
    chain = services.jobs.thread_jobs(root_id)
    if not chain:
        chain = [root]
    chain.sort(key=lambda job: (job.created_at or "", job.id))
    thread = services.messages.find_thread_by_root(root.message_id)
    thread_payload = None
    if thread is not None:
        detail_thread, summaries = services.messages.get_thread(thread.id)
        full_messages = [
            _message_out(services.messages.get_message(item.id)) for item in summaries
        ]
        thread_payload = {
            "id": detail_thread.id,
            "subject": detail_thread.subject,
            "message_count": detail_thread.message_count,
            "reply_count": detail_thread.reply_count,
            "messages": full_messages,
        }
    return {
        "recipient": root.recipient,
        "root_job_id": root.id,
        "jobs": [_job_chain_item(job) for job in chain],
        "thread": thread_payload,
    }


def _job_chain_item(job) -> dict[str, object]:
    return {
        "id": job.id,
        "step_key": job.step_key,
        "state": job.state.value if hasattr(job.state, "value") else job.state,
        "subject": job.subject,
        "message_id": job.message_id,
        "created_at": job.created_at,
        "sent_at": job.sent_at,
        "updated_at": job.updated_at,
    }


def _message_out(message) -> dict[str, object]:
    return {
        "id": message.id,
        "subject": message.subject,
        "from_address": message.from_address,
        "from_name": message.from_name,
        "to": list(message.to),
        "date": message.date,
        "reply_state": message.reply_state,
        "is_dsn": message.is_dsn,
        "body_text": message.body_text,
        "body_html": message.body_html,
        "body_truncated": message.body_truncated,
        "thread_id": message.thread_id,
        "job_id": message.job_id,
        "message_id": message.message_id,
        "account_id": message.account_id,
        "folder": message.folder,
        "attachments": [
            {
                "id": item.id,
                "filename": item.filename,
                "size": item.size,
                "content_type": item.content_type,
            }
            for item in message.attachments
        ],
    }
