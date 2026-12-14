from __future__ import annotations

import base64
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from downcroc.domain.accounts import Account
from downcroc.domain.providers import ProviderSpec
from downcroc.runtime.clock import parse_utc, utc_now
from downcroc.runtime.net import AddressFamilyMode, racing_http_client

SEND_PATH = "/gmail/v1/users/me/messages/send"
PROFILE_PATH = "/gmail/v1/users/me/profile"
_CLIENT_LOCK = threading.Lock()
_CLIENT: httpx.Client | None = None
_CLIENT_FAMILY: AddressFamilyMode | None = None
RATE_REASONS = frozenset(
    {
        "rateLimitExceeded",
        "userRateLimitExceeded",
        "dailyLimitExceeded",
        "RATE_LIMIT_EXCEEDED",
        "QUOTA_EXCEEDED",
        "RESOURCE_EXHAUSTED",
    }
)
DISABLED_REASONS = frozenset({"accessNotConfigured", "SERVICE_DISABLED"})
_RETRY_BODY = re.compile(r"retry(?:-|\s+)after[:\s]+([^\s,;]+)", re.IGNORECASE)


@dataclass(frozen=True)
class GmailSendResult:
    provider_message_id: str
    provider_thread_id: str | None
    accepted_ms: int


@dataclass(frozen=True)
class GmailProfile:
    address: str
    messages_total: int
    threads_total: int
    history_id: str | None


