from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import sys
import tempfile
from pathlib import Path

from packaging.utils import InvalidWheelFilename, parse_wheel_filename

from downcroc.cli.context import load
from downcroc.cli.errors import CliError
from downcroc.cli.install_health import probe
from downcroc.cli.install_health import repair as repair_install
from downcroc.cli.output import json_out, record
from downcroc.cli.updater import environment, release, switch
from downcroc.runtime.install_layout import install_prefix, is_link, venv_link
from downcroc.runtime.service.lifecycle import start, status, stop
from downcroc.version import __version__


def _check(args: object, ui) -> int:
    current = __version__
    payload, latest, _ = release.target(args)
    body = {
        "current": current,
        "latest": latest,
        "url": payload.get("html_url"),
        "notes": payload.get("body") or "",
    }
    if ui.json_mode:
        json_out(body)
        return 0
    row = {"current": current, "latest": latest}
    if body["url"]:
        row["url"] = body["url"]
    record(row)
    release.notes(body["notes"], ui)
    return 0


def _emit(ui):
    if ui.json_mode:
        return None

    def write(line: str) -> None:
        print(line, end="", flush=True)

    return write


def _build(
    prefix: Path,
    directory: Path,
    payload: dict,
    local: Path | None,
    ui,
    base_python: Path,
):
    if local is not None:
        wheel, expected = local, None
    else:
        wheel, expected = release.wheel(payload, directory)
    if expected is not None:
        actual = hashlib.sha256(wheel.read_bytes()).hexdigest()
        if not hmac.compare_digest(actual, expected):
            raise CliError(
                "the wheel checksum does not match",
                code="checksum_failed",
            )
    try:
        name, parsed, _, _ = parse_wheel_filename(wheel.name)
    except (InvalidWheelFilename, ValueError) as error:
        raise CliError(
            "the wheel name is invalid",
            code="wheel_invalid",
            hint=wheel.name,
        ) from error
    if str(name).replace("_", "-") != "downcroc":
        raise CliError(
            "the wheel is not a downcroc release",
            code="wheel_invalid",
            hint=wheel.name,
        )
    version = str(parsed)
    if not ui.json_mode:
        print(ui.dim(f"building downcroc {version}..."), flush=True)
    target = environment.new_target(prefix, version)
    try:
        environment.create_venv(base_python, target)
        environment.install_wheel(target, wheel, on_line=_emit(ui))
        environment.verify_venv(target, version)
    except BaseException:
        environment.discard(target)
        raise
    return target, version


def _base_python() -> Path:
    health = repair_install()
    if health.status == "unrecoverable" or health.base_python is None:
        raise CliError(
            "the managed install cannot be repaired",
            code="install_unrecoverable",
            hint=health.fix,
        )
    return health.base_python


def _activate(prefix: Path, target: Path, paths, settings, was_running: bool, ui, args):
    stopped = False
    switched = False
    previous: Path | None = None
    try:
        if was_running:
            if not ui.json_mode:
                print(ui.dim("stopping the daemon..."), flush=True)
            stop(paths, settings)
            stopped = True
        previous = switch.activate(prefix, target)
        switched = True
        healthy = probe()
        if not healthy.ok:
            raise CliError(
                "the installed release is not healthy",
                code="install_unhealthy",
                hint=healthy.fix,
            )
        if stopped and not args.no_restart:
            if not ui.json_mode:
                print(ui.dim("starting the daemon..."), flush=True)
            start(paths, settings, timeout=settings.daemon.start_timeout_s)
    except BaseException as error:
        restored = False
        if switched:
            try:
                switch.rollback(prefix, previous)
                restored = True
            except environment.InstallError:
                restored = False
        else:
            with contextlib.suppress(OSError):
                switch.recover_switch(prefix)
        restart_failure: Exception | None = None
        if stopped and not args.no_restart:
            try:
                start(paths, settings, timeout=settings.daemon.start_timeout_s)
            except (OSError, RuntimeError) as restart_error:
                restart_failure = restart_error
        if not isinstance(error, Exception):
            raise
        detail = getattr(error, "message", None) or str(error)
        if restored:
            detail += "; the previous version was restored"
        if restart_failure is not None:
            detail += f"; the daemon could not restart: {restart_failure}"
        raise CliError(
            "the update could not be activated",
            code=getattr(error, "code", None) or "update_failed",
            hint=detail[-500:],
        ) from error
    return previous, healthy, stopped


def run(args: object) -> int:
    ui = build_ui(args)
    if getattr(args, "check", False):
        return _check(args, ui)
    payload, latest, local = release.target(args)
    current = __version__
    if not args.force and release.version(latest) == release.version(current):
        if ui.json_mode:
            json_out({"current": current, "latest": latest, "changed": False})
        else:
            record({"downcroc": current, "state": "up to date"})
        return 0
    if not args.force and release.version(latest) < release.version(current):
        raise CliError(
            "downgrades require --force",
            code="downgrade_refused",
            hint=f"run downcroc update --version {latest} --force",
        )
    prefix = install_prefix()
    if prefix is None:
        raise CliError(
            "this command must run from an installed downcroc",
            code="not_managed_install",
            hint="use scripts/install.sh or scripts/install.ps1",
        )
    link = venv_link(prefix)
    if os.name == "nt" and link.exists() and not is_link(link):
        raise CliError(
            "the install layout needs migration",
            code="install_migration",
            hint="rerun scripts/install.ps1 once, then run downcroc update again",
        )
    base_python = _base_python()
    switch.recover_switch(prefix)
    paths, settings, _ = load()
    try:
        with tempfile.TemporaryDirectory(prefix="downcroc-update-") as directory:
            target, version = _build(
                prefix,
                Path(directory),
                payload,
                local,
                ui,
                base_python,
            )
    except environment.InstallError as error:
        raise CliError(
            "the update could not be installed",
            code="update_failed",
            hint=str(error)[-500:],
        ) from error
    was_running = status(paths).get("state") == "running"
    previous, healthy, stopped = _activate(
        prefix,
        target,
        paths,
        settings,
        was_running,
        ui,
        args,
    )
    running = Path(sys.prefix).resolve()
    switch.prune(prefix, {target, previous, running})
    body = {
        "current": current,
        "installed": version,
        "url": payload.get("html_url"),
        "previous": str(previous) if previous else None,
        "venv": str(target),
        "restarted": stopped and not args.no_restart,
        "install_health": healthy.status,
    }
    if ui.json_mode:
        json_out(body)
        return 0
    record({"downcroc": version, "previous": current})
    if body["restarted"]:
        record({"service": "restarted"})
    release.notes(payload.get("body") or "", ui)
    return 0


def build_ui(args: object):
    from downcroc.cli.ui.session import build

    return build(args)
