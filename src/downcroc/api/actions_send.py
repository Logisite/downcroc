from __future__ import annotations

from dataclasses import dataclass

from downcroc.api.schemas.actions import BlockerOut
from downcroc.core.dispatch.eligibility import inside_window
from downcroc.domain.accounts import Account
from downcroc.domain.batches import Batch, BatchState
from downcroc.domain.errors import AccountNotFound
from downcroc.domain.jobs import Job


@dataclass(frozen=True)
class AccountHealth:
    account: Account
    sendable: bool
    routable: bool
    quota_available: int
    window_open: bool
    lanes: int


def _blocker(code: str, message: str, next_step: str | None = None) -> BlockerOut:
    return BlockerOut(code=code, message=message, next_step=next_step)


class SendPolicyMixin:
    """Reusable send-readiness checks for the action builder."""

    _vault_unlocked: bool
    _service_paused: bool

    def _health_for(self, account_id: str | None) -> AccountHealth | None:
        if account_id is None:
            return None
        if account_id in self._health:
            return self._health[account_id]
        try:
            account = self._services.accounts.get(account_id)
        except AccountNotFound:
            self._health[account_id] = None
            return None
        policy = self._services.policy.effective(account)
        day = self._moment.date().isoformat()
        health = AccountHealth(
            account=account,
            sendable=self._eligibility.sendable(account),
            routable=self._eligibility.routable(account),
            quota_available=self._services.quota.available(
                account.id, day, policy.daily_allowance
            ),
            window_open=inside_window(policy, self._moment),
            lanes=self._services.capacity.fleet([account.id]).throughput,
        )
        self._health[account_id] = health
        return health

    def _scope_health(self, account_id: str | None) -> AccountHealth | None:
        if account_id is not None:
            return self._health_for(account_id)
        for account in self._services.capacity.fleet().accounts:
            health = self._health_for(account.id)
            if health is not None:
                return health
        return None

    def _send_ready(
        self,
        account_id: str | None,
        *,
        batch: Batch | None = None,
        job: Job | None = None,
    ) -> bool:
        if not self._vault_unlocked or self._service_paused:
            return False
        if (batch is not None and batch.paused_at is not None) or (
            job is not None and job.paused_at is not None
        ):
            return False
        health = self._scope_health(account_id)
        if health is None:
            return False
        return (
            health.sendable
            and health.lanes > 0
            and health.quota_available > 0
            and health.window_open
        )

    def _send_blockers(
        self,
        account_id: str | None,
        *,
        batch: Batch | None = None,
        job: Job | None = None,
    ) -> list[BlockerOut]:
        blockers: list[BlockerOut] = []
        if not self._vault_unlocked:
            blockers.append(self._vault_blocker())
        if self._service_paused:
            blockers.append(self._hold_blocker("the service is paused"))
        if batch is not None and batch.paused_at is not None:
            blockers.append(self._hold_blocker("the batch is paused"))
        if job is not None and job.paused_at is not None:
            blockers.append(self._hold_blocker("the job is paused"))
        health = self._scope_health(account_id)
        if health is None:
            blockers.append(
                _blocker(
                    "account_state",
                    "the account is missing or has no sending transport",
                    "accounts",
                )
            )
        else:
            if not health.sendable or health.lanes <= 0:
                blockers.append(
                    _blocker(
                        "account_state",
                        "the account has no usable sending transport",
                        "accounts",
                    )
                )
            if health.quota_available <= 0:
                blockers.append(
                    _blocker(
                        "quota_exhausted",
                        "the account has no quota left today",
                        "policy",
                    )
                )
            if not health.window_open:
                blockers.append(
                    _blocker(
                        "window_closed",
                        "the send window is closed right now",
                        "policy",
                    )
                )
        if batch is not None and batch.state is BatchState.AWAITING_APPROVAL:
            blockers.append(
                _blocker(
                    "approval_required",
                    "approve the batch before its mail is sent",
                    "approve",
                )
            )
        return blockers

    def _send_reason(self, account_id: str | None, **scope) -> str | None:
        blockers = self._send_blockers(account_id, **scope)
        return blockers[0].message if blockers else None

    def _send_code(self, account_id: str | None, **scope) -> str | None:
        blockers = self._send_blockers(account_id, **scope)
        return blockers[0].code if blockers else None

    def _vault_blocker(self) -> BlockerOut:
        raise NotImplementedError

    def _hold_blocker(self, message: str) -> BlockerOut:
        raise NotImplementedError
