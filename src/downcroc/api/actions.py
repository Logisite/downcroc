from __future__ import annotations

from datetime import UTC, datetime

from downcroc.api.actions_send import AccountHealth, SendPolicyMixin, _blocker
from downcroc.api.schemas.actions import ActionOut, BlockerOut, Envelope
from downcroc.core.accounts.eligibility import AccountEligibility
from downcroc.core.bootstrap import Services
from downcroc.domain.accounts import Account, AccountStatus
from downcroc.domain.attempts import AttemptState, ConnectAttempt
from downcroc.domain.batches import Batch, BatchState
from downcroc.domain.jobs import Job, JobState


def _action(
    enabled: bool,
    reason: str | None = None,
    code: str | None = None,
    *,
    confirm: bool = False,
    danger: bool = False,
) -> ActionOut:
    if enabled:
        return ActionOut(
            enabled=True,
            requires_confirmation=confirm,
            danger=danger,
        )
    return ActionOut(
        enabled=False,
        reason=reason,
        code=code,
        requires_confirmation=confirm,
        danger=danger,
    )


class ActionBuilder(SendPolicyMixin):
    """Compute actions and blockers from live services, never from state alone."""

    def __init__(self, services: Services) -> None:
        self._services = services
        self._status = services.vault.status()
        self._vault_exists = services.vault.exists()
        self._vault_unlocked = self._status.state == "unlocked"
        self._service_paused = services.holds.service_state().paused
        self._moment = datetime.now(UTC)
        self._eligibility = AccountEligibility(services.policy, services.presence)
        self._health: dict[str, AccountHealth | None] = {}

    # -- resource envelopes ------------------------------------------------

    def vault(self) -> Envelope:
        locked = self._status.state != "unlocked"
        actions = {
            "init": _action(
                not self._vault_exists,
                "the vault already exists",
                "vault_state",
                confirm=True,
                danger=True,
            ),
            "unlock": _action(
                self._vault_exists and locked,
                "the vault is already unlocked"
                if not locked
                else "the vault is missing",
                "vault_state",
            ),
            "lock": _action(
                not locked,
                "the vault is already locked" if locked else None,
                "vault_state",
                confirm=True,
            ),
        }
        blockers = []
        if locked and self._vault_exists:
            blockers.append(
                _blocker(
                    "vault_locked",
                    "unlock the vault to read credentials and send mail",
                    "unlock",
                )
            )
        return self._envelope(actions, blockers)

    def service(self) -> Envelope:
        paused = self._service_paused
        actions = {
            "pause": _action(
                not paused,
                "sending is already paused" if paused else None,
                "hold_active",
                confirm=True,
            ),
            "resume": _action(paused, "sending is not paused", "hold_active"),
            "stop": _action(True, confirm=True, danger=True),
        }
        blockers = []
        if not self._vault_unlocked:
            blockers.append(self._vault_blocker())
        if paused:
            blockers.append(self._hold_blocker("the service is paused"))
        return self._envelope(actions, blockers)

    def config(self) -> Envelope:
        restart = any(
            field.get("restart_required") for field in self._services.config.fields()
        )
        blockers = []
        if restart:
            blockers.append(
                _blocker(
                    "restart_required",
                    "some settings take effect only after the daemon restarts",
                    "restart",
                )
            )
        return self._envelope({"patch": _action(True)}, blockers)

    def batch(self, batch: Batch) -> Envelope:
        awaiting = batch.state is BatchState.AWAITING_APPROVAL
        sending = batch.state is BatchState.SENDING
        terminal = batch.state in (BatchState.DONE, BatchState.CANCELLED)
        paused = batch.paused_at is not None
        ready = self._send_ready(batch.account_id, batch=batch)
        actions = {
            "approve": _action(
                awaiting,
                "the batch is not awaiting approval",
                "batch_state",
                confirm=True,
            ),
            "cancel": _action(
                not terminal,
                "the batch is already finished",
                "batch_state",
                confirm=True,
                danger=True,
            ),
            "pause": _action(
                sending and not paused,
                "the batch is already paused" if paused else "the batch is not sending",
                "hold_active" if paused else "batch_state",
                confirm=True,
            ),
            "resume": _action(
                paused,
                "the batch is not paused",
                "hold_active",
            ),
            "reassign": _action(
                not terminal and not paused,
                "the batch is already finished"
                if terminal
                else "resume the batch before reassigning",
                "batch_state",
            ),
            "test_send": _action(
                not terminal and ready,
                "the batch is already finished"
                if terminal
                else self._send_reason(batch.account_id, batch=batch),
                "batch_state"
                if terminal
                else self._send_code(batch.account_id, batch=batch),
            ),
            "delete": _action(
                terminal,
                "only a finished batch can be deleted",
                "batch_state",
                confirm=True,
                danger=True,
            ),
            "declare": _action(
                not terminal,
                "the batch is already finished",
                "batch_state",
            ),
        }
        return self._envelope(
            actions, self._send_blockers(batch.account_id, batch=batch)
        )

    def job(self, job: Job) -> Envelope:
        paused = job.paused_at is not None
        terminal = job.state in (
            JobState.SENT,
            JobState.SENT_UNCONFIRMED,
            JobState.FAILED,
            JobState.CANCELLED,
        )
        sendable = job.state in (JobState.QUEUED, JobState.RETRY_WAIT)
        retryable = job.state is JobState.FAILED
        ready = self._send_ready(job.account_id, job=job)
        actions = {
            "send": _action(
                sendable and ready,
                self._send_reason(job.account_id, job=job)
                or "the job cannot be sent from this state",
                self._send_code(job.account_id, job=job) or "batch_state",
            ),
            "pause": _action(
                job.state in (JobState.QUEUED, JobState.RETRY_WAIT, JobState.SENDING)
                and not paused,
                "the job is already paused" if paused else "the job cannot be paused",
                "hold_active" if paused else "batch_state",
                confirm=True,
            ),
            "resume": _action(paused, "the job is not paused", "hold_active"),
            "cancel": _action(
                job.state
                in (JobState.QUEUED, JobState.RETRY_WAIT, JobState.AWAITING_APPROVAL)
                and not paused,
                "the job cannot be cancelled from this state",
                "batch_state",
                confirm=True,
            ),
            "retry": _action(
                retryable and ready,
                self._send_reason(job.account_id, job=job) or "the job has not failed",
                self._send_code(job.account_id, job=job) or "batch_state",
            ),
            "delete": _action(
                terminal,
                "the job has not finished",
                "batch_state",
                confirm=True,
                danger=True,
            ),
        }
        return self._envelope(actions, self._send_blockers(job.account_id, job=job))

    def account(self, account: Account) -> Envelope:
        status = account.status
        archived = account.archived_at is not None
        paused = account.paused_at is not None
        connected = status is AccountStatus.CONNECTED
        can_connect = status in (
            AccountStatus.PENDING,
            AccountStatus.NEEDS_REAUTH,
            AccountStatus.UNVERIFIED,
        )
        usable = connected and not archived
        actions = {
            "connect": _action(
                can_connect,
                "the account is already connected",
                "account_state",
            ),
            "verify": _action(connected, "connect the account first", "account_state"),
            "sync": _action(usable, "the account is not connected", "account_state"),
            "watcher": _action(usable, "the account is not connected", "account_state"),
            "inbound": _action(usable, "the account is not connected", "account_state"),
            "pause": _action(
                usable and not paused,
                "the account is archived"
                if archived
                else ("the account is already paused" if paused else "connect first"),
                "account_state" if not usable else "hold_active",
                confirm=True,
            ),
            "resume": _action(
                paused,
                "the account is not paused",
                "hold_active",
            ),
            "archive": _action(
                not archived,
                "the account is already archived",
                "account_state",
                confirm=True,
            ),
            "unarchive": _action(
                archived, "the account is not archived", "account_state", confirm=True
            ),
            "delete": _action(True, confirm=True, danger=True),
        }
        blockers = []
        if not connected:
            blockers.append(
                _blocker(
                    "account_state",
                    "connect the account before using it",
                    "connect",
                )
            )
        if archived:
            blockers.append(
                _blocker(
                    "account_state",
                    "the account is archived",
                    "unarchive",
                )
            )
        if paused:
            blockers.append(self._hold_blocker("the account is paused"))
        return self._envelope(actions, blockers)

    def attempt(self, attempt: ConnectAttempt) -> Envelope:
        pending = attempt.state is AttemptState.PENDING
        actions = {
            "cancel": _action(
                pending, "the attempt is no longer pending", "account_state"
            ),
            "retry": _action(
                not pending, "the attempt is still pending", "account_state"
            ),
        }
        return self._envelope(actions, [])

    def followup(self, report) -> Envelope:
        declared = [row for row in report.steps if row.version is not None]
        states = {row.state for row in declared}
        removable = bool(
            states & {"scheduled", "pending", "deferred", "parent_not_sent"}
        )
        retirable = bool(states - {"retired", "cancelled_child"})
        actions = {
            "declare": _action(True),
            "remove": _action(removable, "no step can be removed", "batch_state"),
            "retire": _action(
                retirable,
                "no step can be retired",
                "batch_state",
                confirm=True,
                danger=True,
            ),
        }
        return self._envelope(actions, [])

    def outlook(self, items: list[dict[str, object]]) -> Envelope:
        declared = [item for item in items if item.get("version") is not None]
        states = {str(item.get("state") or "") for item in declared}
        removable = bool(
            states & {"scheduled", "pending", "deferred", "parent_not_sent"}
        )
        retirable = bool(states - {"retired", "cancelled_child"})
        actions = {
            "declare": _action(True),
            "remove": _action(removable, "no step can be removed", "batch_state"),
            "retire": _action(
                retirable,
                "no step can be retired",
                "batch_state",
                confirm=True,
                danger=True,
            ),
        }
        return self._envelope(actions, [])

    # -- building blocks ---------------------------------------------------

    def _vault_blocker(self) -> BlockerOut:
        return _blocker(
            "vault_locked",
            "unlock the vault before sending",
            "unlock",
        )

    def _hold_blocker(self, message: str) -> BlockerOut:
        return _blocker("hold_active", message, "resume")

    def _envelope(
        self, actions: dict[str, ActionOut], blockers: list[BlockerOut]
    ) -> Envelope:
        return Envelope(
            actions=actions,
            blockers=blockers,
            as_of=self._moment.isoformat(timespec="milliseconds").replace(
                "+00:00", "Z"
            ),
        )
