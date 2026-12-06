from __future__ import annotations

from dataclasses import dataclass
from email.parser import BytesParser
from email.policy import SMTP
from email.utils import getaddresses


@dataclass(frozen=True)
class RenderedAttachment:
    filename: str
    content_type: str
    size: int
    content_id: str | None
    inline: bool


@dataclass(frozen=True)
class RenderedMessage:
    subject: str
    text: str
    html: str | None
    attachments: tuple[RenderedAttachment, ...]
    cc: tuple[str, ...]
    bcc: tuple[str, ...]


def parse_message(wire: bytes) -> RenderedMessage:
    message = BytesParser(policy=SMTP).parsebytes(wire)
    plain = message.get_body(preferencelist=("plain",))
    html = message.get_body(preferencelist=("html",))
    attachments: list[RenderedAttachment] = []
    for part in message.iter_attachments():
        payload = part.get_payload(decode=True) or b""
        attachments.append(
            RenderedAttachment(
                filename=part.get_filename() or "attachment",
                content_type=part.get_content_type(),
                size=len(payload),
                content_id=(part.get("Content-ID") or "").strip("<>") or None,
                inline=part.get_content_disposition() == "inline",
            )
        )
    return RenderedMessage(
        subject=str(message.get("Subject") or ""),
        text=plain.get_content() if plain is not None else "",
        html=html.get_content() if html is not None else None,
        attachments=tuple(attachments),
        cc=tuple(a for _n, a in getaddresses(message.get_all("Cc", [])) if a),
        bcc=tuple(a for _n, a in getaddresses(message.get_all("Bcc", [])) if a),
    )
