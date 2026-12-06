from __future__ import annotations

import hashlib

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from downcroc.domain.errors_base import DomainError
from downcroc.version import API_VERSION, __version__
from downcroc.web.security import apply
from downcroc.web.session import SESSION_COOKIE

router = APIRouter()

_LOGIN_ERROR_PAGE = (
    "<!doctype html><html><head><title>downcroc sign-in link invalid</title></head>"
    "<body><h1>This sign-in link is invalid</h1>"
    "<p>The link was already used or has expired.</p>"
    "<p>Run <code>downcroc ui</code> to get a new one.</p></body></html>"
)


class WebAuthError(DomainError):
    def __init__(
        self, message: str, *, code: str, status: int, hint: str | None = None
    ) -> None:
        super().__init__(message, hint=hint)
        self.code = code
        self.status = status


def session_hint(value: str | None) -> str:
    if not value:
        return "none"
    return hashlib.sha256(value.encode()).hexdigest()[:12]


@router.post("/api/ui/handoff")
def handoff(request: Request) -> dict[str, object]:
    if getattr(request.state, "auth_kind", None) != "bearer":
        raise WebAuthError(
            "the handoff requires the daemon bearer token",
            code="unauthorized",
            status=401,
            hint="run downcroc ui",
        )
    sessions = request.app.state.web_sessions
    settings = request.app.state.settings
    nonce, _expires_at = sessions.create_nonce()
    base = str(request.base_url).rstrip("/")
    url = f"{base}/login?nonce={nonce}"
    expires_in = int(settings.web.nonce_ttl_s)
    request.app.state.log.info("web.handoff_created", expires_in=expires_in)
    return {"url": url, "expires_in": expires_in}


@router.get("/login")
def login(request: Request, nonce: str = "") -> Response:
    sessions = request.app.state.web_sessions
    session = sessions.redeem(nonce)
    if session is None:
        request.app.state.log.warning("web.login_failed", reason="nonce_invalid")
        return apply(HTMLResponse(_LOGIN_ERROR_PAGE, status_code=401))
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        session.id,
        max_age=int(request.app.state.settings.web.session_ttl_s),
        httponly=True,
        samesite="strict",
        path="/",
    )
    request.app.state.log.info(
        "web.session_created", session_hint=session_hint(session.id)
    )
    return apply(response)


@router.get("/api/ui/session")
def web_session(request: Request) -> dict[str, object]:
    sessions = request.app.state.web_sessions
    session = sessions.by_cookie(request.cookies.get(SESSION_COOKIE))
    if session is None:
        raise WebAuthError(
            "the browser session is missing or expired",
            code="session_expired",
            status=401,
            hint="run downcroc ui",
        )
    services = request.app.state.services
    vault = services.vault.status()
    sending = services.holds.service_state()
    body = {
        "csrf": session.csrf,
        "version": __version__,
        "api_version": API_VERSION,
        "vault": {
            "state": vault.state,
            "unlocked_at": vault.unlocked_at,
            "attempts_left": vault.attempts_left,
            "retry_after_s": vault.retry_after_s,
        },
        "sending": {
            "state": "paused" if sending.paused else "running",
            "reason": sending.sending_paused_reason,
            "until": sending.sending_paused_until,
        },
        "setup": {
            "vault_initialized": services.vault.exists(),
            "accounts": len(services.accounts.list()),
        },
        "capabilities": {"extensions": services.extensions is not None},
    }
    return body


@router.post("/api/ui/logout")
def logout(request: Request) -> dict[str, object]:
    session_id = request.cookies.get(SESSION_COOKIE)
    request.app.state.web_sessions.revoke(session_id)
    request.app.state.log.info("web.logout", session_hint=session_hint(session_id))
    response = Response(content='{"ok": true}', media_type="application/json")
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="strict")
    return apply(response)
