from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from downcroc.runtime.config.schema import Settings
from downcroc.runtime.logging.setup import EventLogger
from downcroc.uploads.errors import UploadNotFound, UploadRejected
from downcroc.uploads.safety import (
    CHUNK,
    CLEANUP_INTERVAL_S,
    MAX_FILES,
    PURPOSES,
    ensure_no_symlinks,
    remove_tree,
    restrict,
    safe_name,
    scan_zip,
    ttl_for,
    valid_id,
)


@dataclass(frozen=True)
class UploadFileInfo:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class UploadRecord:
    upload_id: str
    purpose: str
    root: str
    files: tuple[UploadFileInfo, ...]
    expires_at: float

    def out(self) -> dict[str, Any]:
        return {
            "upload_id": self.upload_id,
            "purpose": self.purpose,
            "root": self.root,
            "files": [
                {"name": f.name, "size": f.size, "sha256": f.sha256} for f in self.files
            ],
            "expires_at": time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.expires_at)
            ),
        }


class UploadsService:
    """One staged-upload spool for path-based services."""

    def __init__(self, root: Path, settings: Settings, log: EventLogger) -> None:
        self._root = root
        self._settings = settings
        self._log = log
        self._task: asyncio.Task[None] | None = None
        self._root.mkdir(parents=True, exist_ok=True)
        restrict(self._root, 0o700)

    @property
    def staging_root(self) -> Path:
        return self._root

    async def stage(
        self,
        purpose: str,
        root_name: str,
        uploads: list[UploadFile],
    ) -> UploadRecord:
        if purpose not in PURPOSES:
            self._rejected(None, purpose, "unknown purpose")
            raise UploadRejected(f"unknown purpose {purpose!r}")
        safe_root = safe_name(root_name or "upload", field="root")
        if not uploads:
            self._rejected(None, purpose, "no files")
            raise UploadRejected("no files were uploaded")
        if len(uploads) > MAX_FILES:
            self._rejected(None, purpose, "too many files")
            raise UploadRejected("too many files")

        upload_id = secrets.token_urlsafe(24)
        max_file = self._settings.intake.max_file_bytes
        max_total = self._settings.intake.max_upload_bytes
        staged_dir = self._root / upload_id
        tmp_dir = self._root / f".{upload_id}.tmp"
        if staged_dir.exists() or tmp_dir.exists():
            raise UploadRejected("could not allocate upload id")
        tmp_dir.mkdir(mode=0o700)
        try:
            restrict(tmp_dir, 0o700)
            seen: set[str] = set()
            total = 0
            infos: list[UploadFileInfo] = []
            for upload in uploads:
                name = safe_name(upload.filename or "", field="name")
                key = name.casefold()
                if key in seen:
                    self._rejected(upload_id, purpose, "duplicate name")
                    raise UploadRejected(f"duplicate file name {name!r}")
                seen.add(key)
                target = tmp_dir / name
                target.parent.mkdir(parents=True, exist_ok=True)
                restrict(target.parent, 0o700)
                digest = hashlib.sha256()
                size = 0
                with target.open("wb") as out:
                    while True:
                        chunk = await upload.read(CHUNK)
                        if not chunk:
                            break
                        size += len(chunk)
                        total += len(chunk)
                        if size > max_file:
                            raise UploadRejected(
                                f"{name} exceeds the {max_file} byte limit"
                            )
                        if total > max_total:
                            raise UploadRejected(
                                f"upload exceeds the {max_total} byte total limit"
                            )
                        digest.update(chunk)
                        out.write(chunk)
                restrict(target, 0o600)
                infos.append(
                    UploadFileInfo(name=name, size=size, sha256=digest.hexdigest())
                )
                if name.casefold().endswith(".zip"):
                    scan_zip(target, max_file=max_file, max_total=max_total)
            ensure_no_symlinks(tmp_dir)
            record = UploadRecord(
                upload_id=upload_id,
                purpose=purpose,
                root=safe_root,
                files=tuple(infos),
                expires_at=time.time() + ttl_for(purpose),
            )
            meta = record.out()
            meta["expires_at_epoch"] = record.expires_at
            (tmp_dir / "upload.json").write_text(json.dumps(meta), encoding="utf-8")
            restrict(tmp_dir / "upload.json", 0o600)
            os.rename(tmp_dir, staged_dir)
        except Exception as error:
            remove_tree(tmp_dir)
            self._rejected(upload_id, purpose, _reason(error))
            raise
        self._log.info(
            "upload.staged",
            upload=upload_id,
            purpose=purpose,
            files=len(infos),
            bytes=total,
            sha256=_combined_hash(infos),
        )
        return record

    def discard(self, upload_id: str, reason: str = "client") -> None:
        path = self._dir(upload_id, missing_ok=True)
        if not path.exists():
            raise UploadNotFound(f"no upload {upload_id}")
        remove_tree(path)
        self._log.info("upload.discarded", upload=upload_id, reason=reason)

    def get(self, upload_id: str) -> UploadRecord:
        path = self._dir(upload_id, missing_ok=True)
        if not path.is_dir():
            raise UploadNotFound(f"no upload {upload_id}")
        meta = path / "upload.json"
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise UploadNotFound(f"no upload {upload_id}") from error
        expires = float(data.get("expires_at_epoch", 0) or 0)
        if expires and expires < time.time():
            self._expire(upload_id, path)
            raise UploadRejected("upload expired")
        files = tuple(
            UploadFileInfo(name=f["name"], size=int(f["size"]), sha256=f["sha256"])
            for f in data.get("files", [])
        )
        return UploadRecord(
            upload_id=upload_id,
            purpose=str(data.get("purpose", "")),
            root=str(data.get("root", "upload")),
            files=files,
            expires_at=expires or time.time(),
        )

    def resolve_batch_input(self, upload_id: str) -> Path:
        root = self._active_dir(upload_id)
        for name in ("campaign.json", "campaign.csv"):
            candidate = root / name
            if candidate.is_file():
                return candidate
        matches = [
            p
            for p in root.rglob("*")
            if p.is_file()
            and p.name != "upload.json"
            and p.suffix.lower() in {".json", ".csv"}
        ]
        if len(matches) == 1:
            return matches[0]
        raise UploadRejected("could not find a campaign source in the upload")

    def resolve_source_file(self, upload_id: str, *names: str) -> Path:
        root = self._active_dir(upload_id)
        for name in names:
            candidate = root / name
            if candidate.is_file():
                return candidate
        matches = [
            p for p in root.rglob("*.json") if p.is_file() and p.name != "upload.json"
        ]
        if len(matches) == 1:
            return matches[0]
        raise UploadRejected("could not find a source file in the upload")

    def resolve_restore(self, upload_id: str) -> Path:
        root = self._active_dir(upload_id)
        matches = [
            p
            for p in root.rglob("*")
            if p.is_file() and p.name not in {"upload.json", ".restore_requested"}
        ]
        for candidate in matches:
            if candidate.name.endswith(".tar.zst"):
                return candidate
        if len(matches) == 1:
            return matches[0]
        raise UploadRejected("could not find a restore bundle in the upload")

    def discard_upload_id(self, upload_id: str, reason: str = "consumed") -> None:
        self.discard(upload_id, reason=reason)

    def mark_restore_requested(self, upload_id: str) -> None:
        marker = self._dir(upload_id, missing_ok=False) / ".restore_requested"
        marker.touch(mode=0o600)
        restrict(marker, 0o600)

    def cleanup_expired(self) -> int:
        removed = 0
        if not self._root.is_dir():
            return 0
        now = time.time()
        for child in list(self._root.iterdir()):
            if child.name.startswith(".") and child.name.endswith(".tmp"):
                remove_tree(child)
                removed += 1
                continue
            if not child.is_dir():
                continue
            try:
                data = json.loads((child / "upload.json").read_text(encoding="utf-8"))
            except OSError, json.JSONDecodeError:
                remove_tree(child)
                removed += 1
                continue
            expires = float(data.get("expires_at_epoch", 0) or 0)
            if expires and expires < now:
                self._expire(child.name, child)
                removed += 1
        return removed

    def start(self) -> None:
        if self._task is None:
            self.cleanup_expired()
            self._cleanup_consumed_restore()
            self._task = asyncio.create_task(self._sweep(), name="upload-sweeper")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _sweep(self) -> None:
        while True:
            await asyncio.sleep(CLEANUP_INTERVAL_S)
            try:
                self.cleanup_expired()
            except Exception as error:  # noqa: BLE001
                self._log.warning(
                    "upload.rejected",
                    reason="cleanup_failed",
                    error=type(error).__name__,
                )

    def _cleanup_consumed_restore(self) -> None:
        marker = self._root.parent / "restore.pending"
        if marker.exists() or not self._root.is_dir():
            return
        for child in list(self._root.iterdir()):
            if not child.is_dir():
                continue
            if not (child / ".restore_requested").exists():
                continue
            remove_tree(child)
            self._log.info("upload.discarded", upload=child.name, reason="consumed")

    def _active_dir(self, upload_id: str) -> Path:
        self.get(upload_id)
        return self._dir(upload_id, missing_ok=False)

    def _dir(self, upload_id: str, *, missing_ok: bool) -> Path:
        if not valid_id(upload_id):
            raise UploadNotFound(f"no upload {upload_id}")
        path = self._root / upload_id
        if not missing_ok and not path.is_dir():
            raise UploadNotFound(f"no upload {upload_id}")
        return path

    def _expire(self, upload_id: str, path: Path) -> None:
        remove_tree(path)
        self._log.info("upload.expired", upload=upload_id)

    def _rejected(self, upload: str | None, purpose: str, reason: str) -> None:
        self._log.warning(
            "upload.rejected", upload=upload, purpose=purpose, reason=reason
        )


def require_one_of(*, path: str | None, upload_id: str | None) -> str:
    has_path = path is not None and path != ""
    has_upload = upload_id is not None and upload_id != ""
    if has_path == has_upload:
        raise UploadRejected("exactly one of path or upload_id is required")
    return str(path or upload_id)


def _combined_hash(files: list[UploadFileInfo]) -> str:
    digest = hashlib.sha256()
    for info in sorted(files, key=lambda f: f.name):
        digest.update(info.name.encode())
        digest.update(info.sha256.encode())
    return digest.hexdigest()


def _reason(error: Exception) -> str:
    if isinstance(error, UploadRejected):
        return error.message
    return type(error).__name__
