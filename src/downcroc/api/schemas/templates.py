from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class TemplateWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=64)
    subject: str = Field(min_length=1, max_length=1000)
    text: str = Field(default="", max_length=1_000_000)
    html: str | None = Field(default=None, max_length=1_000_000)
    defaults: dict[str, str] = Field(default_factory=dict)
    reply_to: str | None = Field(default=None, max_length=320)


class TemplateValidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str | None = Field(default=None, max_length=1000)
    text: str | None = Field(default=None, max_length=1_000_000)
    html: str | None = Field(default=None, max_length=1_000_000)
    defaults: dict[str, str] | None = None


class TemplateOut(BaseModel):
    name: str
    subject: str
    text: str
    html: str | None
    defaults: dict[str, str]
    reply_to: str | None
    attachments: list[str]
    variables: list[str]


class TemplateValidateOut(BaseModel):
    name: str
    ok: bool
    errors: list[str]
    variables: list[str]
    covered: list[str]
    missing: list[str]
