from __future__ import annotations

import mimetypes
from email.parser import BytesParser
from email.policy import SMTP
from email.utils import getaddresses

from fastapi import APIRouter, Query, Request, Response

from downcroc.api.actions import ActionBuilder
from downcroc.api.confirm import require
from downcroc.api.schemas.holds import PauseRequest, ResumeRequest
from downcroc.api.schemas.jobs import (
    JobCreate,
    JobDeleteOut,
    JobDeletionOut,
    JobOut,
    ReassignOut,
    ReassignRequest,
    SendAttemptOut,
)
from downcroc.api.schemas.mail import JobPreviewOut, PreviewAttachmentOut
from downcroc.core.bootstrap import Services
from downcroc.core.portability import Selection
from downcroc.mail.mime.builder import OutgoingAttachment

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _services(request: Request) -> Services:
    return request.app.state.services


@router.get("", response_model=list[JobOut])
def list_jobs(
    request: Request,
    response: Response,
    batch: str | None = None,
    account: str | None = None,
    state: str | None = None,
    newest_first: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[JobOut]:
    service = _services(request).outbound
    jobs = service.list(
        batch_id=batch,
        account_id=account,
        state=state,
        limit=limit,
        offset=offset,
        newest_first=newest_first,
    )
    response.headers["X-Total-Count"] = str(
        service.count(batch_id=batch, account_id=account, state=state)
    )
    services = _services(request)
    capacity = services.capacity
    builder = ActionBuilder(services)
    return [
        JobOut.of(job, capacity.job_eta(job), envelope=builder.job(job)) for job in jobs
    ]


@router.post("", response_model=JobOut, status_code=201)
def create_job(body: JobCreate, request: Request) -> JobOut:
    services = _services(request)
    job = services.outbound.create(
        account_id=body.account_id,
        recipient=body.recipient,
        recipient_name=body.recipient_name,
        subject=body.subject,
        text=body.text,
        html=body.html,
        batch_id=body.batch_id,
        client_request_id=body.client_request_id,
        thread_root_job_id=body.thread_id,
        attachments=_attachment_parts(services, body.attachments),
    )
    return JobOut.of(job, envelope=ActionBuilder(services).job(job))


def _attachment_parts(services, ids: list[str]) -> tuple[OutgoingAttachment, ...]:
    parts = []
    for attachment_id in ids:
        payload = services.content.read_bytes(attachment_id)
        filename = attachment_id.rsplit("/", 1)[-1].split("-", 1)[-1]
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        parts.append(
            OutgoingAttachment(
                filename=filename,
                content_type=content_type,
                payload=payload,
            )
        )
    return tuple(parts)


@router.get("/deletion", response_model=JobDeletionOut)
def deletion_preview(
    request: Request,
    account_id: str | None = None,
    state: str | None = None,
) -> JobDeletionOut:
    preview = _services(request).portability.deletion_preview(
        account_id=account_id, state=state
    )
    return JobDeletionOut(**preview)


@router.post("/reassign", response_model=ReassignOut)
def reassign_jobs(
    body: ReassignRequest,
    request: Request,
    confirm: bool = Query(default=False),
) -> ReassignOut:
    if not body.dry_run:
        require(confirm or body.confirm)
    result = _services(request).portability.reassign(
        from_account_id=body.from_account_id,
        to_account_id=body.to_account_id,
        selection=Selection(
            job_ids=body.job_ids or None,
            batch_ids=body.batch_ids or None,
            states=body.states or None,
            created_since=body.created_since,
            created_until=body.created_until,
        ),
        include_failed=body.include_failed,
        pin=body.pin,
        unpin=body.unpin,
        force=body.force,
        dry_run=body.dry_run,
    )
    return ReassignOut(**result)


@router.get("/{job_id}/attempts", response_model=list[SendAttemptOut])
def job_attempts(job_id: str, request: Request) -> list[SendAttemptOut]:
    services = _services(request)
    services.outbound.get(job_id)
    return [
        SendAttemptOut.model_validate(attempt)
        for attempt in services.send_attempts.list_for_job(job_id)
    ]


@router.post("/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: str, request: Request) -> JobOut:
    services = _services(request)
    job = services.portability.cancel_job(job_id)
    return JobOut.of(job, envelope=ActionBuilder(services).job(job))


@router.delete("/{job_id}", response_model=JobDeleteOut)
def delete_job(
    job_id: str,
    request: Request,
    confirm: bool = Query(default=False),
    force: bool = False,
    dry_run: bool = False,
) -> JobDeleteOut:
    if not dry_run:
        require(confirm)
    result = _services(request).portability.delete_job(
        job_id, force=force, dry_run=dry_run
    )
    return JobDeleteOut(**result)


@router.post("/{job_id}/pause", response_model=JobOut)
def pause_job(job_id: str, body: PauseRequest, request: Request) -> JobOut:
    services = _services(request)
    job, _ = services.holds.pause_job(job_id, body.reason)
    return JobOut.of(
        job,
        services.capacity.job_eta(job),
        envelope=ActionBuilder(services).job(job),
    )


@router.post("/{job_id}/resume", response_model=JobOut)
def resume_job(job_id: str, body: ResumeRequest, request: Request) -> JobOut:
    services = _services(request)
    job, _ = services.holds.resume_job(job_id, body.reason)
    return JobOut.of(
        job,
        services.capacity.job_eta(job),
        envelope=ActionBuilder(services).job(job),
    )


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: str, request: Request) -> JobOut:
    services = _services(request)
    job = services.outbound.get(job_id)
    return JobOut.of(
        job,
        services.capacity.job_eta(job),
        envelope=ActionBuilder(services).job(job),
    )


@router.post("/{job_id}/send", response_model=JobOut)
async def send_job(job_id: str, request: Request) -> JobOut:
    services = _services(request)
    current = services.outbound.get(job_id)
    services.holds.ensure_can_send(
        job_id=job_id,
        account_id=current.account_id,
        batch_id=services.outbound.hold_batch_id(current),
    )
    job = await services.outbound.send(job_id)
    return JobOut.of(
        job,
        services.capacity.job_eta(job),
        envelope=ActionBuilder(services).job(job),
    )


@router.get("/{job_id}/preview", response_model=JobPreviewOut)
def job_preview(job_id: str, request: Request) -> JobPreviewOut:
    services = _services(request)
    job = services.outbound.get(job_id)
    wire = services.content.read_bytes(job.body_ref)
    message = BytesParser(policy=SMTP).parsebytes(wire)
    plain = message.get_body(preferencelist=("plain",))
    html = message.get_body(preferencelist=("html",))
    attachments = []
    for part in message.iter_attachments():
        payload = part.get_payload(decode=True) or b""
        attachments.append(
            PreviewAttachmentOut(
                filename=part.get_filename() or "attachment",
                content_type=part.get_content_type(),
                size=len(payload),
                content_id=(part.get("Content-ID") or "").strip("<>") or None,
                inline=part.get_content_disposition() == "inline",
            )
        )
    return JobPreviewOut(
        job_id=job.id,
        recipient=job.recipient,
        subject=str(message.get("Subject") or job.subject),
        text=plain.get_content() if plain is not None else "",
        html=html.get_content() if html is not None else None,
        attachments=attachments,
        cc=[a for _n, a in getaddresses(message.get_all("Cc", []))],
        bcc=[a for _n, a in getaddresses(message.get_all("Bcc", []))],
    )
