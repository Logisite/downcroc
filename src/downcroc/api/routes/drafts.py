from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Query, Request, Response

from downcroc.api.actions import ActionBuilder
from downcroc.api.schemas.drafts import DraftCreate, DraftOut, DraftPatch
from downcroc.api.schemas.jobs import JobOut
from downcroc.core.mail_send import MailService
from downcroc.drafts import new_draft
from downcroc.drafts.errors import DraftNotFound

router = APIRouter(prefix="/api/drafts", tags=["drafts"])


@router.get("", response_model=list[DraftOut])
def list_drafts(
    request: Request,
    response: Response,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[DraftOut]:
    repo = request.app.state.drafts
    response.headers["X-Total-Count"] = str(repo.count())
    return [DraftOut.of(draft) for draft in repo.list(limit=limit, offset=offset)]


@router.post("", response_model=DraftOut, status_code=201)
def create_draft(request: Request, body: DraftCreate) -> DraftOut:
    draft = request.app.state.drafts.create(new_draft(body.model_dump()))
    request.app.state.log.info("draft.created", draft=draft.id, thread=draft.thread_id)
    return DraftOut.of(draft)


@router.patch("/{draft_id}", response_model=DraftOut)
def update_draft(
    draft_id: str,
    request: Request,
    body: Annotated[DraftPatch, Body()],
) -> DraftOut:
    repo = request.app.state.drafts
    values = body.model_dump(exclude_unset=True)
    draft = repo.update(draft_id, values)
    request.app.state.log.info("draft.updated", draft=draft.id)
    return DraftOut.of(draft)


@router.delete("/{draft_id}", response_model=dict[str, object])
def discard_draft(draft_id: str, request: Request) -> dict[str, object]:
    request.app.state.drafts.delete(draft_id)
    request.app.state.log.info("draft.discarded", draft=draft_id)
    return {"id": draft_id, "discarded": True}


@router.post("/{draft_id}/send", response_model=JobOut)
async def send_draft(draft_id: str, request: Request) -> JobOut:
    from downcroc.api.schemas.mail import MailSend

    repo = request.app.state.drafts
    try:
        draft = repo.get(draft_id)
    except DraftNotFound:
        services = request.app.state.services
        existing = services.jobs.get_by_client_request_id(f"draft-{draft_id}")
        if existing is None:
            raise
        return JobOut.of(
            existing,
            services.capacity.job_eta(existing),
            envelope=ActionBuilder(services).job(existing),
            idempotent=True,
        )
    body = MailSend(
        client_request_id=f"draft-{draft.id}",
        thread_id=draft.thread_id,
        account_id=draft.account_id,
        recipient=draft.recipient,
        recipient_name=draft.recipient_name,
        cc=list(draft.cc),
        bcc=list(draft.bcc),
        subject=draft.subject,
        text=draft.text or " ",
        html=draft.html,
        attachment_ids=list(draft.attachment_ids),
    )
    services = request.app.state.services
    result = await MailService(services, request.app.state.log).send(body)
    job = result.job
    repo.delete(draft.id)
    request.app.state.log.info("draft.sent", draft=draft.id, job=job.id)
    return JobOut.of(
        job,
        services.capacity.job_eta(job),
        envelope=ActionBuilder(services).job(job),
        idempotent=result.idempotent,
    )
