from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from downcroc.domain.providers import ProviderSpec
from downcroc.mail.gmail import api
from downcroc.runtime.net import AddressFamilyMode

HISTORY_PATH = "/gmail/v1/users/me/history"
MESSAGES_PATH = "/gmail/v1/users/me/messages"


@dataclass(frozen=True)
class GmailMessageRef:
    id: str
    thread_id: str | None


@dataclass(frozen=True)
class GmailHistoryPage:
    history_id: str | None
    messages: tuple[GmailMessageRef, ...]
    next_page_token: str | None


@dataclass(frozen=True)
class GmailListPage:
    messages: tuple[GmailMessageRef, ...]
    next_page_token: str | None
    result_size_estimate: int


@dataclass(frozen=True)
class ThreadSearch:
    """One RFC Message-ID search, with the scopes that were tried."""

    scope: str
    page: GmailListPage
    sent_results: int
    anywhere_results: int


@dataclass(frozen=True)
class GmailMessage:
    id: str
    thread_id: str | None
    label_ids: tuple[str, ...]
    raw: bytes | None
    message_id_header: str | None
    size: int
    internal_date_ms: int


def history(
    spec: ProviderSpec,
    access_token: str,
    start_history_id: str,
    *,
    timeout_s: float,
    page_token: str | None = None,
    label_id: str | None = None,
    project_id: str | None = None,
    address_family: AddressFamilyMode = "auto",
) -> GmailHistoryPage:
    _require_api(spec)
    params: dict[str, Any] = {
        "startHistoryId": start_history_id,
        "historyTypes": "messageAdded",
    }
    if page_token:
        params["pageToken"] = page_token
    if label_id:
        params["labelId"] = label_id
    response = api._request(
        spec,
        "GET",
        HISTORY_PATH,
        access_token,
        timeout_s,
        params=params,
        project_id=project_id,
        history=True,
        address_family=address_family,
    )
    payload = api._json(response, project_id)
    refs: dict[str, GmailMessageRef] = {}
    for record in _records(payload.get("history")):
        for added in _records(record.get("messagesAdded")):
            message = added.get("message")
            if not isinstance(message, dict):
                continue
            message_id = _text(message.get("id"))
            if message_id is None:
                continue
            refs[message_id] = GmailMessageRef(
                id=message_id,
                thread_id=_text(message.get("threadId")),
            )
    return GmailHistoryPage(
        history_id=_text(payload.get("historyId")),
        messages=tuple(refs.values()),
        next_page_token=_text(payload.get("nextPageToken")),
    )


def list_messages(
    spec: ProviderSpec,
    access_token: str,
    query: str,
    *,
    timeout_s: float,
    page_token: str | None = None,
    max_results: int = 100,
    label_ids: tuple[str, ...] = (),
    include_spam_trash: bool = False,
    project_id: str | None = None,
    address_family: AddressFamilyMode = "auto",
) -> GmailListPage:
    _require_api(spec)
    params: dict[str, Any] = {"q": query, "maxResults": max(1, max_results)}
    if page_token:
        params["pageToken"] = page_token
    if label_ids:
        params["labelIds"] = list(label_ids)
    if include_spam_trash:
        params["includeSpamTrash"] = True
    response = api._request(
        spec,
        "GET",
        MESSAGES_PATH,
        access_token,
        timeout_s,
        params=params,
        project_id=project_id,
        address_family=address_family,
    )
    payload = api._json(response, project_id)
    refs: list[GmailMessageRef] = []
    for item in _records(payload.get("messages")):
        message_id = _text(item.get("id"))
        if message_id is None:
            continue
        refs.append(
            GmailMessageRef(
                id=message_id,
                thread_id=_text(item.get("threadId")),
            )
        )
    estimate = payload.get("resultSizeEstimate")
    return GmailListPage(
        messages=tuple(refs),
        next_page_token=_text(payload.get("nextPageToken")),
        result_size_estimate=estimate
        if isinstance(estimate, int) and not isinstance(estimate, bool)
        else 0,
    )


def find_thread_id(
    spec: ProviderSpec,
    access_token: str,
    message_id: str,
    *,
    timeout_s: float,
    project_id: str | None = None,
    address_family: AddressFamilyMode = "auto",
) -> ThreadSearch:
    """Search Sent first, then anywhere including Spam and Trash.

    A message the user moved out of Sent is still in the mailbox and still has
    its thread id. The second search is only spent when the first is empty, so
    the common case costs one list call.
    """

    cleaned = message_id.strip().strip("<>")
    query = f"rfc822msgid:<{cleaned}>"
    sent = list_messages(
        spec,
        access_token,
        query,
        timeout_s=timeout_s,
        max_results=50,
        label_ids=("SENT",),
        project_id=project_id,
        address_family=address_family,
    )
    if sent.messages and any(ref.thread_id for ref in sent.messages):
        return ThreadSearch(
            scope="sent",
            page=sent,
            sent_results=len(sent.messages),
            anywhere_results=0,
        )
    anywhere = list_messages(
        spec,
        access_token,
        query,
        timeout_s=timeout_s,
        max_results=50,
        include_spam_trash=True,
        project_id=project_id,
        address_family=address_family,
    )
    return ThreadSearch(
        scope="anywhere" if anywhere.messages else "none",
        page=anywhere,
        sent_results=0,
        anywhere_results=len(anywhere.messages),
    )


