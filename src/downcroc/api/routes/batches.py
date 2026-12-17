from __future__ import annotations

from fastapi import APIRouter, Query, Request, Response

from downcroc.api.actions import ActionBuilder
from downcroc.api.confirm import require
from downcroc.api.schemas.batches import (
    ApproveRequest,
    BatchDeleteOut,
    BatchDetailOut,
    BatchOut,
    BatchReassignOut,
    BatchReassignRequest,
    BatchSubmit,
    FollowUpRequest,
    PreviewOut,
    SuppressionPreviewOut,
)
from downcroc.api.schemas.holds import AllPauseRequest, PauseRequest, ResumeRequest
from downcroc.core.bootstrap import Services
from downcroc.core.followups.sender import resolve_account_ids
from downcroc.domain.batches import Batch
from downcroc.uploads.service import require_one_of


def _recent_key(batch: Batch, summary: dict[str, object] | None) -> tuple[str, str]:
    activity = ""
    if summary:
        activity = str(summary.get("last_activity") or "")
    stamp = max(activity, batch.approved_at or "", batch.created_at or "")
    return (stamp, batch.id)


def _stale_key(batch: Batch, summary: dict[str, object] | None) -> tuple[str, str]:
    activity = ""
    if summary:
        activity = str(summary.get("last_activity") or "")
    if not activity:
        return ("", batch.created_at or "", batch.id)
    return (activity, batch.created_at or "", batch.id)


def _batch_source(request: Request, body: BatchSubmit) -> str:
    require_one_of(path=body.path, upload_id=body.upload_id)
    if body.upload_id:
        resolved = str(_services(request).uploads.resolve_batch_input(body.upload_id))
        request.app.state.log.info(
            "upload.resolved", upload=body.upload_id, endpoint="batches"
        )
        return resolved
    return body.path or ""


router = APIRouter(prefix="/api/batches", tags=["batches"])


def _services(request: Request) -> Services:
    return request.app.state.services


def _hold(batch, envelope=None) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": batch.id,
        "state": batch.state.value,
        "paused_at": batch.paused_at,
        "paused_reason": batch.paused_reason,
    }
    if envelope is not None:
        payload.update(envelope.as_kwargs())
    return payload


@router.post("/pause", response_model=None)
def pause_all(body: AllPauseRequest, request: Request) -> dict[str, object]:
    if not body.all:
        return {"paused": [], "skipped": [], "count": 0}
    return _services(request).holds.pause_batches(body.reason)


@router.post("/resume", response_model=None)
def resume_all(body: AllPauseRequest, request: Request) -> dict[str, object]:
    if not body.all:
        return {"paused": [], "skipped": [], "count": 0}
    return _services(request).holds.resume_batches()


@router.post("/{batch_id}/pause", response_model=None)
def pause_batch(
    batch_id: str, body: PauseRequest, request: Request
) -> dict[str, object]:
    batch, changed = _services(request).holds.pause_batch(batch_id, body.reason)
    envelope = ActionBuilder(_services(request)).batch(batch)
    return {"batch": _hold(batch, envelope), "changed": changed}


@router.post("/{batch_id}/resume", response_model=None)
def resume_batch(
    batch_id: str, body: ResumeRequest, request: Request
) -> dict[str, object]:
    batch, changed = _services(request).holds.resume_batch(batch_id, body.reason)
    envelope = ActionBuilder(_services(request)).batch(batch)
    return {"batch": _hold(batch, envelope), "changed": changed}


@router.post("", response_model=BatchDetailOut, status_code=201)
def submit_batch(
    body: BatchSubmit, request: Request, response: Response
) -> BatchDetailOut:
    services = _services(request)
    upload_id = body.upload_id
    source = _batch_source(request, body)
    detail = services.batches.submit(
        source, body.template, body.account, body.key, body.client_request_id
    )
    if upload_id:
        services.uploads.discard_upload_id(upload_id, reason="consumed")
    if detail.reused:
        response.status_code = 200
    capacity = services.capacity
    return BatchDetailOut.from_detail(
        detail,
        capacity.batch_eta(detail.batch),
        capacity.selection(
            sum(detail.counts.values()),
            account_ids=[detail.batch.account_id] if detail.batch.account_id else None,
            pinned=detail.batch.account_id is not None,
        ),
        envelope=ActionBuilder(services).batch(detail.batch),
        idempotent=detail.reused,
    )


@router.post("/preview", response_model=PreviewOut)
def preview_batch(
    body: BatchSubmit,
    request: Request,
    key: str | None = None,
    all: bool = False,
) -> PreviewOut:
    services = _services(request)
    upload_id = body.upload_id
    source = _batch_source(request, body)
    preview = services.batches.preview(source, body.template, key, body.account, all)
    if upload_id:
        services.uploads.discard_upload_id(upload_id, reason="consumed")
    capacity = services.capacity
    account_ids = [body.account] if body.account else None
    return PreviewOut.of(
        preview,
        capacity.selection(
            preview.valid,
            account_ids=account_ids,
            pinned=body.account is not None,
        ),
    )


