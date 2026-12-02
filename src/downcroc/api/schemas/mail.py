from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class MailSend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_request_id: str = Field(min_length=1, max_length=128)
    thread_id: str | None = Field(default=None, max_length=128)
    account_id: str | None = Field(default=None, max_length=64)
    recipient: str | None = Field(default=None, max_length=320)
    recipient_name: str | None = Field(default=None, max_length=200)
    cc: list[str] = Field(default_factory=list, max_length=100)
    bcc: list[str] = Field(default_factory=list, max_length=100)
    reply_all: bool = False
    subject: str | None = Field(default=None, max_length=1000)
    text: str = Field(min_length=1, max_length=1_000_000)
    html: str | None = Field(default=None, max_length=1_000_000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=100)
    send_now: bool = False


class MailPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: str | None = Field(default=None, max_length=128)
    account_id: str | None = Field(default=None, max_length=64)
    recipient: str | None = Field(default=None, max_length=320)
    recipient_name: str | None = Field(default=None, max_length=200)
    cc: list[str] = Field(default_factory=list, max_length=100)
    bcc: list[str] = Field(default_factory=list, max_length=100)
    reply_all: bool = False
    subject: str | None = Field(default=None, max_length=1000)
    text: str = Field(min_length=1, max_length=1_000_000)
    html: str | None = Field(default=None, max_length=1_000_000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=100)
    send_now: bool = False


class MailAttachmentOut(BaseModel):
    id: str
    filename: str
    content_type: str
    size: int
    hash: str


class MailPreviewOut(BaseModel):
    subject: str
    text: str
    html: str | None
    attachments: list[PreviewAttachmentOut]
    warnings: list[str] = Field(default_factory=list)
    blockers: list[dict[str, object]] = Field(default_factory=list)
    eta: dict[str, object] | None = None
    recipient: str
    cc: list[str] = Field(default_factory=list)
    bcc: list[str] = Field(default_factory=list)
    in_reply_to: str | None = None
    references: list[str] = Field(default_factory=list)
    thread_root_job_id: str | None = None
    parent_job_id: str | None = None


class PreviewAttachmentOut(BaseModel):
    filename: str
    content_type: str
    size: int
    content_id: str | None = None
    inline: bool = False


class JobPreviewOut(BaseModel):
    job_id: str
    recipient: str
    subject: str
    text: str
    html: str | None
    attachments: list[PreviewAttachmentOut]
    cc: list[str] = Field(default_factory=list)
    bcc: list[str] = Field(default_factory=list)
