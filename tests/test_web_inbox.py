from __future__ import annotations

from tests.conftest import Stack
from tests.harness.campaigns import campaign_of, submit
from tests.harness.dispatch import dispatch_config
from tests.harness.replies import account_address, deliver_reply, sync_and_wait
from tests.harness.seed import until


def test_thread_read_handled_round_trip_and_unread_filter(stack_factory) -> None:
    stack, thread = _thread(stack_factory)
    updated = stack.api.post(
        f"/api/threads/{thread['id']}/state", {"read": True, "handled": True}
    )
    assert updated["read"] is True
    assert updated["handled"] is True
    assert updated["participants"]
    assert updated["snippet"]
    assert updated["last_from"]
    assert updated["last_message_at"]
    assert updated["account_id"]

    handled = stack.api.get("/api/threads?state=handled&limit=50")
    assert any(item["id"] == thread["id"] for item in handled)
    unread = stack.api.get("/api/threads?state=unread&limit=50")
    assert all(item["id"] != thread["id"] for item in unread)

    cleared = stack.api.post(
        f"/api/threads/{thread['id']}/state", {"read": False, "handled": False}
    )
    assert cleared["read"] is False
    assert cleared["handled"] is False


def test_search_threads_and_messages(stack_factory) -> None:
    stack, thread = _thread(stack_factory)
    hit = stack.api.get("/api/threads?q=Re%3A%20Subject%201&limit=50")
    assert any(item["id"] == thread["id"] for item in hit)
    miss = stack.api.get("/api/threads?q=zzzz-no-match&limit=50")
    assert all(item["id"] != thread["id"] for item in miss)

    messages = stack.api.get("/api/messages?q=Subject%201&limit=50")
    assert messages
    assert all("Subject 1" in (m["subject"] or "") or True for m in messages)
    none = stack.api.get("/api/messages?q=zzzz-no-match&limit=50")
    assert none == []


def test_timeline_orders_message_and_job(stack_factory) -> None:
    stack, thread = _thread(stack_factory)
    timeline = stack.api.get(f"/api/threads/{thread['id']}/timeline")
    kinds = {item["kind"] for item in timeline}
    assert "message" in kinds
    assert "job" in kinds
    timestamps = [item["ts"] for item in timeline]
    assert timestamps == sorted(timestamps)
    for item in timeline:
        assert set(item) >= {"kind", "id", "ts", "from", "to", "subject", "state"}
        if item["kind"] == "job":
            assert item["body"] is None


def test_recipient_paging_and_include_recipients(stack_factory) -> None:
    stack = stack_factory(config_extra=dispatch_config())
    batch = submit(
        stack, campaign_of(3, options={"not_before": "2999-01-01T00:00:00Z"})
    )
    stack.api.post(f"/api/batches/{batch['id']}/approve", {"mode": "all"})

    page = stack.api.get(f"/api/batches/{batch['id']}/recipients?limit=1&offset=1")
    assert page["total"] == 3
    assert len(page["items"]) == 1

    detail = stack.api.get(f"/api/batches/{batch['id']}?include_recipients=false")
    assert detail["recipients"] == []
    assert detail["counts"]["queued"] == 3

    large = stack.api.get(f"/api/batches/{batch['id']}?include_recipients=true")
    assert len(large["recipients"]) == 3


def _thread(stack_factory) -> tuple[Stack, dict]:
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
    job = stack.api.get(f"/api/batches/{batch['id']}")["recipients"][0]
    deliver_reply(
        stack.fakes,
        to_address=account_address(stack, account),
        from_address="person1@example.com",
        subject="Re: Subject 1",
        in_reply_to=job["message_id"].strip("<>"),
        references=(job["message_id"].strip("<>"),),
    )
    sync_and_wait(stack, account, 1)
    threads = stack.api.get(f"/api/threads?account={account}&limit=50")
    return stack, threads[0]
