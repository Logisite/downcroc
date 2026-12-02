from __future__ import annotations

import json
from pathlib import Path

from tests.conftest import Stack
from tests.harness.api import Api
from tests.harness.campaigns import campaign_of, input_files, submit
from tests.harness.daemon import Daemon
from tests.harness.dispatch import dispatch_config
from tests.harness.fakes import FakeMailServers
from tests.harness.seed import campaign, message, until, write_json


def codes(payload: dict) -> set[str]:
    return {blocker["code"] for blocker in payload["blockers"]}


def assert_blocked(payload: dict, action: str, code: str) -> None:
    item = payload["actions"][action]
    assert item["enabled"] is False
    assert item["code"] == code


def assert_allowed(payload: dict, action: str) -> None:
    item = payload["actions"][action]
    assert item["enabled"] is True
    assert item["reason"] is None


def test_batch_actions_follow_state_and_return_fresh_after_pause(stack: Stack) -> None:
    awaiting = submit(stack, campaign_of(2))
    assert awaiting["state"] == "awaiting_approval"
    assert_allowed(awaiting, "approve")
    assert_allowed(awaiting, "cancel")
    assert_allowed(awaiting, "test_send")
    assert_allowed(awaiting, "declare")
    assert_blocked(awaiting, "delete", "batch_state")
    assert "approval_required" in codes(awaiting)

    running = submit(
        stack,
        campaign_of(
            2, options={"approval": "auto", "not_before": "2999-01-01T00:00:00Z"}
        ),
    )
    assert running["state"] == "sending"
    assert_allowed(running, "pause")
    assert_blocked(running, "resume", "hold_active")
    assert_allowed(running, "reassign")
    assert_allowed(running, "cancel")

    paused = stack.api.post(f"/api/batches/{running['id']}/pause", {"reason": "test"})
    assert_allowed(paused["batch"], "resume")
    assert_blocked(paused["batch"], "pause", "hold_active")
    assert_blocked(paused["batch"], "reassign", "batch_state")
    assert "hold_active" in codes(paused["batch"])

    resumed = stack.api.post(f"/api/batches/{running['id']}/resume", {"reason": "test"})
    assert_allowed(resumed["batch"], "pause")
    assert_blocked(resumed["batch"], "resume", "hold_active")


def test_completed_batch_blocks_cancel_with_state_code(stack: Stack) -> None:
    batch = submit(
        stack,
        campaign_of(
            2, options={"approval": "auto", "not_before": "2999-01-01T00:00:00Z"}
        ),
    )
    cancelled = stack.api.post(f"/api/batches/{batch['id']}/cancel")
    assert cancelled["state"] == "cancelled"
    assert_blocked(cancelled, "cancel", "batch_state")
    assert_blocked(cancelled, "test_send", "batch_state")
    assert_blocked(cancelled, "declare", "batch_state")
    assert_allowed(cancelled, "delete")

    detail = stack.api.get(f"/api/batches/{batch['id']}")
    assert_blocked(detail, "cancel", "batch_state")
    assert_blocked(detail, "reassign", "batch_state")


def test_job_actions_allow_send_pause_and_retry(stack_factory) -> None:
    stack = stack_factory(config_extra=dispatch_config(max_attempts=1))
    batch = submit(
        stack,
        campaign_of(
            1, options={"approval": "auto", "not_before": "2999-01-01T00:00:00Z"}
        ),
    )
    job = batch["recipients"][0]
    fetched = stack.api.get(f"/api/jobs/{job['id']}")
    assert_allowed(fetched, "send")
    assert_allowed(fetched, "pause")
    assert_blocked(fetched, "resume", "hold_active")
    assert_allowed(fetched, "cancel")
    assert_blocked(fetched, "delete", "batch_state")
    assert_blocked(fetched, "retry", "batch_state")

    paused = stack.api.post(f"/api/jobs/{job['id']}/pause", {"reason": "test"})
    assert_allowed(paused, "resume")
    assert_blocked(paused, "pause", "hold_active")
    assert_blocked(paused, "send", "hold_active")
    assert_blocked(paused, "cancel", "batch_state")

    stack.api.post(f"/api/jobs/{job['id']}/resume", {"reason": "test"})
    failed_document = campaign(
        [message("permanent@example.com", key="fail", subject="Fail", text="Fail")],
        options={"approval": "auto"},
    )
    failed_batch = submit(stack, failed_document, "failed.json")
    until(
        lambda: (
            stack.api.get(f"/api/jobs/{failed_batch['recipients'][0]['id']}")["state"]
            == "failed"
        )
    )
    failed = stack.api.get(f"/api/jobs/{failed_batch['recipients'][0]['id']}")
    assert_allowed(failed, "retry")
    assert_allowed(failed, "delete")
    assert_blocked(failed, "send", "batch_state")

    retried = stack.api.post(f"/api/failed/{failed['id']}/retry")
    assert retried["state"] == "queued"
    assert_blocked(retried, "retry", "batch_state")


