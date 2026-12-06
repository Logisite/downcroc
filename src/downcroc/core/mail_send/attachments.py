from __future__ import annotations

import mimetypes

from downcroc.mail.mime.builder import OutgoingAttachment
from downcroc.store.content.store import ContentStore


def materialize_attachments(
    content: ContentStore, ids: list[str]
) -> tuple[OutgoingAttachment, ...]:
    parts: list[OutgoingAttachment] = []
    for attachment_id in ids:
        payload = content.read_bytes(attachment_id)
        filename = attachment_id.rsplit("/", 1)[-1].split("-", 1)[-1]
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        parts.append(
            OutgoingAttachment(
                filename=filename,
                content_type=content_type,
                payload=payload,
            )
        )
    return tuple(parts)
