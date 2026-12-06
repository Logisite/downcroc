from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import FileResponse

from downcroc.api.schemas.backups import (
    BackupFileOut,
    BackupOut,
    BackupRequest,
    RestorePendingOut,
    RestoreRequest,
)
from downcroc.core.bootstrap import Services
from downcroc.domain.errors_base import DomainError
from downcroc.uploads.service import require_one_of

router = APIRouter(prefix="/api", tags=["backup"])


def _services(request: Request) -> Services:
    return request.app.state.services


def _stop_after_response(callback: Callable[[], None]) -> None:
    time.sleep(0.5)
    callback()


@router.post("/backups", response_model=BackupOut)
def create_backup(request: Request, body: BackupRequest) -> BackupOut:
    result = _services(request).backup.create(
        Path(body.path),
        include_logs=body.include_logs,
    )
    return BackupOut.of(result)


@router.post("/restore", response_model=RestorePendingOut)
def request_restore(
    request: Request,
    body: RestoreRequest,
    background: BackgroundTasks,
) -> RestorePendingOut:
    services = _services(request)
    require_one_of(path=body.path, upload_id=body.upload_id)
    if body.upload_id:
        source = services.uploads.resolve_restore(body.upload_id)
        request.app.state.log.info(
            "upload.resolved", upload=body.upload_id, endpoint="restore"
        )
    else:
        source = Path(body.path or "")
    outcome = services.restore.request(source)
    if body.upload_id:
        services.uploads.mark_restore_requested(body.upload_id)
    background.add_task(
        _stop_after_response,
        request.app.state.request_shutdown,
    )
    return RestorePendingOut.of(outcome)


class InvalidBackupName(DomainError):
    code = "invalid_backup_name"
    status = 422


class BackupNotFound(DomainError):
    code = "backup_not_found"
    status = 404


BUNDLE_SUFFIXES = (".dncbak", ".tar.zst")


def _is_bundle(path: Path) -> bool:
    return path.name.endswith(BUNDLE_SUFFIXES)


def _safe_backup_name(name: str) -> str:
    if not name or name in {".", ".."} or "/" in name or "\\" in name or "\0" in name:
        raise InvalidBackupName("invalid backup name")
    if not name.endswith(BUNDLE_SUFFIXES):
        raise InvalidBackupName("not a backup bundle")
    return name


@router.get("/backups", response_model=list[BackupFileOut])
def list_backups(request: Request) -> list[BackupFileOut]:
    base = request.app.state.paths.data
    found: list[BackupFileOut] = []
    if not base.is_dir():
        return []
    for child in sorted(base.iterdir()):
        if child.is_symlink() or not child.is_file() or not _is_bundle(child):
            continue
        found.append(
            BackupFileOut(
                name=child.name,
                size=child.stat().st_size,
                created_at=_mtime(child),
            )
        )
    return found


@router.get("/backups/{name}")
def download_backup(name: str, request: Request) -> FileResponse:
    safe = _safe_backup_name(name)
    base = request.app.state.paths.data
    target = base / safe
    if target.is_symlink() or not target.is_file():
        raise BackupNotFound("backup not found")
    if target.resolve().parent != base.resolve():
        raise BackupNotFound("backup not found")
    request.app.state.log.info("backup.downloaded", name=safe)
    return FileResponse(
        target,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{safe}"'},
    )


def _mtime(path: Path) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(
        timespec="seconds"
    )