def test_vault_lock_blocks_send_and_reports_unlock_action(stack: Stack) -> None:
    batch = submit(
        stack,
        campaign_of(
            1, options={"approval": "auto", "not_before": "2999-01-01T00:00:00Z"}
        ),
    )
    locked = stack.api.post("/api/vault/lock")
    assert_allowed(locked, "unlock")
    assert_blocked(locked, "lock", "vault_state")
    assert_blocked(locked, "init", "vault_state")
    assert "vault_locked" in codes(locked)

    job = stack.api.get(f"/api/jobs/{batch['recipients'][0]['id']}")
    assert_blocked(job, "send", "vault_locked")
    assert_blocked(job, "retry", "vault_locked")
    assert "vault_locked" in codes(job)

    detail = stack.api.get(f"/api/batches/{batch['id']}")
    assert_blocked(detail, "test_send", "vault_locked")
    assert "vault_locked" in codes(detail)

    unlocked = stack.api.post("/api/vault/unlock", {"password": "test-password"})
    assert_allowed(unlocked, "lock")
    assert_blocked(unlocked, "unlock", "vault_state")


def test_vault_init_is_allowed_before_the_vault_exists(tmp_path: Path) -> None:
    fakes = FakeMailServers().start()
    daemon = Daemon(tmp_path / "fresh")
    try:
        daemon.start(fakes)
        api = Api(daemon.base_url, daemon.state_home / "downcroc" / "daemon.token")
        vault = api.get("/api/vault")
        assert_allowed(vault, "init")
        assert_blocked(vault, "unlock", "vault_state")
        assert_blocked(vault, "lock", "vault_state")
    finally:
        daemon.stop()
        fakes.stop()


def test_service_and_config_actions_follow_runtime_state(stack: Stack) -> None:
    running = stack.api.get("/api/status")
    assert_allowed(running, "pause")
    assert_blocked(running, "resume", "hold_active")
    assert_allowed(running, "stop")

    stack.api.post("/api/service/pause", {"reason": "test"})
    paused = stack.api.get("/api/status")
    assert_allowed(paused, "resume")
    assert_blocked(paused, "pause", "hold_active")
    assert "hold_active" in codes(paused)

    config = stack.api.get("/api/config")
    assert_allowed(config, "patch")
    assert "restart_required" in codes(config)

    patched = stack.api.patch("/api/config", {"logging": {"level": "debug"}})
    assert patched["changed"] == ["logging.level"]
    assert_allowed(patched, "patch")
    assert "restart_required" in codes(patched)


def test_account_actions_cover_connect_pause_and_archive(stack_factory) -> None:
    stack = stack_factory()
    pending = stack.api.create_account("pending@local.test")
    assert_allowed(pending, "connect")
    assert_blocked(pending, "verify", "account_state")
    assert_blocked(pending, "sync", "account_state")
    assert "account_state" in codes(pending)

    account = stack.api.get(f"/api/accounts/{stack.accounts[0]}")
    for action in ("verify", "sync", "watcher", "inbound", "pause", "archive"):
        assert_allowed(account, action)
    assert_blocked(account, "connect", "account_state")
    assert_blocked(account, "unarchive", "account_state")
    assert_allowed(account, "delete")

    paused = stack.api.post(f"/api/accounts/{account['id']}/pause", {"reason": "test"})
    assert_allowed(paused["account"], "resume")
    assert_blocked(paused["account"], "pause", "hold_active")
    assert "hold_active" in codes(paused["account"])

    resumed = stack.api.post(
        f"/api/accounts/{account['id']}/resume", {"reason": "test"}
    )
    assert_allowed(resumed["account"], "pause")

    status, archived = stack.api.raw(
        "POST", f"/api/accounts/{account['id']}/archive?confirm=true"
    )
    assert status == 200
    assert_allowed(archived, "unarchive")
    assert_blocked(archived, "archive", "account_state")
    assert_blocked(archived, "sync", "account_state")