@router.get("", response_model=list[BatchOut])
def list_batches(
    request: Request,
    response: Response,
    state: str | None = None,
    parents: bool = False,
    sort: str = Query(default="recent"),
    newest_first: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    include_eta: bool = Query(default=True),
) -> list[BatchOut]:
    services = _services(request)
    service = services.batches
    capacity = services.capacity
    builder = ActionBuilder(services)
    if parents:
        batches = [
            batch
            for batch in service.list(state=state, limit=10_000, offset=0)
            if batch.parent_batch_id is None
        ]
        summaries = services.followups.parent_summaries([batch.id for batch in batches])
        if sort == "stale":
            batches.sort(
                key=lambda batch: _stale_key(batch, summaries.get(batch.id)),
                reverse=newest_first,
            )
        else:
            batches.sort(
                key=lambda batch: _recent_key(batch, summaries.get(batch.id)),
                reverse=newest_first,
            )
        response.headers["X-Total-Count"] = str(len(batches))
        page = batches[offset : offset + limit]
        return [
            BatchOut.of(
                batch,
                service.counts(batch.id),
                capacity.batch_eta(batch) if include_eta else None,
                summaries.get(batch.id),
                envelope=builder.batch(batch),
            )
            for batch in page
        ]
    response.headers["X-Total-Count"] = str(service.count(state=state))
    return [
        BatchOut.of(
            batch,
            service.counts(batch.id),
            capacity.batch_eta(batch) if include_eta else None,
            envelope=builder.batch(batch),
        )
        for batch in service.list(
            state=state, limit=limit, offset=offset, newest_first=newest_first
        )
    ]


@router.get("/{batch_id}", response_model=BatchDetailOut)
def get_batch(
    batch_id: str,
    request: Request,
    include_recipients: bool = True,
) -> BatchDetailOut:
    services = _services(request)
    detail = services.batches.detail(batch_id)
    capacity = services.capacity
    return BatchDetailOut.from_detail(
        detail,
        capacity.batch_eta(detail.batch),
        capacity.selection(
            sum(detail.counts.values()),
            account_ids=[detail.batch.account_id] if detail.batch.account_id else None,
            pinned=detail.batch.account_id is not None,
        ),
        envelope=ActionBuilder(services).batch(detail.batch),
        include_recipients=include_recipients,
    )


@router.post("/{batch_id}/approve", response_model=BatchDetailOut)
async def approve_batch(
    batch_id: str,
    body: ApproveRequest,
    request: Request,
    include_recipients: bool = True,
) -> BatchDetailOut:
    services = _services(request)
    account_ids: tuple[str, ...] = ()
    if body.mode == "one":
        batch = services.batches.detail(batch_id).batch
        services.holds.ensure_can_send(
            batch_id=batch_id,
            account_id=batch.account_id,
        )
    if body.mode == "accounts":
        account_ids = resolve_account_ids(tuple(body.account_ids), services.accounts)
        for account_id in account_ids:
            services.holds.ensure_can_send(
                batch_id=batch_id,
                account_id=account_id,
            )
    detail = await services.batches.approve(batch_id, body.mode, account_ids)
    return BatchDetailOut.from_detail(
        detail,
        envelope=ActionBuilder(services).batch(detail.batch),
        include_recipients=include_recipients,
    )


@router.post("/{batch_id}/cancel", response_model=BatchDetailOut)
def cancel_batch(
    batch_id: str, request: Request, include_recipients: bool = True
) -> BatchDetailOut:
    services = _services(request)
    detail = services.batches.cancel(batch_id)
    return BatchDetailOut.from_detail(
        detail,
        envelope=ActionBuilder(services).batch(detail.batch),
        include_recipients=include_recipients,
    )


@router.post("/{batch_id}/reassign", response_model=BatchReassignOut)
def reassign_batch(
    batch_id: str,
    body: BatchReassignRequest,
    request: Request,
    confirm: bool = Query(default=False),
) -> BatchReassignOut:
    if not body.dry_run:
        require(confirm or body.confirm)
    result = _services(request).portability.reassign_batch(
        batch_id,
        to_account_id=body.to_account_id,
        states=body.states or None,
        include_failed=body.include_failed,
        force=body.force,
        dry_run=body.dry_run,
    )
    return BatchReassignOut(**result)


@router.delete("/{batch_id}", response_model=BatchDeleteOut)
def delete_batch(
    batch_id: str,
    request: Request,
    confirm: bool = Query(default=False),
    dry_run: bool = False,
) -> BatchDeleteOut:
    if not dry_run:
        require(confirm)
    result = _services(request).portability.delete_batch(batch_id, dry_run=dry_run)
    return BatchDeleteOut(**result)


@router.post("/{batch_id}/followups", response_model=BatchDetailOut, status_code=201)
def create_followup(
    batch_id: str, body: FollowUpRequest, request: Request
) -> BatchDetailOut:
    services = _services(request)
    created = services.followups.create_from_payload(
        batch_id,
        path=body.path,
        template=body.template,
        step=body.step,
        require_approval=body.require_approval,
        send_accounts=tuple(body.send_accounts),
    )
    detail = services.batches.detail(created)
    return BatchDetailOut.from_detail(
        detail,
        envelope=ActionBuilder(services).batch(detail.batch),
    )


@router.get(
    "/{batch_id}/suppression-preview",
    response_model=list[SuppressionPreviewOut],
)
def suppression_preview(batch_id: str, request: Request) -> list[SuppressionPreviewOut]:
    entries = _services(request).batches.suppression_preview(batch_id)
    return [SuppressionPreviewOut(**entry) for entry in entries]
