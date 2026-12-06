from __future__ import annotations

from fastapi import APIRouter, Query, Request

from downcroc.api.actions import ActionBuilder
from downcroc.api.schemas.batches import BatchRecipientsOut
from downcroc.api.schemas.jobs import JobOut
from downcroc.core.bootstrap import Services

router = APIRouter(prefix="/api/batches", tags=["batches"])


def _services(request: Request) -> Services:
    return request.app.state.services


@router.get("/{batch_id}/recipients", response_model=BatchRecipientsOut)
def list_recipients(
    batch_id: str,
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    state: str | None = None,
) -> BatchRecipientsOut:
    services = _services(request)
    services.batches.detail(batch_id)
    jobs = services.jobs.list(batch_id=batch_id, state=state, limit=10_000, offset=0)
    total = len(jobs)
    page = jobs[offset : offset + limit]
    builder = ActionBuilder(services)
    return BatchRecipientsOut(
        items=[
            JobOut.of(job, services.capacity.job_eta(job), envelope=builder.job(job))
            for job in page
        ],
        total=total,
    )
