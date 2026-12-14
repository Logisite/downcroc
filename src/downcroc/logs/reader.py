from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_since(text: str) -> datetime | None:
    if not text:
        return None
    if len(text) > 1 and text[-1] in UNITS and text[:-1].isdigit():
        return datetime.now(tz=UTC) - timedelta(
            seconds=int(text[:-1]) * UNITS[text[-1]]
        )
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment.astimezone(UTC)


def oldest_first(path: Path) -> list[Path]:
    rotated = [p for p in path.parent.glob(f"{path.name}.*") if p.suffix[1:].isdigit()]
    rotated.sort(key=lambda p: int(p.suffix[1:]), reverse=True)
    if path.exists():
        rotated.append(path)
    return rotated


def entries(path: Path) -> list[dict]:
    found: list[dict] = []
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    found.append(item)
    except OSError:
        return []
    return found


def read_logs(
    path: Path,
    *,
    event: str | None = None,
    level: str | None = None,
    account: str | None = None,
    batch: str | None = None,
    job: str | None = None,
    since: datetime | None = None,
    extension: str | None = None,
) -> list[dict]:
    found: list[dict] = []
    for source in oldest_first(path):
        found.extend(entries(source))
    out = [
        safe(entry)
        for entry in found
        if matches(
            entry,
            event=event,
            level=level,
            account=account,
            batch=batch,
            job=job,
            since=since,
            extension=extension,
        )
    ]
    return out


def matches(
    entry: dict,
    *,
    event: str | None = None,
    level: str | None = None,
    account: str | None = None,
    batch: str | None = None,
    job: str | None = None,
    since: datetime | None = None,
    extension: str | None = None,
) -> bool:
    name = str(entry.get("event", ""))
    if event and not name.startswith(event):
        return False
    if level and entry.get("level") != level:
        return False
    for key, wanted in (("account", account), ("batch", batch), ("job", job)):
        if wanted and str(entry.get(key, "")) != wanted:
            return False
    if extension is not None:
        if not name.startswith("extension."):
            return False
        if str(entry.get("extension", "")) != extension:
            return False
    if since is not None:
        try:
            moment = datetime.fromisoformat(str(entry.get("ts", "")))
        except ValueError:
            return False
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        if moment.astimezone(UTC) < since:
            return False
    return True


def safe(entry: dict) -> dict:
    return {key: _redact(value) for key, value in entry.items() if not _secret_key(key)}


def _secret_key(key: str) -> bool:
    folded = key.casefold()
    return any(
        word in folded
        for word in (
            "password",
            "token",
            "secret",
            "authorization",
            "credential",
            "api_key",
            "cookie",
            "csrf",
            "nonce",
        )
    )


def _redact(value):
    if isinstance(value, dict):
        return safe(value)
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str) and (
        value.lower().startswith("bearer ") or len(value) > 200 and " " not in value
    ):
        return "[redacted]"
    return value
