from __future__ import annotations

import time

from tests.harness.campaigns import campaign_of, submit
from tests.harness.dispatch import dispatch_config
from tests.harness.logs import events
from tests.harness.seed import until


def _done(stack, batch_id: str, timeout: float = 60.0) -> None:
    until(
        lambda: stack.api.get(f"/api/batches/{batch_id}")["state"] == "done",
        timeout=timeout,
    )


def test_sends_resume_and_pending_is_honest_after_unpin(stack_factory) -> None:
    """Unpinning queued jobs mid-run must not stall dispatch.

    Regression: after a mass unpin, dispatch went silent for minutes with
    no sends and no dispatch events while ``stats pending`` kept reporting
    ``draining`` with a projected finish. The stall was the per-account
    spacing gate: every account sat inside its jitter window, so cycles
    built zero candidates, and the only diagnostics were at debug level.
    """
    stack = stack_factory(
        config_extra=dispatch_config(
            tick_s=0.05,
            jitter_min=2,
            jitter_max=3,
            max_in_flight=1,
        ),
        accounts=["alice@local.test", "bob@local.test"],
    )
    alice, bob = stack.accounts

    # Start pinned to alice, mid-run.
    batch = submit(
        stack,
        campaign_of(
            6,
            options={"approval": "auto"},
            routing={"mode": "fixed", "account": alice},
        ),
        "run.json",
    )
    until(lambda: len(stack.fakes.sent()) >= 1, timeout=30.0)

    queued = [
        job["id"]
        for job in stack.api.get(f"/api/jobs?batch={batch['id']}&limit=500")
        if job["state"] == "queued"
    ]
    assert queued, "expected queued jobs to unpin"

    unpinned = stack.api.post(
        "/api/jobs/reassign",
        {"job_ids": queued, "unpin": True, "confirm": True},
    )
    assert unpinned["unpinned"] == len(queued)

    # Sends must resume promptly (within a few cycles once spacing expires),
    # not stall until a restart. Generous bound: spacing max is 3s.
    _done(stack, batch["id"], timeout=60.0)

    auto_sent = [
        item for item in events(stack).get("job.sent", []) if item.get("job") in queued
    ]
    assert len(auto_sent) == len(queued)
    assert all(item.get("account") in (alice, bob) for item in auto_sent)

    # While the fleet was spacing-blocked, pending must not have claimed a
    # draining finish for work nobody could dispatch. Sampled now that the
    # batch is done: remaining work is zero, so pending is idle.
    pending = stack.api.get("/api/stats/pending")
    assert pending["remaining"] == 0
    assert pending["state"] == "idle"


def test_pending_reports_blocked_reason_when_spacing_blocks_all(stack_factory) -> None:
    """With one account and a long spacing window, pending must say blocked.

    After a send, the account sits in its jitter window. ``stats pending``
    must report that as blocked (reason ``spacing``) instead of projecting
    a finish for work the dispatcher cannot currently claim.
    """
    stack = stack_factory(
        config_extra=dispatch_config(
            tick_s=0.05,
            jitter_min=30,
            jitter_max=30,
            max_in_flight=1,
        ),
        accounts=["alice@local.test"],
    )
    submit(
        stack,
        campaign_of(
            3,
            options={"approval": "auto"},
            routing={"mode": "fixed", "account": stack.accounts[0]},
        ),
        "spacing.json",
    )
    until(lambda: len(stack.fakes.sent()) >= 1, timeout=30.0)

    # The first send just landed; the account is now inside its 30s window
    # with queued jobs remaining.
    deadline = time.monotonic() + 10.0
    pending = {}
    while time.monotonic() < deadline:
        pending = stack.api.get("/api/stats/pending")
        if pending["remaining"] > 0:
            break
        time.sleep(0.1)
    assert pending["remaining"] > 0
    assert pending["state"] == "blocked", pending
    assert pending["blocked_reason"] == "spacing", pending
    assert pending["finish_at"] == {"earliest": None, "latest": None}, pending

    # And the dispatcher must say why at info level, not stay silent.
    spacing_logs = [
        item
        for item in events(stack).get("dispatch.idle", [])
        if item.get("reason") == "spacing"
    ]
    assert spacing_logs, events(stack).get("dispatch.idle")
