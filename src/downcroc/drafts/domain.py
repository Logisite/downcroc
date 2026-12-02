from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Draft:
    id: str
    account_id: str | None
    thread_id: str | None
    recipient: str | None
    recipient_name: str | None
    cc: tuple[str, ...]
    bcc: tuple[str, ...]
    subject: str | None
    text: str
    html: str | None
    attachment_ids: tuple[str, ...]
    created_at: str
    updated_at: str
