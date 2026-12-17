from __future__ import annotations

from fastapi import APIRouter, Query, Request

from downcroc.api.actions import ActionBuilder
from downcroc.api.confirm import require
from downcroc.api.schemas.followups import (
    FollowUpDeclareRequest,
    FollowUpOutlookItemOut,
    FollowUpOutlookOut,
    FollowUpStatusOut,
)
from downcroc.core.bootstrap import Services
from downcroc.uploads.service import require_one_of

router = APIRouter(prefix="/api/batches", tags=["followups"])
outlook_router = APIRouter(prefix="/api/followups", tags=["followups"])


def _services(request: Request) -> Services:
    return request.app.state.services


@router.get("/{batch_id}/followups", response_model=FollowUpStatusOut)
def followup_status(batch_id: str, request: Request) -> FollowUpStatusOut:
    services = _services(request)
    report = services.followups.status(batch_id)
    return FollowUpStatusOut.of(
        report, envelope=ActionBuilder(services).followup(report)
    )


@router.put("/{batch_id}/followups/{step}", response_model=FollowUpStatusOut)
def declare_followup(
    batch_id: str,
    step: str,
    body: FollowUpDeclareRequest,
    request: Request,
) -> FollowUpStatusOut:
    services = _services(request)
    require_one_of(path=body.path, upload_id=body.upload_id)
    source = body.path
    if body.upload_id:
        source = str(services.uploads.resolve_source_file(body.upload_id))
        request.app.state.log.info(
            "upload.resolved", upload=body.upload_id, endpoint="followups"
        )
    report = services.followups.declare(
        batch_id,
        step,
        path=source or "",
        kind=body.kind,
        version=body.version,
        dry_run=body.dry_run,
        send_accounts=tuple(body.send_accounts),
    )
    return FollowUpStatusOut.of(
        report, envelope=ActionBuilder(services).followup(report)
    )


@router.delete("/{batch_id}/followups/{step}", response_model=FollowUpStatusOut)
def remove_followup(
    batch_id: str,
    step: str,
    request: Request,
    confirm: bool = Query(default=False),
    version: int | None = Query(default=None, ge=1),
    dry_run: bool = False,
) -> FollowUpStatusOut:
    if not dry_run:
        require(confirm)
    services = _services(request)
    report = services.followups.remove(batch_id, step, version=version, dry_run=dry_run)
    return FollowUpStatusOut.of(
        report, envelope=ActionBuilder(services).followup(report)
    )


@router.post(
    "/{batch_id}/followups/{step}/retire",
    response_model=FollowUpStatusOut,
)
def retire_followup(
    batch_id: str,
    step: str,
    request: Request,
    confirm: bool = Query(default=False),
    version: int | None = Query(default=None, ge=1),
    dry_run: bool = False,
) -> FollowUpStatusOut:
    services = _services(request)
    report = services.followups.retire(
        batch_id,
        step,
        version=version,
        confirm=confirm,
        dry_run=dry_run,
    )
    return FollowUpStatusOut.of(
        report, envelope=ActionBuilder(services).followup(report)
    )


@outlook_router.get("/outlook", response_model=FollowUpOutlookOut)
def followup_outlook(
    request: Request,
    due: str | None = Query(default="today"),
) -> FollowUpOutlookOut:
    within = _due_within_days(due)
    services = _services(request)
    items = services.followups.outlook(within)
    return FollowUpOutlookOut(
        items=[FollowUpOutlookItemOut(**item) for item in items],
        **ActionBuilder(services).outlook(items).as_kwargs(),
    )


def _due_within_days(value: str | None) -> int | None:
    if value in {None, "", "all"}:
        return None
    if value == "today":
        return 0
    if value.endswith("d") and value[:-1].isdigit():
        return int(value[:-1])
    if value.isdigit():
        return int(value)
    return 0
