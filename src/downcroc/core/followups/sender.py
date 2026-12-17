from __future__ import annotations

from dataclasses import dataclass

from downcroc.domain.accounts import AccountStatus
from downcroc.domain.errors import (
    AccountNotFound,
    FollowUpInvalid,
    FollowUpSenderUnavailable,
    FollowUpSenderUnresolved,
)
from downcroc.domain.jobs import Job, SenderPolicy
from downcroc.runtime.logging.setup import EventLogger
from downcroc.store.repositories.accounts import AccountRepo
from downcroc.store.repositories.send_attempts import SendAttemptRepo

SENT_OUTCOMES = frozenset({"sent", "sent_unconfirmed"})


@dataclass(frozen=True)
class ResolvedSender:
    address: str
    name: str
    account_id: str
    policy: SenderPolicy


@dataclass(frozen=True)
class SenderOutcome:
    """One parent's sender resolution without raising.

    ``sender`` is set when the account can send now. Otherwise ``reason``
    says why the follow-up job must be held (account state) or dropped
    (``missing_account`` / ``unresolved``), and ``account_id`` is set
    whenever the account is known.
    """

    sender: ResolvedSender | None = None
    reason: str | None = None
    account_id: str | None = None

    @property
    def held(self) -> bool:
        return self.sender is None and self.account_id is not None

    @property
    def dropped(self) -> bool:
        return self.sender is None and self.account_id is None


class SenderResolver:
    def __init__(
        self,
        accounts: AccountRepo,
        attempts: SendAttemptRepo,
        log: EventLogger,
    ) -> None:
        self._accounts = accounts
        self._attempts = attempts
        self._log = log

    def resolve(self, parent: Job) -> ResolvedSender:
        account_id = parent.account_id or self._attempt_account(parent)
        account = self._account(parent, account_id)
        unavailable = _unavailable_reason(account)
        if unavailable is not None:
            self._log.warning(
                "followup.sender_unavailable",
                parent=parent.id,
                account=account.id,
                reason=unavailable,
            )
            raise FollowUpSenderUnavailable(
                "the parent sender is not available",
                hint="restore or reconnect the parent account",
                fields={"account": account.id},
            )
        return ResolvedSender(
            address=account.address,
            name=account.label,
            account_id=account.id,
            policy=SenderPolicy.PINNED,
        )

    def outcome(self, parent: Job) -> SenderOutcome:
        """Resolve without raising; missing accounts are dropped outcomes."""
        try:
            account_id = parent.account_id or self._attempt_account_outcome(parent)
        except FollowUpSenderUnresolved:
            return SenderOutcome(reason="unresolved")
        if account_id is None:
            return SenderOutcome(reason="unresolved")
        try:
            account = self._accounts.get(account_id)
        except AccountNotFound:
            self._log.warning(
                "followup.sender_unavailable",
                parent=parent.id,
                account=account_id,
                reason="missing_account",
            )
            return SenderOutcome(reason="missing_account")
        unavailable = _unavailable_reason(account)
        if unavailable is not None:
            self._log.warning(
                "followup.sender_unavailable",
                parent=parent.id,
                account=account.id,
                reason=unavailable,
            )
            return SenderOutcome(reason=unavailable, account_id=account.id)
        return SenderOutcome(
            sender=ResolvedSender(
                address=account.address,
                name=account.label,
                account_id=account.id,
                policy=SenderPolicy.PINNED,
            ),
            account_id=account.id,
        )

    def _attempt_account_outcome(self, parent: Job) -> str | None:
        attempt = self._attempts.latest_for_job(parent.id)
        if (
            attempt is None
            or attempt.account_id is None
            or attempt.outcome not in SENT_OUTCOMES
            or attempt.accepted is False
            or attempt.finished_at is None
        ):
            self._log.warning(
                "followup.sender_unresolved",
                parent=parent.id,
                reason="missing_accepted_attempt",
                attempt_count=0 if attempt is None else 1,
            )
            return None
        return attempt.account_id

    def resolve_accounts(self, tokens: tuple[str, ...]) -> tuple[str, ...]:
        """Resolve account ids or addresses to ids, rejecting unknowns."""
        return resolve_account_ids(tokens, self._accounts)

    def filter_accounts(self, tokens: tuple[str, ...]) -> tuple[str, ...]:
        """Resolve tokens tolerantly: unknown tokens drop out with a warning.

        Planning re-resolves stored lists at plan time, when an account may
        have been deleted since declaration; that must not abort the step.
        """
        if not tokens:
            return ()
        by_address = {a.address.casefold(): a.id for a in self._accounts.list()}
        resolved: list[str] = []
        for token in tokens:
            cleaned = token.strip()
            if not cleaned:
                continue
            account_id = by_address.get(cleaned.casefold(), cleaned)
            try:
                self._accounts.get(account_id)
            except AccountNotFound:
                self._log.warning(
                    "followup.send_account_unknown",
                    account=cleaned,
                )
                continue
            if account_id not in resolved:
                resolved.append(account_id)
        return tuple(resolved)


def resolve_account_ids(
    tokens: tuple[str, ...], accounts: AccountRepo
) -> tuple[str, ...]:
    if not tokens:
        return ()
    by_address = {a.address.casefold(): a.id for a in accounts.list()}
    resolved: list[str] = []
    for token in tokens:
        cleaned = token.strip()
        if not cleaned:
            continue
        try:
            accounts.get(cleaned)
            account_id = cleaned
        except AccountNotFound:
            account_id = by_address.get(cleaned.casefold())
        if account_id is None:
            raise FollowUpInvalid(
                f"unknown send account {cleaned}",
                hint="use an account id or a connected account address",
                fields={"account": cleaned},
            )
        if account_id not in resolved:
            resolved.append(account_id)
    return tuple(resolved)

    def _attempt_account(self, parent: Job) -> str:
        attempt = self._attempts.latest_for_job(parent.id)
        if (
            attempt is None
            or attempt.account_id is None
            or attempt.outcome not in SENT_OUTCOMES
            or attempt.accepted is False
            or attempt.finished_at is None
        ):
            self._log.warning(
                "followup.sender_unresolved",
                parent=parent.id,
                reason="missing_accepted_attempt",
                attempt_count=0 if attempt is None else 1,
            )
            raise FollowUpSenderUnresolved(
                "the account that sent the parent cannot be determined",
                hint="send the parent again or pin the parent to an account",
            )
        return attempt.account_id

    def _account(self, parent: Job, account_id: str):
        try:
            return self._accounts.get(account_id)
        except AccountNotFound as error:
            self._log.warning(
                "followup.sender_unavailable",
                parent=parent.id,
                account=account_id,
                reason="missing_account",
            )
            raise FollowUpSenderUnavailable(
                "the parent sender account no longer exists",
                hint="restore the parent account",
            ) from error


def account_block_reason(account) -> str | None:
    """Why an account cannot send right now, or None when it can."""
    return _unavailable_reason(account)


def _unavailable_reason(account) -> str | None:
    if account.archived_at is not None:
        return "archived"
    if account.paused_at is not None:
        return "paused"
    if account.status is AccountStatus.DISABLED:
        return "disabled"
    if account.status is AccountStatus.NEEDS_REAUTH:
        return "needs_reauth"
    if account.status is AccountStatus.PENDING:
        return "pending"
    if account.credential_key is None:
        return "credential_missing"
    return None
