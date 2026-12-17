from __future__ import annotations

import time

from tests.followups.support import declare_ok, parent, patch
from tests.harness.dispatch import dispatch_config
from tests.harness.followups import age_jobs, job, recipient_job, step
from tests.harness.logs import events
from tests.harness.seed import until


def _stop_checks(stack, minimum_jobs: int) -> list[dict]:
    return [
        item
        for item in events(stack).get("followup.stop_check", [])
        if item.get("jobs", 0) >= minimum_jobs
    ]


def test_stop_checks_run_on_cadence_not_per_dispatch_tick(stack_factory) -> None:
    # check_s=3 against the default 0.05s dispatch tick: per-tick stop
    # checks would emit well over 100 events in the window below, while the
    # cadence-bound check emits a handful.
    stack = stack_factory(
        accounts=["alice@local.test"],
        config_extra=dispatch_config(followup_check_s=3),
    )
    batch = parent(stack, 6, "stopcheck.json")
    initials = [
        recipient_job(batch, f"person{index}@example.com") for index in range(1, 7)
    ]
    declare_ok(stack, batch["id"], "fu1", patch(1, require_approval=True), "fu1.json")
    age_jobs(stack, [item["id"] for item in initials], 2)
    child = step(stack, batch["id"], "fu1")
    first = job(child, "person1@example.com")
    assert first["state"] == "awaiting_approval"

    until(lambda: _stop_checks(stack, 6))
    seen = _stop_checks(stack, 6)
    assert all(isinstance(item["duration_ms"], int) for item in seen)
    assert all(item["cancelled"] == 0 for item in seen)

    time.sleep(7)
    later = _stop_checks(stack, 6)
    assert len(later) - len(seen) <= 4, [len(seen), len(later)]
