from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass

SESSION_COOKIE = "downcroc_web"
CSRF_HEADER = "x-csrf"


@dataclass(frozen=True)
class Session:
    id: str
    csrf: str
    expires_at: float


class WebSessions:
    """In-memory nonce and cookie session store for the browser client.

    The daemon is single-process, so a lock plus dicts is enough. A restart
    drops every session and the browser has to run `downcroc ui` again.
    """

    def __init__(self, *, session_ttl_s: float, nonce_ttl_s: float) -> None:
        self._lock = threading.Lock()
        self._session_ttl_s = session_ttl_s
        self._nonce_ttl_s = nonce_ttl_s
        self._nonces: dict[str, float] = {}
        self._sessions: dict[str, Session] = {}

    def create_nonce(self) -> tuple[str, float]:
        with self._lock:
            self._prune()
            nonce = secrets.token_urlsafe(24)
            expires_at = time.time() + self._nonce_ttl_s
            self._nonces[nonce] = expires_at
            return nonce, expires_at

    def redeem(self, nonce: str | None) -> Session | None:
        if not nonce:
            return None
        with self._lock:
            self._prune()
            expires_at = self._nonces.pop(nonce, None)
            if expires_at is None or expires_at < time.time():
                return None
            return self._create()

    def by_cookie(self, session_id: str | None) -> Session | None:
        if not session_id:
            return None
        with self._lock:
            self._prune()
            session = self._sessions.get(session_id)
            if session is None:
                return None
            if session.expires_at < time.time():
                self._sessions.pop(session_id, None)
                return None
            return session

    def revoke(self, session_id: str | None) -> None:
        if not session_id:
            return
        with self._lock:
            self._sessions.pop(session_id, None)

    def _create(self) -> Session:
        session = Session(
            id=secrets.token_urlsafe(32),
            csrf=secrets.token_urlsafe(24),
            expires_at=time.time() + self._session_ttl_s,
        )
        self._sessions[session.id] = session
        return session

    def _prune(self) -> None:
        now = time.time()
        for nonce, expires_at in list(self._nonces.items()):
            if expires_at < now:
                self._nonces.pop(nonce, None)
        for session_id, session in list(self._sessions.items()):
            if session.expires_at < now:
                self._sessions.pop(session_id, None)
