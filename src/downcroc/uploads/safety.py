from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path

from downcroc.uploads.errors import UploadRejected

PURPOSES = ("batch_input", "restore", "template")
BATCH_INPUT_TTL_S = 3600
TEMPLATE_TTL_S = 3600
RESTORE_TTL_S = 86_400
CLEANUP_INTERVAL_S = 300
CHUNK = 1024 * 1024
MAX_FILES = 1000
MAX_NAME_LEN = 1024
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


def safe_name(value: str, *, field: str) -> str:
    name = value.strip()
    if not name or len(name) > MAX_NAME_LEN or "\x00" in name:
        raise UploadRejected(f"invalid {field}")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or _WINDOWS_DRIVE.match(normalized):
        raise UploadRejected(f"{field} must not be absolute")
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise UploadRejected(f"{field} must not contain '..'")
    if not parts:
        raise UploadRejected(f"invalid {field}")
    return "/".join(parts)


def valid_id(value: str) -> bool:
    if not value or len(value) > 128 or "\x00" in value:
        return False
    if value.startswith(".") or "/" in value or "\\" in value or value == "..":
        return False
    return value.replace("_", "").replace("-", "").isalnum()


def restrict(path: Path, mode: int) -> None:
    try:
        path.chmod(mode)
    except OSError:
        pass


def ensure_no_symlinks(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_symlink():
            raise UploadRejected("symlinks are not allowed")


def scan_zip(path: Path, *, max_file: int, max_total: int) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            seen: set[str] = set()
            total = 0
            for info in archive.infolist():
                name = info.filename
                safe = safe_name(name.rstrip("/"), field="zip entry")
                key = safe.casefold()
                if key in seen:
                    raise UploadRejected("duplicate zip entry")
                seen.add(key)
                mode = info.external_attr >> 16
                if (mode & 0o120000) == 0o120000:
                    raise UploadRejected("zip symlinks are not allowed")
                if info.file_size > max_file:
                    raise UploadRejected("zip entry is oversized")
                total += info.file_size
                if total > max_total:
                    raise UploadRejected("zip is a bomb")
                if (
                    info.compress_size > 0
                    and info.file_size > 1_000_000
                    and info.file_size / info.compress_size > 100
                ):
                    raise UploadRejected("zip is a bomb")
    except zipfile.BadZipFile as error:
        raise UploadRejected("invalid zip file") from error


def ttl_for(purpose: str) -> int:
    if purpose == "restore":
        return RESTORE_TTL_S
    if purpose == "template":
        return TEMPLATE_TTL_S
    return BATCH_INPUT_TTL_S


def remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
