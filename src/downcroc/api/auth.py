from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from downcroc.runtime.config.schema import Settings
from downcroc.web.session import CSRF_HEADER, SESSION_COOKIE

if TYPE_CHECKING:
    from downcroc.web.session import WebSessions

PUBLIC_API_PATH = "/api/health"
PUBLIC_HANDOFF_PATH = "/api/ui/handoff"
LOOPBACK_ALIASES = {
    "127.0.0.1": {"127.0.0.1", "localhost"},
    "::1": {"[::1]", "localhost"},
    "localhost": {"127.0.0.1", "[::1]", "localhost"},
}
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _authority(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def _allowed_hosts(settings: Settings) -> set[str]:
    port = settings.daemon.port
    names = LOOPBACK_ALIASES.get(settings.daemon.host, {settings.daemon.host})
    return {f"{_authority(name)}:{port}" for name in names}


def _allowed_origins(hosts: set[str], dev_origins: list[str]) -> set[str]:
    return {f"http://{host}" for host in hosts} | set(dev_origins)


def _bearer(headers: Headers, token: str) -> bool:
    if not token:
        return False
    value = headers.get("authorization")
    if value is None:
        return False
    scheme, separator, credential = value.partition(" ")
    if not separator or scheme.lower() != "bearer":
        return False
    credential = credential.strip()
    if not credential or " " in credential:
        return False
    return secrets.compare_digest(credential, token)


def _cookie(headers: Headers, name: str) -> str | None:
    raw = headers.get("cookie")
    if not raw:
        return None
    for part in raw.split(";"):
        key, separator, value = part.strip().partition("=")
        if separator and key == name:
            return value
    return None


def _reject(
    status: int,
    error: str,
    message: str,
    *,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        {"error": error, "message": message, "status": status},
        status_code=status,
        headers=headers,
    )


def _authenticate(scope: Scope, kind: str) -> None:
    state = scope.setdefault("state", {})
    state["auth_kind"] = kind


class ApiAuthMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        token: str,
        settings: Settings,
        log,
        sessions: WebSessions | None = None,
    ) -> None:
        self.app = app
        self.token = token
        self.log = log
        self.sessions = sessions
        hosts = _allowed_hosts(settings)
        self.hosts = hosts
        self.origins = _allowed_origins(hosts, settings.web.dev_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        host = (headers.get("host") or "").lower()
        if host not in self.hosts:
            self._log_reject(scope, "forbidden_host")
            response = _reject(
                403,
                "forbidden_host",
                "the Host header is not trusted",
            )
            await response(scope, receive, send)
            return
        origin = headers.get("origin")
        if origin is not None and origin.lower() not in self.origins:
            self._log_reject(scope, "forbidden_origin")
            response = _reject(
                403,
                "forbidden_origin",
                "the Origin header is not trusted",
            )
            await response(scope, receive, send)
            return
        path = scope.get("path", "")
        if path == PUBLIC_API_PATH or not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET").upper()
        if path == PUBLIC_HANDOFF_PATH:
            if _bearer(headers, self.token):
                _authenticate(scope, "bearer")
                await self.app(scope, receive, send)
                return
            self._log_reject(scope, "unauthorized")
            response = _reject(
                401,
                "unauthorized",
                "the handoff requires the daemon bearer token",
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        if _bearer(headers, self.token):
            _authenticate(scope, "bearer")
            await self.app(scope, receive, send)
            return
        session = self._cookie_session(headers)
        if session is not None:
            if method in SAFE_METHODS:
                _authenticate(scope, "cookie")
                await self.app(scope, receive, send)
                return
            token = headers.get(CSRF_HEADER) or ""
            if token and secrets.compare_digest(token, session.csrf):
                _authenticate(scope, "cookie")
                await self.app(scope, receive, send)
                return
            self._log_reject(scope, "csrf_invalid")
            response = _reject(
                403,
                "csrf_invalid",
                "the request is missing a valid CSRF token",
            )
            await response(scope, receive, send)
            return
        if path.startswith("/api/ui/"):
            self._log_reject(scope, "session_expired")
            response = _reject(
                401,
                "session_expired",
                "the browser session is missing or expired",
            )
            await response(scope, receive, send)
            return
        self._log_reject(scope, "unauthorized")
        response = _reject(
            401,
            "unauthorized",
            "a valid daemon bearer token is required",
            headers={"WWW-Authenticate": "Bearer"},
        )
        await response(scope, receive, send)
        return

    def _cookie_session(self, headers: Headers):
        if self.sessions is None:
            return None
        return self.sessions.by_cookie(_cookie(headers, SESSION_COOKIE))

    def _log_reject(self, scope: Scope, reason: str) -> None:
        client = scope.get("client")
        self.log.warning(
            "api.auth_rejected",
            reason=reason,
            client=f"{client[0]}:{client[1]}" if client else "unknown",
            path=scope.get("path", ""),
        )