def find_sent_thread_id(
    spec: ProviderSpec,
    access_token: str,
    message_id: str,
    *,
    timeout_s: float,
    project_id: str | None = None,
    address_family: AddressFamilyMode = "auto",
) -> GmailListPage:
    """Search the account's Sent folder for one RFC Message-ID.

    Kept for callers that need the Sent-only answer. New recovery code uses
    :func:`find_thread_id`, which also searches Spam and Trash.
    """

    cleaned = message_id.strip().strip("<>")
    return list_messages(
        spec,
        access_token,
        f"rfc822msgid:<{cleaned}>",
        timeout_s=timeout_s,
        max_results=50,
        label_ids=("SENT",),
        project_id=project_id,
        address_family=address_family,
    )


def backfill_refs(
    spec: ProviderSpec,
    access_token: str,
    *,
    days: int,
    limit: int,
    timeout_s: float,
    project_id: str | None = None,
    stop: object | None = None,
    since: str | None = None,
    address_family: AddressFamilyMode = "auto",
) -> tuple[GmailMessageRef, ...]:
    moment = _parse_since(since) or _days_ago(days)
    stamp = moment.strftime("%Y/%m/%d") if moment is not None else None
    query = "in:inbox" if stamp is None else f"in:inbox after:{stamp}"
    refs: dict[str, GmailMessageRef] = {}
    page: str | None = None
    while len(refs) < limit:
        remaining = limit - len(refs)
        found = list_messages(
            spec,
            access_token,
            query,
            timeout_s=timeout_s,
            page_token=page,
            max_results=min(100, remaining),
            project_id=project_id,
            address_family=address_family,
        )
        for ref in found.messages:
            refs.setdefault(ref.id, ref)
        page = found.next_page_token
        if page is None or (
            stop is not None and getattr(stop, "is_set", lambda: False)()
        ):
            break
    return tuple(refs.values())


def _parse_since(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def get_message(
    spec: ProviderSpec,
    access_token: str,
    message_id: str,
    *,
    timeout_s: float,
    fmt: str = "raw",
    metadata_headers: tuple[str, ...] = (),
    project_id: str | None = None,
    address_family: AddressFamilyMode = "auto",
) -> GmailMessage:
    _require_api(spec)
    params: dict[str, Any] = {"format": fmt}
    if metadata_headers:
        params["metadataHeaders"] = list(metadata_headers)
    response = api._request(
        spec,
        "GET",
        f"{MESSAGES_PATH}/{message_id}",
        access_token,
        timeout_s,
        params=params,
        project_id=project_id,
        address_family=address_family,
    )
    payload = api._json(response, project_id)
    labels = payload.get("labelIds")
    label_ids = (
        tuple(item for item in labels if isinstance(item, str))
        if isinstance(labels, list)
        else ()
    )
    raw_value = payload.get("raw")
    raw = _decode(raw_value) if isinstance(raw_value, str) else None
    size = payload.get("sizeEstimate")
    internal = payload.get("internalDate")
    return GmailMessage(
        id=_text(payload.get("id")) or message_id,
        thread_id=_text(payload.get("threadId")),
        label_ids=label_ids,
        raw=raw,
        message_id_header=_header(payload) or _raw_header(raw),
        size=size if isinstance(size, int) and not isinstance(size, bool) else 0,
        internal_date_ms=(
            int(internal)
            if isinstance(internal, (str, int))
            and not isinstance(internal, bool)
            and str(internal).isdigit()
            else 0
        ),
    )


def _header(payload: dict[str, Any]) -> str | None:
    body = payload.get("payload")
    if not isinstance(body, dict):
        return None
    headers = body.get("headers")
    if not isinstance(headers, list):
        return None
    for item in headers:
        if not isinstance(item, dict):
            continue
        if str(item.get("name", "")).lower() != "message-id":
            continue
        value = _text(item.get("value"))
        if value:
            return value
    return None


def _raw_header(raw: bytes | None) -> str | None:
    if not raw:
        return None
    from email.parser import BytesHeaderParser

    parsed = BytesHeaderParser().parsebytes(raw)
    return _text(parsed.get("Message-ID"))


def _decode(value: str) -> bytes | None:
    text = value.strip().replace("-", "+").replace("_", "/")
    text += "=" * (-len(text) % 4)
    try:
        return base64.b64decode(text)
    except ValueError, TypeError:
        return None


def _records(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _days_ago(days: int) -> datetime | None:
    if days <= 0:
        return None
    return datetime.now(UTC) - timedelta(days=days)


def _require_api(spec: ProviderSpec) -> None:
    if not spec.api_configured:
        raise api.GmailApiFailure(
            "gmail_api_not_configured",
            "the provider has no gmail api base url",
        )
