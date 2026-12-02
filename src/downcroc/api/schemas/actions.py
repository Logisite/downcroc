from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field


class ActionOut(BaseModel):
    enabled: bool
    reason: str | None = None
    code: str | None = None
    requires_confirmation: bool = False
    danger: bool = False


class BlockerOut(BaseModel):
    code: str
    message: str
    next_step: str | None = None


class ActionsMixin(BaseModel):
    actions: dict[str, ActionOut] = Field(default_factory=dict)
    blockers: list[BlockerOut] = Field(default_factory=list)
    as_of: str | None = None


@dataclass(frozen=True)
class Envelope:
    actions: dict[str, ActionOut] = field(default_factory=dict)
    blockers: list[BlockerOut] = field(default_factory=list)
    as_of: str = ""

    def as_kwargs(self) -> dict[str, object]:
        return {
            "actions": self.actions,
            "blockers": self.blockers,
            "as_of": self.as_of or None,
        }
