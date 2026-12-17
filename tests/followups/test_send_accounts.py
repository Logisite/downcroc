from __future__ import annotations

from tests.followups.support import declare_ok, parent, patch
from tests.harness.campaigns import input_files
from tests.harness.dispatch import dispatch_config
from tests.harness.followups import age_jobs, done, job, recipient_job, step
from tests.harness.seed import until, write_json


def _by_account(jobs: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for item in jobs:
        grouped.setdefault(item["account_id"], []).append(item)
    return grouped


def test_scheduled_followup_sends_partly_and_releases_later(
    stack_factory,
) -> None:
    stack = stack_factory(
        accounts=["alice@local.test", "bob@local.test"],
        config_extra=dispatch_config(daily_allowance=20),
    )
    alice, bob = stack.accounts
    batch = parent(stack, 8, "gated.json")
    initials = [
        recipient_job(batch, f"person{index}@example.com") for index in range(1, 9)
    ]
    grouped = _by_account(initials)
    assert set(grouped) == {alice, bob}, grouped

    # Bob goes away after the parent went out. The declared step may send
    # from either account, so Alice's follow-ups go now and Bob's wait.
    stack.api.post(f"/api/accounts/{bob}/pause", {"reason": "provider down"})
    declare_ok(
        stack,
        batch["id"],
        "fu1",
        patch(1, send_accounts=["alice@local.test", "bob@local.test"]),
        "fu1.json",
    )
    age_jobs(stack, [item["id"] for item in initials], 2)
    child = step(stack, batch["id"], "fu1")

    def child_jobs() -> list[dict]:
        return stack.api.get(f"/api/batches/{child['id']}")["recipients"]

    until(
        lambda: all(
            item["state"] == "sent"
            for item in child_jobs()
            if item["account_id"] == alice
        )
    )
    held = [item for item in child_jobs() if item["account_id"] == bob]
    assert held and all(item["state"] == "awaiting_approval" for item in held)
    assert stack.api.get(f"/api/batches/{child['id']}")["state"] == "sending"

    status = stack.api.get(f"/api/batches/{batch['id']}/followups")
    row = next(item for item in status["steps"] if item["step"] == "fu1")
    assert set(row["send_accounts"]) == {"alice@local.test", "bob@local.test"}
    assert row["held"] == len(held)

    # Releasing Bob while he is still paused is refused, not queued silently.
    refused, _body = stack.api.raw(
        "POST",
        f"/api/batches/{child['id']}/approve",
        {"mode": "accounts", "account_ids": ["bob@local.test"]},
    )
    assert refused != 200
    assert all(
        item["state"] == "awaiting_approval"
        for item in child_jobs()
        if item["account_id"] == bob
    )

    stack.api.post(f"/api/accounts/{bob}/resume", {})
    stack.api.post(
        f"/api/batches/{child['id']}/approve",
        {"mode": "accounts", "account_ids": ["bob@local.test"]},
    )
    done(stack, child["id"])
    released = [item for item in child_jobs() if item["account_id"] == bob]
    assert all(item["state"] == "sent" for item in released)


def test_immediate_followup_holds_paused_account_until_released(
    stack_factory,
) -> None:
    stack = stack_factory(
        accounts=["alice@local.test"],
        config_extra=dispatch_config(daily_allowance=20),
    )
    alice = stack.accounts[0]
    batch = parent(stack, 1, "gated-now.json")
    initial = recipient_job(batch, "person1@example.com")

    payload = write_json(
        input_files(stack),
        "now.json",
        [{"to": {"email": "person1@example.com"}, "subject": "", "text": "Again"}],
    )
    stack.api.post(f"/api/accounts/{alice}/pause", {"reason": "provider down"})
    child = stack.api.post(
        f"/api/batches/{batch['id']}/followups",
        {
            "path": str(payload),
            "step": "now1",
            "require_approval": False,
            "send_accounts": ["alice@local.test"],
        },
    )
    assert child["state"] == "awaiting_approval"
    followup = job(child, "person1@example.com")
    assert followup["state"] == "awaiting_approval"
    assert followup["account_id"] == alice

    refused, _body = stack.api.raw(
        "POST",
        f"/api/batches/{child['id']}/approve",
        {"mode": "all"},
    )
    assert refused != 200

    stack.api.post(f"/api/accounts/{alice}/resume", {})
    stack.api.post(
        f"/api/batches/{child['id']}/approve",
        {"mode": "accounts", "account_ids": [alice]},
    )
    done(stack, child["id"])
    sent_job = job(stack.api.get(f"/api/batches/{child['id']}"), "person1@example.com")
    assert sent_job["state"] == "sent"
    assert initial["message_id"] != sent_job["message_id"]
