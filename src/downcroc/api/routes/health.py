from __future__ import annotations

import time
from datetime import UTC, datetime

from fastapi import APIRouter, Request

from downcroc.api.actions import ActionBuilder
from downcroc.version import API_VERSION, __version__

router = APIRouter(prefix="/api")


def _uptime(request: Request) -> float:
    return round(time.monotonic() - request.app.state.started, 3)


def _sending(request: Request) -> dict[str, object]:
    state = request.app.state.services.holds.service_state()
    return {
        "state": "paused" if state.paused else "running",
        "since": state.sending_paused_at,
        "until": state.sending_paused_until,
        "reason": state.sending_paused_reason,
    }


def _sending_block(request: Request) -> dict[str, object]:
    return request.app.state.services.holds.status_block()


def _connectivity(request: Request) -> dict[str, object]:
    services = request.app.state.services
    monitor = getattr(services, "connectivity", None)
    state = getattr(services, "connectivity_state", None)
    enabled = bool(getattr(monitor, "_settings", object()).enabled) if monitor else True
    online = state.online if state is not None else True
    return {
        "online": online,
        "enabled": enabled,
        "since": state.since if state is not None else None,
    }


def _vault(request: Request) -> dict[str, object]:
    status = request.app.state.services.vault.status()
    return {
        "state": status.state,
        "unlocked_at": status.unlocked_at,
        "attempts_left": status.attempts_left,
        "retry_after_s": status.retry_after_s,
    }


@router.get("/health")
def health(request: Request) -> dict[str, object]:
    return {
        "status": "ok",
        "version": __version__,
        "api_version": API_VERSION,
        "pid": request.app.state.pid,
        "uptime_s": _uptime(request),
        "sending": _sending(request)["state"],
        "connectivity": _connectivity(request),
    }


@router.get("/status")
def status(request: Request) -> dict[str, object]:
    envelope = ActionBuilder(request.app.state.services).service()
    return {
        "state": "running",
        "version": __version__,
        "api_version": API_VERSION,
        "pid": request.app.state.pid,
        "started_at": datetime.fromtimestamp(
            request.app.state.started_at, tz=UTC
        ).isoformat(timespec="seconds"),
        "uptime_s": _uptime(request),
        "vault": _vault(request),
        "sending": _sending_block(request),
        "connectivity": _connectivity(request),
        **envelope.as_kwargs(),
    }
