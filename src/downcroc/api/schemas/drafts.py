from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from downcroc.drafts.domain import Draft


class DraftCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str | None = Field(default=None, max_length=64)
    thread_id: str | None = Field(default=None, max_length=128)
    recipient: str | None = Field(default=None, max_length=320)
    recipient_name: str | None = Field(default=None, max_length=200)
    cc: list[str] = Field(default_factory=list, max_length=100)
    bcc: list[str] = Field(default_factory=list, max_length=100)
    subject: str | None = Field(default=None, max_length=1000)
    text: str = Field(default="", max_length=1_000_000)
    html: str | None = Field(default=None, max_length=1_000_000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=100)


class DraftPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str | None = Field(default=None, max_length=64)
    thread_id: str | None = Field(default=None, max_length=128)
    recipient: str | None = Field(default=None, max_length=320)
    recipient_name: str | None = Field(default=None, max_length=200)
    cc: list[str] | None = Field(default=None, max_length=100)
    bcc: list[str] | None = Field(default=None, max_length=100)
    subject: str | None = Field(default=None, max_length=1000)
    text: str | None = Field(default=None, max_length=1_000_000)
    html: str | None = Field(default=None, max_length=1_000_000)
    attachment_ids: list[str] | None = Field(default=None, max_length=100)


class DraftOut(BaseModel):
    id: str
    account_id: str | None
    thread_id: str | None
    recipient: str | None
    recipient_name: str | None
    cc: list[str]
    bcc: list[str]
    subject: str | None
    text: str
    html: str | None
    attachment_ids: list[str]
    created_at: str
    updated_at: str

    @classmethod
    def of(cls, draft: Draft) -> DraftOut:
        return cls(
            id=draft.id,
            account_id=draft.account_id,
            thread_id=draft.thread_id,
            recipient=draft.recipient,
            recipient_name=draft.recipient_name,
            cc=list(draft.cc),
            bcc=list(draft.bcc),
            subject=draft.subject,
            text=draft.text,
            html=draft.html,
            attachment_ids=list(draft.attachment_ids),
            created_at=draft.created_at,
            updated_at=draft.updated_at,
        )
