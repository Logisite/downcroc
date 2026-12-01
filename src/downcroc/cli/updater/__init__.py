from __future__ import annotations

from typing import Any

__all__ = ["run"]


def __getattr__(name: str) -> Any:
    if name == "run":
        from downcroc.cli.updater.command import run

        return run
    raise AttributeError(name)
