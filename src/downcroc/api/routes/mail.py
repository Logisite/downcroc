from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import APIRouter, File, Request, UploadFile

from downcroc.api.actions import ActionBuilder
from downcroc.api.schemas.jobs import JobOut
from downcroc.api.schemas.mail import (
    MailAttachmentOut,
    MailPreview,
    MailPreviewOut,
    MailSend,
)
from downcroc.core.bootstrap import Services
from downcroc.core.mail_send import MailService
from downcroc.domain.errors import BatchInvalid

router = APIRouter(prefix="/api/mail", tags=["mail"])


def _services(request: Request) -> Services:
    return request.app.state.services


@router.post("/preview", response_model=MailPreviewOut)
async def preview_mail(request: Request, body: MailPreview) -> MailPreviewOut:
    services = _services(request)
    rendered = await MailService(services, request.app.state.log).preview(body)
    return MailPreviewOut(**rendered)


@router.post("/send", response_model=JobOut)
async def send_mail(request: Request, body: MailSend) -> JobOut:
    services = _services(request)
    result = await MailService(services, request.app.state.log).send(body)
    job = result.job
    return JobOut.of(
        job,
        services.capacity.job_eta(job),
        envelope=ActionBuilder(services).job(job),
        idempotent=result.idempotent,
    )


@router.post("/attachments", response_model=list[MailAttachmentOut], status_code=201)
async def store_attachments(
    request: Request,
    files: Annotated[list[UploadFile], File(alias="files[]")],
) -> list[MailAttachmentOut]:
    services = _services(request)
    max_bytes = request.app.state.settings.intake.max_attachment_bytes
    stored: list[MailAttachmentOut] = []
    for upload in files:
        data = await upload.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise BatchInvalid("attachment is above the size limit")
        filename = upload.filename or "attachment"
        content_type = upload.content_type or "application/octet-stream"
        item = services.content.put_attachment(
            account_id="web",
            message_id=secrets.token_hex(16),
            index=0,
            filename=filename,
            payload=data,
        )
        request.app.state.log.info(
            "mail.attachment_stored",
            job=None,
            filename=filename,
            size=item.size,
            hash=item.hash,
        )
        stored.append(
            MailAttachmentOut(
                id=item.path,
                filename=filename,
                content_type=content_type,
                size=item.size,
                hash=item.hash,
            )
        )
    return stored
