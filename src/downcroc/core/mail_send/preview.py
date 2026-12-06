from __future__ import annotations

from datetime import UTC, datetime

from downcroc.api.schemas.actions import BlockerOut
from downcroc.core.dispatch.eligibility import inside_window
from downcroc.domain.accounts import Account


def blocker(code: str, message: str, next_step: str | None = None) -> BlockerOut:
    return BlockerOut(code=code, message=message, next_step=next_step)


def send_blockers(services, account: Account | None) -> list[BlockerOut]:
    blockers: list[BlockerOut] = []
    if services.vault.status().state != "unlocked":
        blockers.append(
            blocker("vault_locked", "unlock the vault before sending", "unlock")
        )
    if account is None:
        blockers.append(blocker("account_state", "no sending account", "accounts"))
        return blockers
    if account.paused_at is not None:
        blockers.append(blocker("hold_active", "the account is paused", "resume"))
    if account.archived_at is not None:
        blockers.append(
            blocker("account_state", "the account is archived", "unarchive")
        )
    if account.status.value != "connected":
        blockers.append(
            blocker("account_state", "connect the account first", "connect")
        )
    if services.holds.service_state().paused:
        blockers.append(blocker("hold_active", "sending is paused", "resume"))
    if services.holds.holds(account_id=account.id):
        blockers.append(blocker("hold_active", "sending is paused", "resume"))
    policy = services.policy.effective(account)
    day = datetime.now(UTC).date().isoformat()
    available = services.quota.available(account.id, day, policy.daily_allowance)
    if available <= 0:
        blockers.append(blocker("quota_exhausted", "no quota left today", "policy"))
    if not inside_window(policy, datetime.now(UTC)):
        blockers.append(blocker("window_closed", "the send window is closed", "policy"))
    return blockers
