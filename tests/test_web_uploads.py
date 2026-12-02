from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from tests.conftest import Stack
from tests.harness.seed import until

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000d4944415478da63fcffff3f0300080602fd2c4a320000000049454e44ae426082"
)

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _post_raw(
    stack: Stack, body: bytes, content_type: str, path: str = "/api/uploads"
) -> tuple[int, object]:
    request = urllib.request.Request(
        stack.api.base_url + path,
        data=body,
        method="POST",
        headers={
            "Content-Type": content_type,
            "Authorization": f"Bearer {stack.api.token()}",
        },
    )
    try:
        with OPENER.open(request, timeout=180) as response:
            return response.status, json.loads(response.read().decode() or "null")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode() or "null")


def upload(
    stack: Stack,
    purpose: str,
    root: str,
    files: list[tuple[str, bytes]],
) -> dict:
    boundary = "downcroc-test-boundary"
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\n'
        f"{purpose}\r\n".encode(),
        f'--{boundary}\r\nContent-Disposition: form-data; name="root"\r\n\r\n'
        f"{root}\r\n".encode(),
    ]
    for name, data in files:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="files[]"; '
            f'filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
            + data
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    status, payload = _post_raw(
        stack, b"".join(parts), f"multipart/form-data; boundary={boundary}"
    )
    assert status in (200, 201), payload
    return payload  # type: ignore[return-value]


def staged_dir(stack: Stack, upload_id: str) -> Path:
    return stack.daemon.state_home / "downcroc" / "uploads" / upload_id


def test_stage_preview_submit_campaign_with_attachment(stack: Stack) -> None:
    document = {
        "schema": "downcroc.campaign/v1",
        "campaign": {"key": "up", "name": "Up"},
        "messages": [
            {
                "to": {"email": "a@example.com"},
                "subject": "Hi",
                "text": "Body",
                "attachments": ["images/header.png"],
            }
        ],
    }
    campaign = json.dumps(document).encode()
    files = [("campaign.json", campaign), ("images/header.png", PNG)]

    staged = upload(stack, "batch_input", "campaign", files)
    assert staged["purpose"] == "batch_input"
    assert staged["root"] == "campaign"
    assert {f["name"] for f in staged["files"]} == {
        "campaign.json",
        "images/header.png",
    }
    assert staged["expires_at"]
    upload_dir = staged_dir(stack, staged["upload_id"])
    assert upload_dir.is_dir()
    assert (upload_dir / "images" / "header.png").read_bytes() == PNG

    preview_staged = upload(stack, "batch_input", "campaign", files)
    preview = stack.api.post(
        "/api/batches/preview", {"upload_id": preview_staged["upload_id"]}
    )
    assert preview["total"] == 1
    assert preview["messages"][0]["attachments"] == ["images/header.png"]
    assert not staged_dir(stack, preview_staged["upload_id"]).exists()

    submitted = stack.api.post("/api/batches", {"upload_id": staged["upload_id"]})
    assert submitted["state"] == "awaiting_approval"
    assert not upload_dir.exists()
    snapshot = stack.daemon.data_home / "downcroc" / "content" / submitted["source_ref"]
    assert json.loads(snapshot.read_text())["messages"][0]["attachments"] == [
        "images/header.png"
    ]
    body_ref = submitted["recipients"][0]["body_ref"]
    message = stack.daemon.data_home / "downcroc" / "content" / body_ref
    assert message.name == "message.eml"
    assert message.is_file()
    assert b"iVBOR" in message.read_bytes()  # base64-encoded PNG attachment bytes


def test_rejects_traversal(stack: Stack) -> None:
    boundary = "x"
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\n'
        "batch_input\r\n"
        f'--{boundary}\r\nContent-Disposition: form-data; name="files[]"; '
        'filename="../evil"\r\n\r\nbad\r\n'
        f"--{boundary}--\r\n"
    ).encode()
    status, payload = _post_raw(
        stack, body, f"multipart/form-data; boundary={boundary}"
    )
    assert status == 422
    assert payload["error"] == "upload_rejected"  # type: ignore[index]


def test_oversized_upload_rejected(stack_factory) -> None:
    stack = stack_factory(config_extra="\nmax_file_bytes = 1024")
    big = b"x" * 2048
    boundary = "x"
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\n'
            "batch_input\r\n"
            f'--{boundary}\r\nContent-Disposition: form-data; name="files[]"; '
            'filename="campaign.json"\r\n\r\n'
        ).encode()
        + big
        + f"\r\n--{boundary}--\r\n".encode()
    )
    status, payload = _post_raw(
        stack, body, f"multipart/form-data; boundary={boundary}"
    )
    assert status == 422
    assert payload["error"] == "upload_rejected"  # type: ignore[index]


