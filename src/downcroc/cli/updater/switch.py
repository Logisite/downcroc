from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from downcroc.cli.updater.environment import (
    InstallError,
    discard,
    installed_version,
    new_target,
)
from downcroc.runtime.install_layout import (
    active_venv,
    is_link,
    venv_link,
    versioned_venvs,
)


def _junction(link: Path, target: Path) -> None:
    # Pass every mklink argument separately. A single pre-quoted command string
    # is re-quoted by subprocess with backslash-escaped quotes, which cmd.exe
    # does not understand, and mklink then rejects the path as malformed.
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise InstallError(detail or f"could not create the venv junction at {link}")


def _switch_windows(link: Path, target: Path) -> None:
    new = link.with_name("venv.new")
    old = link.with_name("venv.old")
    discard(new)
    discard(old)
    _junction(new, target)
    if is_link(link):
        os.rename(link, old)
    elif link.exists():
        raise InstallError(
            "the install layout needs migration; rerun scripts/install.ps1"
        )
    try:
        os.rename(new, link)
    except OSError:
        if is_link(old) and not (link.exists() or is_link(link)):
            os.rename(old, link)
        raise
    discard(old)


def _switch_link(prefix: Path, target: Path) -> None:
    if not (target / "pyvenv.cfg").is_file():
        raise InstallError(f"the replacement environment is incomplete: {target}")
    link = venv_link(prefix)
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        _switch_windows(link, target)
        return
    new = link.with_name("venv.new")
    discard(new)
    new.symlink_to(target.name)
    try:
        os.replace(new, link)
    except OSError:
        discard(new)
        raise


def activate(prefix: Path, target: Path) -> Path | None:
    link = venv_link(prefix)
    previous: Path | None
    if link.exists() and not is_link(link):
        if os.name == "nt":
            raise InstallError(
                "the install layout needs migration; rerun scripts/install.ps1"
            )
        try:
            installed = installed_version(link)
        except InstallError:
            installed = None
        migrated = new_target(prefix, installed or f"legacy-{int(time.time())}")
        os.rename(link, migrated)
        try:
            _switch_link(prefix, target)
        except BaseException:
            if not (link.exists() or is_link(link)):
                os.rename(migrated, link)
            raise
        return migrated
    previous = active_venv(prefix)
    _switch_link(prefix, target)
    return previous


def rollback(prefix: Path, previous: Path | None) -> None:
    if previous is None or not (previous / "pyvenv.cfg").is_file():
        raise InstallError("the previous version is no longer available")
    _switch_link(prefix, previous)


def recover_switch(prefix: Path) -> None:
    link = venv_link(prefix)
    old = link.with_name("venv.old")
    new = link.with_name("venv.new")
    if link.exists() or is_link(link):
        discard(old)
        discard(new)
        return
    if is_link(old):
        os.rename(old, link)
    elif is_link(new):
        os.rename(new, link)


def prune(prefix: Path, keep: set[Path | None]) -> None:
    wanted = {path.resolve() for path in keep if path is not None}
    for venv in versioned_venvs(prefix):
        try:
            resolved = venv.resolve()
        except OSError:
            continue
        if resolved in wanted:
            continue
        discard(venv)
