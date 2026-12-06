from __future__ import annotations

from tests.conftest import Stack
from tests.harness.dispatch import dispatch_config


def test_draft_crud_and_send_removes_draft(stack_factory) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    account = stack.accounts[0]
    created = stack.api.post(
        "/api/drafts",
        {
            "account_id": account,
            "recipient": "person@example.com",
            "subject": "Hello",
            "text": "Body",
        },
    )
    assert created["id"].startswith("dft_")

    listed = stack.api.get("/api/drafts")
    assert listed[0]["id"] == created["id"]

    updated = stack.api.patch(
        f"/api/drafts/{created['id']}",
        {"subject": "Updated", "text": "New body", "cc": ["cc@example.com"]},
    )
    assert updated["subject"] == "Updated"
    assert updated["text"] == "New body"
    assert updated["cc"] == ["cc@example.com"]

    sent = stack.api.post(f"/api/drafts/{created['id']}/send")
    assert sent["subject"] == "Updated"
    assert sent["client_request_id"] == f"draft-{created['id']}"
    assert stack.api.get("/api/drafts") == []

    # double send from draft is idempotent and cannot double send
    again = stack.api.post(f"/api/drafts/{created['id']}/send")
    assert again["id"] == sent["id"]
    assert again["idempotent"] is True

    jobs = stack.api.get("/api/jobs?batch=manual&limit=500")
    assert (
        len([j for j in jobs if j["client_request_id"] == f"draft-{created['id']}"])
        == 1
    )


def test_draft_discard(stack: Stack) -> None:
    created = stack.api.post(
        "/api/drafts", {"text": "Body", "recipient": "a@example.com"}
    )
    discarded = stack.api.raw("DELETE", f"/api/drafts/{created['id']}")
    assert discarded[0] == 200
    status, _ = stack.api.raw("GET", f"/api/drafts/{created['id']}")
    assert status == 404


def test_mail_preview_blockers_vault_and_hold(stack_factory) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    body = {
        "account_id": stack.accounts[0],
        "recipient": "person@example.com",
        "subject": "Hello",
        "text": "Body",
    }

    stack.api.post("/api/vault/lock")
    preview = stack.api.post("/api/mail/preview", body)
    assert preview["subject"] == "Hello"
    assert preview["text"] == "Body"
    assert any(b["code"] == "vault_locked" for b in preview["blockers"])
    stack.api.unlock("test-password")

    stack.api.post("/api/service/pause", {"reason": "test"})
    preview = stack.api.post("/api/mail/preview", body)
    assert any(b["code"] == "hold_active" for b in preview["blockers"])
    assert preview["eta"] is not None
    assert "warnings" in preview
    assert preview["attachments"] == []


def test_mail_preview_missing_fields_are_blockers(stack: Stack) -> None:
    preview = stack.api.post("/api/mail/preview", {"text": "Body"})
    assert preview["recipient"] == ""
    assert preview["subject"] == ""
    codes = {item["code"] for item in preview["blockers"]}
    assert {"recipient_required", "subject_required"} <= codes
