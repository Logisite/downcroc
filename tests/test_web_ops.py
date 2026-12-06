from __future__ import annotations

import json
from pathlib import Path

from tests.conftest import Stack


def _log_file(stack: Stack) -> Path:
    return stack.daemon.data_home / "downcroc" / "logs" / "downcroc.jsonl"


def test_logs_query_filters_and_total(stack: Stack) -> None:
    log = _log_file(stack)
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as stream:
        stream.write(
            json.dumps(
                {
                    "ts": "2026-12-01T00:00:00Z",
                    "event": "job.sent",
                    "level": "info",
                    "account": "a",
                    "batch": "b",
                    "job": "j",
                    "token": "secret",
                }
            )
            + "\n"
        )
        stream.write(
            json.dumps(
                {
                    "ts": "2026-12-02T00:00:00Z",
                    "event": "extension.thing",
                    "level": "warning",
                    "extension": "demo",
                }
            )
            + "\n"
        )
        stream.write(
            json.dumps(
                {"ts": "2026-12-03T00:00:00Z", "event": "vault.locked", "level": "info"}
            )
            + "\n"
        )

    result = stack.api.get(
        "/api/logs?event=job.&level=info&limit=10&offset=0&order=oldest"
    )
    assert result["total"] >= 1
    assert any(item["event"] == "job.sent" for item in result["items"])
    assert all(item["level"] == "info" for item in result["items"])
    assert all("token" not in item for item in result["items"])

    ext = stack.api.get("/api/logs?extension=demo&limit=10")
    assert ext["total"] >= 1
    assert all(item["event"].startswith("extension.") for item in ext["items"])

    since = stack.api.get("/api/logs?since=2026-12-02T00:00:00Z&limit=10")
    assert all(item["ts"] >= "2026-12-02" for item in since["items"])

    limited = stack.api.get("/api/logs?limit=1&offset=0")
    assert len(limited["items"]) == 1
    assert limited["total"] >= 3


def test_template_crud_and_validate(stack: Stack) -> None:
    root = stack.daemon.config_home / "downcroc" / "templates"
    created = stack.api.post(
        "/api/templates",
        {
            "name": "welcome",
            "subject": "Hi {{name}}",
            "text": "Hello {{name}}",
            "defaults": {"name": "there"},
        },
    )
    assert created["name"] == "welcome"
    assert created["variables"] == ["name"]
    assert (root / "welcome" / "template.toml").is_file()
    assert (root / "welcome" / "body.txt").is_file()

    listed = stack.api.get("/api/templates")
    assert any(item["name"] == "welcome" for item in listed)

    updated = stack.api.raw(
        "PUT",
        "/api/templates/welcome",
        {"name": "welcome", "subject": "Hello", "text": "Body"},
    )
    assert updated[0] == 200
    assert updated[1]["subject"] == "Hello"

    valid = stack.api.post("/api/templates/welcome/validate", {})
    assert valid["ok"] is True

    invalid = stack.api.post(
        "/api/templates/welcome/validate", {"subject": "Hi {{missing}}", "text": "Body"}
    )
    assert invalid["ok"] is False
    assert invalid["missing"]

    status, _ = stack.api.raw(
        "POST", "/api/templates", {"name": "../evil", "subject": "x", "text": "y"}
    )
    assert status == 422
    status, _ = stack.api.raw(
        "PUT", "/api/templates/..%2Fevil", {"subject": "x", "text": "y"}
    )
    assert status in (405, 422)


def test_backup_list_download_and_traversal(stack_factory, tmp_path: Path) -> None:
    stack = stack_factory(accounts=["alice@local.test"])
    bundle = tmp_path / "backup.dncbak"
    created = stack.api.post("/api/backups", {"path": str(bundle)})
    assert created["files"] > 0
    assert bundle.is_file()

    listed = stack.api.get("/api/backups")
    # list only files directly under the data dir; bundle created in tmp is not listed
    assert isinstance(listed, list)

    # copy into data dir for listing/download
    data = stack.daemon.data_home / "downcroc"
    target = data / "listed.dncbak"
    target.write_bytes(bundle.read_bytes())
    listed = stack.api.get("/api/backups")
    assert any(item["name"] == "listed.dncbak" and item["size"] > 0 for item in listed)

    status, _body = stack.api.raw("GET", "/api/backups/listed.dncbak")
    assert status == 200

    # the live database is not a bundle: neither listed nor downloadable
    assert all(item["name"] != "downcroc.db" for item in listed)
    status, _ = stack.api.raw("GET", "/api/backups/downcroc.db")
    assert status in (404, 422)

    status, _ = stack.api.raw("GET", "/api/backups/../etc/passwd")
    assert status in (404, 422)
