from __future__ import annotations

import os
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"
LINK_NAME = "venv"


def install_prefix() -> Path | None:
    """Return the managed install prefix that owns the running interpreter.

    A managed install has a stable ``venv`` link (a symlink on POSIX, a
    junction on Windows) that points at the active ``venv-<version>``
    directory. Resolving ``sys.prefix`` therefore lands on either the link
    or the versioned directory, and both name the same prefix.
    """
    venv = Path(sys.prefix).resolve()
    if venv.name != LINK_NAME and not venv.name.startswith(f"{LINK_NAME}-"):
        return None
    if venv.parent.name == "downcroc" and venv.parent.parent.name == "share":
        return venv.parent.parent.parent
    return venv.parent


def venv_link(prefix: Path) -> Path:
    if WINDOWS:
        return prefix / LINK_NAME
    return prefix / "share" / "downcroc" / LINK_NAME


def managed_venv(prefix: Path | None = None) -> Path | None:
    prefix = prefix or install_prefix()
    if prefix is None:
        return None
    link = venv_link(prefix)
    if (link / "pyvenv.cfg").is_file():
        return link
    return None


def active_venv(prefix: Path) -> Path | None:
    link = managed_venv(prefix)
    if link is None:
        return None
    try:
        return link.resolve()
    except OSError:
        return link


def venv_roots(prefix: Path) -> list[Path]:
    if WINDOWS:
        return [prefix]
    return [prefix / "share" / "downcroc"]


def versioned_venvs(prefix: Path) -> list[Path]:
    found: list[Path] = []
    for root in venv_roots(prefix):
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.name.startswith(f"{LINK_NAME}-"):
                continue
            if (entry / "pyvenv.cfg").is_file():
                found.append(entry)
    return sorted(dict.fromkeys(found))


def is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(os.path, "isjunction", None)
    return bool(is_junction and is_junction(path))


def remove_link(path: Path) -> None:
    """Remove a symlink or junction without following it."""
    if path.is_symlink():
        try:
            path.unlink(missing_ok=True)
        except IsADirectoryError, PermissionError:
            os.rmdir(path)
        return
    is_junction = getattr(os.path, "isjunction", None)
    if is_junction and is_junction(path):
        os.rmdir(path)
        return
    path.unlink(missing_ok=True)


def launchers(prefix: Path) -> list[Path]:
    return [prefix / "bin" / "downcroc", prefix / "bin" / "downcroc.cmd"]


def install_trees(prefix: Path) -> list[Path]:
    """Return only install-owned trees, never the config or data directory."""
    found: list[Path] = []
    link = venv_link(prefix)
    if link.exists() or is_link(link):
        found.append(link)
    found.extend(versioned_venvs(prefix))
    return list(dict.fromkeys(found))
