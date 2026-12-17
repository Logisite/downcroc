from __future__ import annotations

from tests.followups.support import declare_ok, parent, patch
from tests.harness.dispatch import dispatch_config
from tests.harness.followups import age_jobs, job, recipient_job, step


def _pending_followup(stack_factory):
    """A follow-up job waiting for approval, still pinned to its sender."""
    stack = stack_factory(
        accounts=["alice@local.test", "bob@local.test"],
        config_extra=dispatch_config(daily_allowance=10),
    )
    batch = parent(stack, 1, "pin.json")
    initial = recipient_job(batch, "person1@example.com")
    declare_ok(stack, batch["id"], "fu1", patch(1, require_approval=True), "fu1.json")
    age_jobs(stack, [initial["id"]], 2)
    child = step(stack, batch["id"], "fu1")
    followup = job(child, "person1@example.com")
    assert followup["sender_policy"] == "pinned"
    assert followup["account_id"] is not None
    return stack, initial, followup


def test_unpin_refuses_followup_jobs(stack_factory) -> None:
    stack, _initial, followup = _pending_followup(stack_factory)
    result = stack.api.post(
        "/api/jobs/reassign",
        {"job_ids": [followup["id"]], "unpin": True, "confirm": True},
    )
    assert result["jobs"] == 0
    assert result["unpinned"] == 0
    assert result["skipped"] == [{"id": followup["id"], "reason": "followup_pinned"}]
    after = stack.api.get(f"/api/jobs/{followup['id']}")
    assert after["sender_policy"] == "pinned"
    assert after["account_id"] == followup["account_id"]


def test_unpin_mixed_selection_unpins_only_the_manual_job(stack_factory) -> None:
    stack, _initial, followup = _pending_followup(stack_factory)
    account = stack.accounts[0]
    manual = stack.api.post(
        "/api/jobs",
        {
            "account_id": account,
            "recipient": "manual@example.com",
            "subject": "Manual",
            "text": "Body",
        },
    )
    assert manual["sender_policy"] == "pinned"
    result = stack.api.post(
        "/api/jobs/reassign",
        {
            "job_ids": [manual["id"], followup["id"]],
            "unpin": True,
            "confirm": True,
        },
    )
    assert result["jobs"] == 1
    assert result["unpinned"] == 1
    assert result["skipped"] == [{"id": followup["id"], "reason": "followup_pinned"}]
    after_manual = stack.api.get(f"/api/jobs/{manual['id']}")
    assert after_manual["sender_policy"] == "auto"
    assert after_manual["account_id"] is None
    after_followup = stack.api.get(f"/api/jobs/{followup['id']}")
    assert after_followup["sender_policy"] == "pinned"
    assert after_followup["account_id"] == followup["account_id"]


def test_unpin_dry_run_reports_followup_skip_without_writing(
    stack_factory,
) -> None:
    stack, _initial, followup = _pending_followup(stack_factory)
    result = stack.api.post(
        "/api/jobs/reassign",
        {"job_ids": [followup["id"]], "unpin": True, "dry_run": True},
    )
    assert result["jobs"] == 0
    assert result["dry_run"] is True
    assert result["skipped"] == [{"id": followup["id"], "reason": "followup_pinned"}]
    after = stack.api.get(f"/api/jobs/{followup['id']}")
    assert after["sender_policy"] == "pinned"
