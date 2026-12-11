from __future__ import annotations

import sqlite3
import urllib.parse
import urllib.request
from contextlib import closing

from tests.harness.campaigns import campaign_of, submit
from tests.harness.dispatch import dispatch_config
from tests.harness.followups import age_jobs, done, step, wait_state
from tests.harness.gmail import FakeGmail
from tests.harness.logs import events
from tests.harness.replies import recipient_job
from tests.harness.seed import until


def _connect_gmail(stack, gmail: FakeGmail, address: str) -> str:
    account = stack.api.create_account(address, provider="gmail")
    attempt = stack.api.post(f"/api/accounts/{account['id']}/attempts")
    query = urllib.parse.parse_qs(
        urllib.parse.urlparse(attempt["authorization_url"]).query
    )
    redirect = query["redirect_uri"][0]
    state = query["state"][0]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(
        f"{redirect}?{urllib.parse.urlencode({'code': 'test-code', 'state': state})}",
        timeout=30,
    ) as response:
        response.read()
    until(
        lambda: stack.api.get(f"/api/attempts/{attempt['id']}")["state"] == "succeeded"
    )
    return account["id"]


def _database(stack) -> sqlite3.Connection:
    return sqlite3.connect(stack.daemon.data_home / "downcroc" / "downcroc.db")


def _provider_thread(stack, job_id: str) -> str:
    with closing(_database(stack)) as conn:
        row = conn.execute(
            "select provider_thread_id from send_attempts "
            "where job_id = ? and provider_thread_id is not null "
            "order by started_at desc limit 1",
            (job_id,),
        ).fetchone()
    assert row is not None
    return str(row[0])


def _stack_with_gmail(stack_factory, gmail: FakeGmail):
    # after_batch off: the SMTP seat stays put, so unseated accounts send
    # their work over the Gmail API and record provider thread ids.
    stack = stack_factory(
        config_extra=dispatch_config(smtp_seat_after_batch=False),
        accounts=[],
        extra_providers=lambda fakes: gmail.provider_toml(fakes),
    )
    gmail.sent_sink = stack.fakes.deliver_sent
    return stack


def _seed_holder(stack, first: str) -> str:
    """Send one batch from `first` so the SMTP seat holder is known."""
    seed = submit(
        stack,
        campaign_of(
            1,
            options={"approval": "auto"},
            routing={"mode": "fixed", "account": first},
        ),
        "seed.json",
    )
    done(stack, seed["id"])
    return stack.api.get("/api/doctor/capacity")["smtp_active"][0]


def _batch_with_followup(stack, account: str) -> dict:
    return submit(
        stack,
        campaign_of(
            1,
            options={"approval": "auto"},
            routing={"mode": "fixed", "account": account},
            followups=[
                {
                    "key": "bump-1",
                    "after_days": 1,
                    "subject": "Bump one",
                    "text": "Bump one body",
                }
            ],
        ),
        "thread.json",
    )


def test_stale_thread_retries_without_thread_id(stack_factory) -> None:
    gmail = FakeGmail().start()
    try:
        stack = _stack_with_gmail(stack_factory, gmail)
        first = _connect_gmail(stack, gmail, "one@gmail.test")
        second = _connect_gmail(stack, gmail, "two@gmail.test")
        holder = _seed_holder(stack, first)
        worker = second if holder == first else first

        batch = _batch_with_followup(stack, worker)
        done(stack, batch["id"])
        parent = recipient_job(batch, "person1@example.com")
        thread_id = _provider_thread(stack, parent["id"])

        # The parent thread vanishes from the mailbox (deleted or expired).
        assert gmail.delete(parent["message_id"])
        gmail.send_thread_ids.clear()

        age_jobs(stack, [parent["id"]], 2)
        child_batch = step(stack, batch["id"], "bump-1")
        child = wait_state(stack, child_batch["id"], "person1@example.com", "sent")

        # First send carried the stale threadId (404), retry carried none.
        assert gmail.send_thread_ids == [thread_id, None]
        retries = events(stack).get("gmail.thread_retry", [])
        assert any(item["job"] == child["id"] for item in retries)
        sent = next(
            item for item in events(stack)["job.sent"] if item["job"] == child["id"]
        )
        assert sent["transport"] == "gmail_api"
    finally:
        gmail.stop()


def test_cross_account_thread_id_is_not_reused(stack_factory) -> None:
    gmail = FakeGmail().start()
    try:
        stack = _stack_with_gmail(stack_factory, gmail)
        accounts = [
            _connect_gmail(stack, gmail, "one@gmail.test"),
            _connect_gmail(stack, gmail, "two@gmail.test"),
            _connect_gmail(stack, gmail, "three@gmail.test"),
        ]
        holder = _seed_holder(stack, accounts[0])
        others = [item for item in accounts if item != holder]
        worker, third = others[0], others[1]

        batch = _batch_with_followup(stack, worker)
        done(stack, batch["id"])
        parent = recipient_job(batch, "person1@example.com")
        thread_id = _provider_thread(stack, parent["id"])

        stack.api.raw(
            "PUT",
            f"/api/accounts/{worker}/policy",
            {"daily_allowance": 1},
        )
        age_jobs(stack, [parent["id"]], 2)
        child_batch = step(stack, batch["id"], "bump-1")
        child = next(
            item
            for item in child_batch["recipients"]
            if item["recipient"] == "person1@example.com"
        )
        # Move the queued follow-up to a third mailbox before it sends.
        with closing(_database(stack)) as conn:
            conn.execute(
                "update jobs set account_id = ? where id = ?", (third, child["id"])
            )
            conn.commit()
        gmail.send_thread_ids.clear()
        wait_state(stack, child_batch["id"], "person1@example.com", "sent")

        # The foreign threadId must not be sent under the third account.
        assert gmail.send_thread_ids == [None]
        assert thread_id not in gmail.send_thread_ids
    finally:
        gmail.stop()
