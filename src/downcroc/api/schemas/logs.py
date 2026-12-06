from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class LogQueryOut(BaseModel):
    items: list[dict[str, Any]]
    total: int
