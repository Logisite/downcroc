from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from downcroc.store.repositories.message_inbound import InboundMixin, IngestResult
from downcroc.store.repositories.messages.prune import MessagePruneMixin, PrunableMail
from downcroc.store.repositories.messages.query import MessageQueryMixin
from downcroc.store.repositories.messages.threads import ThreadQueryMixin

__all__ = ["IngestResult", "MessageRepo", "PrunableMail"]


class MessageRepo(
    MessageQueryMixin,
    ThreadQueryMixin,
    MessagePruneMixin,
    InboundMixin,
):
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions
