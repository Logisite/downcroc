from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from packaging.version import Version

from downcroc.runtime.install_layout import is_link, remove_link, venv_link

VENV_TIMEOUT_S = 300.0
PIP_TIMEOUT_S = 900.0
CHECK_TIMEOUT_S = 60.0
SAFE_NAME = re.compile(r"[^A-Za-z0-9.+_-]+")


class InstallError(RuntimeError):
    pass


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _run(
    argv: list[str],
    *,
    timeout: float,
    on_line: Callable[[str], None] | None = None,
) -> tuple[int, str]:
    try:
        process = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except OSError as error:
        raise InstallError(str(error)) from error
    expired = threading.Event()

    def stop() -> None:
        expired.set()
        process.kill()

    timer = threading.Timer(timeout, stop)
    timer.daemon = True
    timer.start()
    tail: list[str] = []
    try:
        if process.stdout is not None:
            for line in process.stdout:
                if on_line is not None:
                    on_line(line)
                tail.append(line)
                if len(tail) > 80:
                    tail.pop(0)
        code = process.wait()
    except BaseException:
        process.kill()
        process.wait()
        raise
    finally:
        timer.cancel()
    if expired.is_set():
        raise InstallError(f"the install step timed out after {timeout:.0f}s")
    return code, "".join(tail).strip()


def _safe_version(version: str) -> str:
    return SAFE_NAME.sub("_", version).strip("_") or "unknown"


def new_target(prefix: Path, version: str) -> Path:
    root = venv_link(prefix).parent
    base = root / f"venv-{_safe_version(version)}"
    if not (base.exists() or is_link(base)):
        return base
    stamp = time.strftime("%Y%m%d%H%M%S")
    candidate = base.with_name(f"{base.name}-{stamp}")
    counter = 1
    while candidate.exists() or is_link(candidate):
        candidate = base.with_name(f"{base.name}-{stamp}-{counter}")
        counter += 1
    return candidate


def discard(path: Path) -> None:
    with contextlib.suppress(OSError):
        if is_link(path):
            remove_link(path)
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink(missing_ok=True)


def create_venv(base_python: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or is_link(target):
        raise InstallError(f"the target environment already exists: {target}")
    code, detail = _run(
        [str(base_python), "-m", "venv", str(target)],
        timeout=VENV_TIMEOUT_S,
    )
    if code != 0:
        raise InstallError(detail[-800:] or f"venv exited with {code}")
    if not venv_python(target).is_file():
        raise InstallError(
            f"the new environment has no python at {venv_python(target)}"
        )


def install_wheel(
    venv: Path,
    wheel: Path,
    *,
    on_line: Callable[[str], None] | None = None,
) -> None:
    python = venv_python(venv)
    probe, _ = _run([str(python), "-m", "pip", "--version"], timeout=CHECK_TIMEOUT_S)
    if probe != 0:
        code, detail = _run(
            [str(python), "-m", "ensurepip", "--upgrade"],
            timeout=VENV_TIMEOUT_S,
        )
        if code != 0:
            raise InstallError(detail[-800:] or f"ensurepip exited with {code}")
    code, detail = _run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            str(wheel),
        ],
        timeout=PIP_TIMEOUT_S,
        on_line=on_line,
    )
    if code != 0:
        raise InstallError(detail[-800:] or f"pip exited with {code}")


def verify_venv(venv: Path, expected: str) -> None:
    python = venv_python(venv)
    code, detail = _run(
        [
            str(python),
            "-c",
            (
                "import downcroc; import downcroc.cli.main; "
                "import importlib.metadata as m; print(m.version('downcroc'))"
            ),
        ],
        timeout=CHECK_TIMEOUT_S,
    )
    if code != 0:
        raise InstallError(
            detail[-800:] or "the new environment cannot import downcroc"
        )
    installed = detail.strip().splitlines()[-1] if detail.strip() else ""
    try:
        actual = Version(installed)
    except ValueError as error:
        raise InstallError(
            f"the new environment reports an invalid version: {installed}"
        ) from error
    if actual != Version(expected):
        raise InstallError(f"the new environment reports {actual}, expected {expected}")


def installed_version(venv: Path) -> str | None:
    code, detail = _run(
        [
            str(venv_python(venv)),
            "-c",
            "import importlib.metadata as m; print(m.version('downcroc'))",
        ],
        timeout=CHECK_TIMEOUT_S,
    )
    if code != 0:
        return None
    value = detail.strip().splitlines()[-1] if detail.strip() else ""
    return value or None