class GmailApiFailure(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        transient: bool = False,
        auth: bool = False,
        quota: bool = False,
        uncertain: bool = False,
        retry_after_s: int | None = None,
        project_id: str | None = None,
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.transient = transient
        self.auth = auth
        self.quota = quota
        self.uncertain = uncertain
        self.retry_after_s = retry_after_s
        self.project_id = project_id
        self.status = status


def send(
    spec: ProviderSpec,
    account: Account,
    access_token: str,
    wire: bytes,
    *,
    timeout_s: float,
    project_id: str | None = None,
    thread_id: str | None = None,
    address_family: AddressFamilyMode = "auto",
) -> GmailSendResult:
    if not spec.api_configured:
        raise GmailApiFailure(
            "gmail_api_not_configured",
            "the provider has no gmail api base url",
        )
    if len(wire) > spec.attachment_max_bytes:
        raise GmailApiFailure(
            "gmail_api_too_large",
            "the message exceeds the provider size limit",
        )
    body: dict[str, Any] = {"raw": base64.urlsafe_b64encode(wire).decode("ascii")}
    if thread_id:
        body["threadId"] = thread_id
    started = time.monotonic()
    response = _request(
        spec,
        "POST",
        SEND_PATH,
        access_token,
        timeout_s,
        json=body,
        project_id=project_id,
        address_family=address_family,
    )
    accepted_ms = round((time.monotonic() - started) * 1000)
    payload = _safe_json(response)
    message_id = _text(payload.get("id"))
    if message_id is None:
        raise GmailApiFailure(
            "gmail_api_bad_response",
            "the api accepted the request without a message id",
            uncertain=True,
            project_id=project_id,
        )
    return GmailSendResult(
        provider_message_id=message_id,
        provider_thread_id=_text(payload.get("threadId")),
        accepted_ms=accepted_ms,
    )


def profile(
    spec: ProviderSpec,
    access_token: str,
    *,
    timeout_s: float,
    project_id: str | None = None,
    address_family: AddressFamilyMode = "auto",
) -> GmailProfile:
    if not spec.api_configured:
        raise GmailApiFailure(
            "gmail_api_not_configured",
            "the provider has no gmail api base url",
        )
    response = _request(
        spec,
        "GET",
        PROFILE_PATH,
        access_token,
        timeout_s,
        project_id=project_id,
        address_family=address_family,
    )
    payload = _json(response, project_id)
    address = payload.get("emailAddress")
    if not isinstance(address, str) or not address:
        raise GmailApiFailure(
            "gmail_api_bad_response",
            "the profile response has no email address",
            project_id=project_id,
        )
    return GmailProfile(
        address=address,
        messages_total=_count(payload.get("messagesTotal")),
        threads_total=_count(payload.get("threadsTotal")),
        history_id=_text(payload.get("historyId")),
    )


def _request(
    spec: ProviderSpec,
    method: str,
    path: str,
    access_token: str,
    timeout_s: float,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    project_id: str | None = None,
    history: bool = False,
    address_family: AddressFamilyMode = "auto",
) -> httpx.Response:
    url = f"{spec.api_base_url.rstrip('/')}{path}"
    headers = {"Authorization": f"Bearer {access_token}"}
    if json is not None:
        headers["Content-Type"] = "application/json"
    try:
        response = _client(address_family).request(
            method,
            url,
            headers=headers,
            json=json,
            params=params,
            timeout=timeout_s,
        )
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        raise GmailApiFailure(
            "gmail_api_unavailable",
            "the gmail api could not be reached",
            transient=True,
            project_id=project_id,
        ) from error
    except httpx.HTTPError as error:
        raise GmailApiFailure(
            "gmail_api_unavailable",
            "the gmail api request did not complete",
            transient=True,
            uncertain=True,
            project_id=project_id,
        ) from error
    if response.status_code >= 400:
        raise _failure(response, project_id, history=history)
    return response


def _client(address_family: AddressFamilyMode = "auto") -> httpx.Client:
    """One pooled racing client per address-family policy.

    The family is baked into the connection pool's network backend, so
    changing policy rebuilds the pooled client instead of silently
    reusing one connected under the old policy.
    """
    global _CLIENT, _CLIENT_FAMILY
    with _CLIENT_LOCK:
        if _CLIENT is None or _CLIENT.is_closed or _CLIENT_FAMILY != address_family:
            if _CLIENT is not None and not _CLIENT.is_closed:
                _CLIENT.close()
            _CLIENT = racing_http_client(
                address_family,
                trust_env=True,
                follow_redirects=False,
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            )
            _CLIENT_FAMILY = address_family
        return _CLIENT


def close() -> None:
    """Close the shared client on daemon shutdown."""
    global _CLIENT, _CLIENT_FAMILY
    with _CLIENT_LOCK:
        client, _CLIENT = _CLIENT, None
        _CLIENT_FAMILY = None
    if client is not None and not client.is_closed:
        client.close()


def _failure(
    response: httpx.Response,
    project_id: str | None,
    *,
    history: bool = False,
) -> GmailApiFailure:
    payload = _safe_json(response)
    reasons = _reasons(payload)
    message = _error_message(payload) or f"gmail api returned {response.status_code}"
    status = response.status_code
    if history and (status == 404 or (status == 400 and "invalidArgument" in reasons)):
        return GmailApiFailure(
            "gmail_history_expired",
            message,
            project_id=project_id,
            status=status,
        )
    if status == 401:
        return GmailApiFailure(
            "gmail_api_unauthorized",
            message,
            auth=True,
            project_id=project_id,
            status=status,
        )
    if status == 403 and reasons & DISABLED_REASONS:
        return GmailApiFailure(
            "gmail_api_disabled",
            message,
            project_id=_project(payload) or project_id,
            status=status,
        )
    if status == 403 and reasons & RATE_REASONS:
        return GmailApiFailure(
            "gmail_api_quota",
            message,
            quota=True,
            retry_after_s=_retry_after(response, message),
            project_id=project_id,
            status=status,
        )
    if status == 429:
        return GmailApiFailure(
            "gmail_api_quota",
            message,
            quota=True,
            retry_after_s=_retry_after(response, message),
            project_id=project_id,
            status=status,
        )
    if status >= 500:
        return GmailApiFailure(
            "gmail_api_unavailable",
            message,
            transient=True,
            uncertain=True,
            project_id=project_id,
            status=status,
        )
    if status == 403:
        return GmailApiFailure(
            "gmail_api_forbidden",
            message,
            project_id=project_id,
            status=status,
        )
    return GmailApiFailure(
        "gmail_api_failed",
        message,
        project_id=project_id,
        status=status,
    )


def _safe_json(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _json(response: httpx.Response, project_id: str | None) -> dict[str, Any]:
    payload = _safe_json(response)
    if not payload:
        raise GmailApiFailure(
            "gmail_api_bad_response",
            "the gmail api returned an empty response",
            project_id=project_id,
        )
    return payload


def _reasons(payload: dict[str, Any]) -> set[str]:
    error = payload.get("error")
    if not isinstance(error, dict):
        return set()
    reasons: set[str] = set()
    raw = error.get("errors")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("reason"), str):
                reasons.add(item["reason"])
    status = error.get("status")
    if isinstance(status, str):
        reasons.add(status)
    details = error.get("details")
    if isinstance(details, list):
        for item in details:
            if isinstance(item, dict) and isinstance(item.get("reason"), str):
                reasons.add(item["reason"])
    return reasons


def _error_message(payload: dict[str, Any]) -> str | None:
    error = payload.get("error")
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return error["message"][:500]
    return None


def _project(payload: dict[str, Any]) -> str | None:
    error = payload.get("error")
    if not isinstance(error, dict):
        return None
    details = error.get("details")
    if not isinstance(details, list):
        return None
    for item in details:
        if not isinstance(item, dict):
            continue
        metadata = item.get("metadata")
        if not isinstance(metadata, dict):
            continue
        consumer = metadata.get("consumer")
        if isinstance(consumer, str) and consumer.startswith("projects/"):
            return consumer.split("/", 1)[1]
    return None


def _retry_after(response: httpx.Response, message: str) -> int | None:
    candidates = [
        item
        for item in (
            _retry_seconds(response.headers.get("Retry-After")),
            _retry_seconds(_body_retry(message)),
        )
        if item is not None
    ]
    return max(candidates) if candidates else None


def _body_retry(message: str) -> str | None:
    match = _RETRY_BODY.search(message or "")
    return match.group(1).strip().rstrip(".") if match else None


def _retry_seconds(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return max(0, int(value.strip()))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except TypeError, ValueError:
        when = None
    if when is None:
        try:
            when = parse_utc(value)
        except ValueError:
            return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0, int((when - parse_utc(utc_now())).total_seconds()))


def _message_id(response: httpx.Response) -> str | None:
    payload = _safe_json(response)
    value = payload.get("id")
    return value if isinstance(value, str) and value else None


def _count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