def test_attempt_actions_switch_after_cancel(stack_factory) -> None:
    stack = stack_factory(accounts=[])
    account = stack.api.create_account("oauth@local.test", provider="gmail")
    client = stack.api.post(
        "/api/oauth-clients",
        {
            "provider_id": "gmail",
            "payload": json.dumps(
                {
                    "installed": {
                        "client_id": "test-client",
                        "client_secret": "test-secret",
                        "redirect_uris": ["http://127.0.0.1"],
                    }
                }
            ),
        },
    )
    attempt = stack.api.post(
        f"/api/oauth-clients/{client['id']}/authorize",
        {"account_id": account["id"]},
    )
    assert_allowed(attempt, "cancel")
    assert_blocked(attempt, "retry", "account_state")

    cancelled = stack.api.post(f"/api/attempts/{attempt['id']}/cancel")
    assert_blocked(cancelled, "cancel", "account_state")
    assert_allowed(cancelled, "retry")


def test_followup_actions_allow_declare_remove_and_retire(stack: Stack) -> None:
    batch = submit(
        stack,
        campaign_of(
            2,
            followups=[
                {
                    "key": "bump-1",
                    "after_days": 1,
                    "subject": "Bump",
                    "text": "Bump body",
                }
            ],
        ),
    )
    status = stack.api.get(f"/api/batches/{batch['id']}/followups")
    assert_allowed(status, "declare")
    assert_blocked(status, "remove", "batch_state")
    assert_blocked(status, "retire", "batch_state")

    retro = submit(stack, campaign_of(1, options={"approval": "auto"}))
    until(
        lambda: (
            stack.api.get(f"/api/jobs/{retro['recipients'][0]['id']}")["state"]
            == "sent"
        )
    )
    paths = {}
    for key in ("retro-remove", "retro-retire"):
        paths[key] = write_json(
            input_files(stack),
            f"{key}.json",
            {
                "followup": {
                    "after_days": 2,
                    "when": "no_reply",
                    "require_approval": False,
                },
                "messages": [
                    {
                        "key": "m1",
                        "to": {"email": "person1@example.com"},
                        "text": "Following up.\n",
                    }
                ],
            },
        )

    remove_status, declared = stack.api.raw(
        "PUT",
        f"/api/batches/{retro['id']}/followups/retro-remove",
        {"path": str(paths["retro-remove"]), "kind": "payload"},
    )
    assert remove_status == 200
    assert_allowed(declared, "remove")

    removed_status, removed = stack.api.raw(
        "DELETE", f"/api/batches/{retro['id']}/followups/retro-remove?confirm=true"
    )
    assert removed_status == 200
    assert_blocked(removed, "remove", "batch_state")

    retire_status, declared = stack.api.raw(
        "PUT",
        f"/api/batches/{retro['id']}/followups/retro-retire",
        {"path": str(paths["retro-retire"]), "kind": "payload"},
    )
    assert retire_status == 200
    assert_allowed(declared, "retire")

    retired_status, retired = stack.api.raw(
        "POST",
        f"/api/batches/{retro['id']}/followups/retro-retire/retire?confirm=true",
    )
    assert retired_status == 200
    assert_blocked(retired, "retire", "batch_state")


def test_followup_outlook_without_items_blocks_remove(stack_factory) -> None:
    stack = stack_factory(accounts=[])
    outlook = stack.api.get("/api/followups/outlook?due=all")
    assert outlook["items"] == []
    assert_allowed(outlook, "declare")
    assert_blocked(outlook, "remove", "batch_state")
    assert_blocked(outlook, "retire", "batch_state")
