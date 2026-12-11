from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

from tests.conftest import Stack
from tests.harness.campaigns import campaign_of, submit
from tests.harness.dispatch import dispatch_config
from tests.harness.followups import age_jobs, done, step, wait_state
from tests.harness.logs import events
from tests.harness.replies import (
    account_address,
    deliver_reply,
    recipient_job,
    sync_and_wait,
)
from tests.harness.seed import until


def _database(stack: Stack) -> sqlite3.Connection:
    return sqlite3.connect(stack.daemon.data_home / "downcroc" / "downcroc.db")


def _pruned(stack: Stack, table: str) -> None:
    until(
        lambda: any(
            item["table"] == table and item["count"] > 0
            for item in events(stack).get("retention.pruned", [])
        ),
        timeout=30.0,
    )


def _campaign(stack: Stack, account: str, count: int) -> dict:
    return submit(
        stack,
        campaign_of(
            count,
            options={"approval": "auto"},
            routing={"mode": "fixed", "account": account},
            followups=[
                {
                    "key": "bump-1",
                    "after_days": 50,
                    "subject": "Bump one",
                    "text": "Bump one body",
                }
            ],
        ),
        "retention.json",
    )


def _sent_event(stack: Stack, job_id: str) -> dict:
    return next(item for item in events(stack)["job.sent"] if item["job"] == job_id)


def test_followup_after_content_prune_keeps_threading(stack_factory) -> None:
    stack = stack_factory(
        config_extra=dispatch_config(retention_check_s=0.05, jobs_days=30)
    )
    account = stack.accounts[0]
    batch = _campaign(stack, account, 1)
    done(stack, batch["id"])
    parent = recipient_job(batch, "person1@example.com")

    stack.api.post("/api/service/pause", {"reason": "age the job"})
    age_jobs(stack, [parent["id"]], 40)
    _pruned(stack, "job_content")

    with closing(_database(stack)) as conn:
        row = conn.execute(
            "select body_ref from jobs where id = ?", (parent["id"],)
        ).fetchone()
    assert row == ("",)

    age_jobs(stack, [parent["id"]], 60)
    stack.api.post("/api/service/resume", {})
    child_batch = step(stack, batch["id"], "bump-1")
    child = wait_state(stack, child_batch["id"], "person1@example.com", "sent")

    sent = _sent_event(stack, child["id"])
    assert sent["in_reply_to"] == parent["message_id"]
    assert sent["thread_root"] == parent["id"]


def test_followup_after_metadata_and_mail_prune(stack_factory) -> None:
    stack = stack_factory(
        config_extra=dispatch_config(
            retention_check_s=0.05,
            jobs_days=30,
            jobs_metadata_days=30,
            mail_days=90,
        )
    )
    account = stack.accounts[0]
    batch = _campaign(stack, account, 2)
    done(stack, batch["id"])
    first = recipient_job(batch, "person1@example.com")
    second = recipient_job(batch, "person2@example.com")
    deliver_reply(
        stack.fakes,
        to_address=account_address(stack, account),
        from_address="person1@example.com",
        subject=first["subject"],
        in_reply_to=first["message_id"],
    )
    messages = sync_and_wait(stack, account, expected=1)

    stack.api.post("/api/service/pause", {"reason": "age the batch"})
    age_jobs(stack, [first["id"], second["id"]], 40)
    old_mail = (datetime.now(UTC) - timedelta(days=100)).isoformat(
        timespec="milliseconds"
    )
    with closing(_database(stack)) as conn:
        conn.execute(
            "update messages set ingested_at = ? where id = ?",
            (old_mail, messages[0]["id"]),
        )
        conn.commit()
    _pruned(stack, "jobs")
    _pruned(stack, "messages")

    assert stack.api.get(f"/api/jobs?batch={batch['id']}") == []
    with closing(_database(stack)) as conn:
        archived = conn.execute(
            "select job_id from job_thread_archive where batch_id = ? order by job_id",
            (batch["id"],),
        ).fetchall()
        assert {row[0] for row in archived} == {first["id"], second["id"]}
        signal = conn.execute(
            "select reply, bounce from thread_signal_archive where root_message_id = ?",
            (first["message_id"],),
        ).fetchone()
        assert signal == (1, 0)
        old_sent = (
            (datetime.now(UTC) - timedelta(days=60))
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        conn.execute(
            "update job_thread_archive set sent_at = ? where batch_id = ?",
            (old_sent, batch["id"]),
        )
        conn.commit()

    stack.api.post("/api/service/resume", {})
    child_batch = step(stack, batch["id"], "bump-1")
    recipients = [item["recipient"] for item in child_batch["recipients"]]
    assert recipients == ["person2@example.com"]
    child = wait_state(stack, child_batch["id"], "person2@example.com", "sent")

    sent = _sent_event(stack, child["id"])
    assert sent["in_reply_to"] == second["message_id"]
    assert sent["thread_root"] == second["id"]
