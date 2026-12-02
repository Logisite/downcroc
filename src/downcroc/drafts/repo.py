from __future__ import annotations

import json
import secrets
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from downcroc.drafts.domain import Draft
from downcroc.drafts.errors import DraftNotFound
from downcroc.runtime.clock import utc_now
from downcroc.store.db.models import DraftRow


def _tuple(raw: str | None) -> tuple[str, ...]:
    try:
        data = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return ()
    if not isinstance(data, list):
        return ()
    return tuple(str(item) for item in data)


def _to_draft(row: DraftRow) -> Draft:
    return Draft(
        id=row.id,
        account_id=row.account_id,
        thread_id=row.thread_id,
        recipient=row.recipient,
        recipient_name=row.recipient_name,
        cc=_tuple(row.cc_json),
        bcc=_tuple(row.bcc_json),
        subject=row.subject,
        text=row.text,
        html=row.html,
        attachment_ids=_tuple(row.attachment_ids_json),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class DraftRepo:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def create(self, draft: Draft) -> Draft:
        with self._sessions.begin() as session:
            session.add(_row(draft))
        return self.get(draft.id)

    def get(self, draft_id: str) -> Draft:
        with self._sessions() as session:
            row = session.get(DraftRow, draft_id)
            if row is None:
                raise DraftNotFound(f"no draft {draft_id}")
            return _to_draft(row)

    def list(self, *, limit: int = 100, offset: int = 0) -> list[Draft]:
        query = (
            select(DraftRow)
            .order_by(DraftRow.updated_at.desc(), DraftRow.id.desc())
            .limit(limit)
            .offset(offset)
        )
        with self._sessions() as session:
            return [_to_draft(row) for row in session.scalars(query)]

    def count(self) -> int:
        from sqlalchemy import func

        with self._sessions() as session:
            return int(session.scalar(select(func.count()).select_from(DraftRow)) or 0)

    def update(self, draft_id: str, values: dict[str, Any]) -> Draft:
        with self._sessions.begin() as session:
            row = session.get(DraftRow, draft_id)
            if row is None:
                raise DraftNotFound(f"no draft {draft_id}")
            _apply(row, values)
            row.updated_at = utc_now()
        return self.get(draft_id)

    def delete(self, draft_id: str) -> None:
        with self._sessions.begin() as session:
            result = session.execute(delete(DraftRow).where(DraftRow.id == draft_id))
            if result.rowcount == 0:
                raise DraftNotFound(f"no draft {draft_id}")


def _row(draft: Draft) -> DraftRow:
    return DraftRow(
        id=draft.id,
        account_id=draft.account_id,
        thread_id=draft.thread_id,
        recipient=draft.recipient,
        recipient_name=draft.recipient_name,
        cc_json=json.dumps(list(draft.cc)),
        bcc_json=json.dumps(list(draft.bcc)),
        subject=draft.subject,
        text=draft.text,
        html=draft.html,
        attachment_ids_json=json.dumps(list(draft.attachment_ids)),
        created_at=draft.created_at,
        updated_at=draft.updated_at,
    )


def _apply(row: DraftRow, values: dict[str, Any]) -> None:
    if "account_id" in values:
        row.account_id = values["account_id"]
    if "thread_id" in values:
        row.thread_id = values["thread_id"]
    if "recipient" in values:
        row.recipient = values["recipient"]
    if "recipient_name" in values:
        row.recipient_name = values["recipient_name"]
    if "subject" in values:
        row.subject = values["subject"]
    if "text" in values:
        row.text = values["text"] or ""
    if "html" in values:
        row.html = values["html"]
    if "cc" in values:
        row.cc_json = json.dumps(values["cc"] or [])
    if "bcc" in values:
        row.bcc_json = json.dumps(values["bcc"] or [])
    if "attachment_ids" in values:
        row.attachment_ids_json = json.dumps(values["attachment_ids"] or [])


def new_draft(values: dict[str, Any]) -> Draft:
    now = utc_now()
    return Draft(
        id="dft_" + secrets.token_hex(16),
        account_id=values.get("account_id"),
        thread_id=values.get("thread_id"),
        recipient=values.get("recipient"),
        recipient_name=values.get("recipient_name"),
        cc=tuple(values.get("cc") or ()),
        bcc=tuple(values.get("bcc") or ()),
        subject=values.get("subject"),
        text=values.get("text") or "",
        html=values.get("html"),
        attachment_ids=tuple(values.get("attachment_ids") or ()),
        created_at=now,
        updated_at=now,
    )
