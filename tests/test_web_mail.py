from __future__ import annotations

import json
import urllib.error
import urllib.request

from tests.conftest import Stack
from tests.harness.campaigns import campaign_of, submit
from tests.harness.dispatch import dispatch_config
from tests.harness.replies import (
    account_address,
    deliver_reply,
    recipient_job,
    sync_and_wait,
)
from tests.harness.seed import until

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _send(stack: Stack, body: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        stack.api.base_url + "/api/mail/send",
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {stack.api.token()}",
        },
    )
    try:
        with OPENER.open(request, timeout=180) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode())


def _new_mail(stack: Stack, **overrides: object) -> dict:
    account = stack.accounts[0]
    body = {
        "client_request_id": "req-1",
        "account_id": account,
        "recipient": "person@example.com",
        "subject": "Hello",
        "text": "Body",
        "send_now": True,
    }
    body.update(overrides)
    return body


def test_new_mail_creates_one_job_and_preview(stack_factory) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    status, job = _send(stack, _new_mail(stack))
    assert status in (200, 201), job
    assert job["batch_id"] == "manual"
    assert job["client_request_id"] == "req-1"
    assert job["recipient"] == "person@example.com"
    until(lambda: stack.fakes.sent() != [])
    sent = stack.fakes.sent()[0]
    assert sent["Subject"] == "Hello"

    preview = stack.api.get(f"/api/jobs/{job['id']}/preview")
    assert preview["recipient"] == "person@example.com"
    assert preview["subject"] == "Hello"
    assert preview["text"].strip() == "Body"
    assert preview["attachments"] == []


def test_double_submit_is_idempotent_and_conflict_detected(stack_factory) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    body = _new_mail(stack, send_now=False)
    status1, job1 = _send(stack, body)
    status2, job2 = _send(stack, body)
    assert status1 in (200, 201)
    assert status2 in (200, 201)
    assert job1["id"] == job2["id"]
    assert job2["idempotent"] is True
    jobs = stack.api.get("/api/jobs?batch=manual&limit=500")
    assert len([j for j in jobs if j["client_request_id"] == "req-1"]) == 1

    status, payload = _send(stack, {**body, "text": "different"})
    assert status == 409
    assert payload["error"] == "idempotency_conflict"


def test_low_level_job_flow_unchanged(stack_factory) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    job = stack.api.post(
        "/api/jobs",
        {
            "account_id": stack.accounts[0],
            "recipient": "person@example.com",
            "subject": "CLI",
            "text": "Body",
            "client_request_id": "cli-req",
        },
    )
    assert job["batch_id"] == "manual"
    assert job["client_request_id"] == "cli-req"
    assert stack.api.get(f"/api/jobs/{job['id']}/preview")["subject"] == "CLI"


def test_vault_locked_hold_active_and_account_rejected(stack_factory) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    body = _new_mail(stack, client_request_id="req-2")

    stack.api.post("/api/vault/lock")
    status, payload = _send(stack, body)
    assert status in (409, 423, 422), payload
    assert payload["error"] == "vault_locked"
    stack.api.unlock("test-password")

    stack.api.post("/api/service/pause", {"reason": "test"})
    status, payload = _send(stack, {**body, "client_request_id": "req-3"})
    assert status == 409
    assert payload["error"] == "hold_active"
    stack.api.post("/api/service/resume", {"reason": "test"})

    status, payload = stack.api.raw(
        "POST", f"/api/accounts/{stack.accounts[0]}/pause", {"reason": "test"}
    )
    assert status == 200
    status, payload = _send(stack, {**body, "client_request_id": "req-4"})
    assert status == 409
    assert payload["error"] == "hold_active"


def test_attachment_arrives_as_mime_part(stack_factory) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    boundary = "x"
    data = b"hello attachment"
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="files[]"; '
            'filename="note.txt"\r\nContent-Type: text/plain\r\n\r\n'
        ).encode()
        + data
        + f"\r\n--{boundary}--\r\n".encode()
    )
    request = urllib.request.Request(
        stack.api.base_url + "/api/mail/attachments",
        data=body,
        method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Authorization": f"Bearer {stack.api.token()}",
        },
    )
    with OPENER.open(request, timeout=180) as response:
        attachments = json.loads(response.read().decode())
    assert attachments[0]["filename"] == "note.txt"
    assert attachments[0]["size"] == len(data)

    status, job = _send(
        stack,
        _new_mail(
            stack, client_request_id="req-att", attachment_ids=[attachments[0]["id"]]
        ),
    )
    assert status in (200, 201), job
    until(lambda: stack.fakes.sent() != [])
    sent = stack.fakes.sent()[0]
    parts = [part for part in sent.walk() if part.get_filename()]
    assert len(parts) == 1
    assert parts[0].get_filename() == "note.txt"
    assert parts[0].get_payload(decode=True) == data

    preview = stack.api.get(f"/api/jobs/{job['id']}/preview")
    assert preview["attachments"][0]["filename"] == "note.txt"
    assert preview["attachments"][0]["size"] == len(data)


def test_threaded_reply_resolves_thread(stack_factory) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    account = stack.accounts[0]
    batch = submit(
        stack,
        campaign_of(
            1,
            options={"approval": "auto"},
            routing={"mode": "fixed", "account": account},
        ),
    )
    until(lambda: stack.api.get(f"/api/batches/{batch['id']}")["state"] == "done")
    job = recipient_job(
        stack.api.get(f"/api/batches/{batch['id']}"), "person1@example.com"
    )
    to_address = account_address(stack, account)
    deliver_reply(
        stack.fakes,
        to_address=to_address,
        from_address="person1@example.com",
        subject="Re: Subject 1",
        in_reply_to=job["message_id"].strip("<>"),
        references=(job["message_id"].strip("<>"),),
    )
    sync_and_wait(stack, account, 1)
    threads = stack.api.get(f"/api/threads?account={account}&limit=10")
    thread = threads[0]

    status, reply = _send(
        stack,
        {
            "client_request_id": "reply-1",
            "thread_id": thread["id"],
            "text": "Thanks",
            "send_now": True,
        },
    )
    assert status in (200, 201), reply
    assert reply["recipient"] == "person1@example.com"
    assert reply["thread_root_job_id"] == job["id"]
    assert reply["thread_id"] == job["id"]
    until(lambda: len(stack.fakes.sent()) >= 2)
    sent = stack.fakes.sent()[-1]
    assert sent["Subject"].startswith("Re:")
    in_reply_to = (sent.get("In-Reply-To") or "").strip("<>")
    assert in_reply_to
    assert job["message_id"].strip("<>") in (sent.get("References") or "").strip("<>")