def test_zip_slip_rejected(stack: Stack, tmp_path: Path) -> None:
    zip_path = tmp_path / "bad.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("../evil.txt", "x")
    data = zip_path.read_bytes()
    boundary = "x"
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\n'
            "batch_input\r\n"
            f'--{boundary}\r\nContent-Disposition: form-data; name="files[]"; '
            'filename="bad.zip"\r\n\r\n'
        ).encode()
        + data
        + f"\r\n--{boundary}--\r\n".encode()
    )
    status, payload = _post_raw(
        stack, body, f"multipart/form-data; boundary={boundary}"
    )
    assert status == 422
    assert payload["error"] == "upload_rejected"  # type: ignore[index]


def test_expired_upload_rejected(stack: Stack) -> None:
    document = json.dumps(
        {
            "schema": "downcroc.campaign/v1",
            "campaign": {"key": "x", "name": "x"},
            "messages": [
                {"to": {"email": "a@example.com"}, "subject": "s", "text": "t"}
            ],
        }
    ).encode()
    staged = upload(stack, "batch_input", "campaign", [("campaign.json", document)])
    meta = staged_dir(stack, staged["upload_id"]) / "upload.json"
    data = json.loads(meta.read_text())
    data["expires_at_epoch"] = time.time() - 10
    meta.write_text(json.dumps(data))
    status, payload = stack.api.raw(
        "POST", "/api/batches", {"upload_id": staged["upload_id"]}
    )
    assert status == 422
    assert payload["error"] == "upload_rejected"


def test_two_uploads_do_not_collide(stack: Stack) -> None:
    a = upload(stack, "batch_input", "a", [("a.json", b"{}")])
    b = upload(stack, "batch_input", "a", [("a.json", b"{}")])
    assert a["upload_id"] != b["upload_id"]
    assert staged_dir(stack, a["upload_id"]).is_dir()
    assert staged_dir(stack, b["upload_id"]).is_dir()


def test_exactly_one_of_path_or_upload_id(stack: Stack, tmp_path: Path) -> None:
    document = json.dumps(
        {
            "schema": "downcroc.campaign/v1",
            "campaign": {"key": "x", "name": "x"},
            "messages": [
                {"to": {"email": "a@example.com"}, "subject": "s", "text": "t"}
            ],
        }
    ).encode()
    path = tmp_path / "campaign.json"
    path.write_bytes(document)

    created = stack.api.post("/api/batches", {"path": str(path)})
    assert created["state"] == "awaiting_approval"

    status, payload = stack.api.raw(
        "POST", "/api/batches", {"path": str(path), "upload_id": "x"}
    )
    assert status == 422
    assert payload["error"] == "upload_rejected"

    status, payload = stack.api.raw("POST", "/api/batches", {})
    assert status == 422
    assert payload["error"] == "upload_rejected"


def test_restore_from_staged_bundle(stack_factory) -> None:
    stack = stack_factory(accounts=["alice@local.test"])
    bundle = stack.root / "backup.dncbak"
    created = stack.api.post("/api/backups", {"path": str(bundle)})
    assert created["files"] > 0

    staged = upload(
        stack, "restore", "backup", [("backup.dncbak", bundle.read_bytes())]
    )
    pending = stack.api.post("/api/restore", {"upload_id": staged["upload_id"]})
    assert pending["status"] == "pending"
    # keeps the bundle until the pending restore consumes it
    assert staged_dir(stack, staged["upload_id"]).is_dir()

    process = stack.daemon.process
    assert process is not None
    until(lambda: process.poll() is not None, timeout=10)
    stack.daemon.stop()
    stack.daemon.start(stack.fakes, preserve_config=True)

    # startup cleanup removes the staged restore after it was consumed
    assert not staged_dir(stack, staged["upload_id"]).exists()
    stack.api.unlock("test-password")
    assert stack.api.get("/api/status")["state"] == "running"


def test_duplicate_names_rejected(stack: Stack) -> None:
    boundary = "x"
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\n'
        "batch_input\r\n"
        f'--{boundary}\r\nContent-Disposition: form-data; name="files[]"; '
        'filename="campaign.json"\r\n\r\n{}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="files[]"; '
        'filename="campaign.json"\r\n\r\n{}\r\n'
        f"--{boundary}--\r\n"
    ).encode()
    status, payload = _post_raw(
        stack, body, f"multipart/form-data; boundary={boundary}"
    )
    assert status == 422
    assert payload["error"] == "upload_rejected"  # type: ignore[index]
