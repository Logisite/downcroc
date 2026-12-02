from __future__ import annotations

from email.parser import BytesParser
from email.policy import SMTP

from fastapi import APIRouter, Request

from downcroc.api.actions import ActionBuilder
from downcroc.api.schemas.batches import TestSendRequest
from downcroc.api.schemas.jobs import JobOut
from downcroc.api.schemas.mail import MailSend
from downcroc.core.bootstrap import Services
from downcroc.core.mail_send import MailService
from downcroc.domain.errors import BatchInvalid

router = APIRouter(prefix="/api/batches", tags=["batches"])


def _services(request: Request) -> Services:
    return request.app.state.services


@router.post("/{batch_id}/test-send", response_model=JobOut)
async def test_send(batch_id: str, body: TestSendRequest, request: Request) -> JobOut:
    services = _services(request)
    detail = services.batches.detail(batch_id)
    jobs = services.jobs.list(batch_id=batch_id, limit=10_000)
    job = _rendered_job(jobs, body)
    if job is None:
        raise BatchInvalid("no matching key or row")
    subject, text, html = _rendered(services, job)
    account_id = job.account_id or detail.batch.account_id
    if account_id is None:
        raise BatchInvalid("the batch has no sending account")
    mail = MailSend(
        client_request_id=(
            f"test-send-{batch_id}-{body.key or body.row or 0}-{body.recipient}"
        ),
        account_id=account_id,
        recipient=body.recipient,
        subject=subject,
        text=text or " ",
        html=html,
        send_now=True,
    )
    result = await MailService(services, request.app.state.log).send(mail)
    request.app.state.log.info(
        "batch.test_send",
        batch=batch_id,
        key=body.key,
        row=body.row,
        recipient=body.recipient,
        outcome=result.job.state.value,
    )
    return JobOut.of(
        result.job,
        services.capacity.job_eta(result.job),
        envelope=ActionBuilder(services).job(result.job),
        idempotent=result.idempotent,
    )


def _rendered_job(jobs, body):
    for job in jobs:
        if body.key is not None and job.source_key == body.key:
            return job
        if body.row is not None and job.source_index == body.row:
            return job
    return None


def _rendered(services, job) -> tuple[str, str, str | None]:
    wire = services.content.read_bytes(job.body_ref)
    message = BytesParser(policy=SMTP).parsebytes(wire)
    plain = message.get_body(preferencelist=("plain",))
    html = message.get_body(preferencelist=("html",))
    return (
        str(message.get("Subject") or job.subject),
        plain.get_content() if plain is not None else "",
        html.get_content() if html is not None else None,
    )
