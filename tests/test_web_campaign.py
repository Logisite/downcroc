from __future__ import annotations

import json
from pathlib import Path

from tests.harness.campaigns import campaign_of, submit
from tests.harness.dispatch import dispatch_config
from tests.harness.seed import until


def test_test_send_sends_one_rendered_row(stack_factory) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    batch = submit(stack, campaign_of(2))
    sent = stack.api.post(
        f"/api/batches/{batch['id']}/test-send",
        {"key": "m1", "recipient": "test@example.com"},
    )
    assert sent["recipient"] == "test@example.com"
    until(lambda: stack.fakes.sent() != [])
    message = stack.fakes.sent()[0]
    assert message["Subject"] == "Subject 1"
    assert message["To"].endswith("test@example.com")
    # original batch recipients are not sent
    assert len(stack.fakes.sent()) == 1


def test_submit_twice_with_client_request_id_is_idempotent(
    stack_factory, tmp_path: Path
) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    document = campaign_of(1)
    path = tmp_path / "campaign.json"
    path.write_text(json.dumps(document))
    body = {"path": str(path), "client_request_id": "campaign-req"}
    first = stack.api.post("/api/batches", body)
    second = stack.api.post("/api/batches", body)
    assert first["id"] == second["id"]
    assert second["idempotent"] is True
    assert len(stack.api.get("/api/batches?limit=500")) == 1

    status, payload = stack.api.raw("POST", "/api/batches", {**body, "template": None})
    assert status in (200, 201, 409)
    assert payload["id"] == first["id"] or payload["error"] == "idempotency_conflict"


def test_path_and_upload_id_mutually_exclusive(stack_factory, tmp_path: Path) -> None:
    stack = stack_factory(accounts=["alice@local.test"], config_extra=dispatch_config())
    path = tmp_path / "campaign.json"
    path.write_text(json.dumps(campaign_of(1)))
    status, _ = stack.api.raw(
        "POST", "/api/batches", {"path": str(path), "upload_id": "x"}
    )
    assert status == 422
    status, _ = stack.api.raw("POST", "/api/batches", {})
    assert status == 422
