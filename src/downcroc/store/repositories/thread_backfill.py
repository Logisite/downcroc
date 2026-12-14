from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from downcroc.domain.attempts import HoleStatus, ThreadHole
from downcroc.runtime.clock import parse_utc, utc_now
from downcroc.store.db.models import BatchRow, JobRow, SendAttemptRow

SENT_OUTCOMES = ("sent", "sent_unconfirmed", "uncertain")


@dataclass(frozen=True)
class HoleCounts:
    """One account's backfill holes, split by what the worker can do now."""

    account_id: str
    due: int = 0
    waiting: int = 0
    missing: int = 0
    unresolved: int = 0
    uncertain: int = 0
    next_due_at: str | None = None

    @property
    def open(self) -> int:
        # ``uncertain`` is a subset of the open holes: those whose job is
        # still awaiting a reconciliation verdict, not extra holes.
        return self.due + self.waiting

    @property
    def total(self) -> int:
        return self.open + self.missing + self.unresolved


@dataclass(frozen=True)
class HoleDetail:
    """Everything the explain command needs about one hole."""

    attempt_id: str
    job_id: str
    account_id: str | None
    message_id: str | None
    outcome: str
    started_at: str
    finished_at: str | None
    provider_message_id: str | None
    provider_thread_id: str | None
    job_state: str | None
    thread_status: str | None
    first_miss_at: str | None
    missing_at: str | None
    last_checked_at: str | None
    next_check_at: str | None
    check_count: int
    last_result: str | None
    last_scope: str | None
    last_error: str | None


def _base_conditions():
    return (
        SendAttemptRow.outcome.in_(SENT_OUTCOMES),
        SendAttemptRow.provider_thread_id.is_(None),
        JobRow.message_id.is_not(None),
        SendAttemptRow.account_id.is_not(None),
    )


def _to_hole(row: SendAttemptRow, message_id: str) -> ThreadHole:
    return ThreadHole(
        attempt_id=row.id,
        job_id=row.job_id,
        account_id=row.account_id or "",
        message_id=message_id,
        started_at=row.started_at,
        provider_message_id=row.provider_message_id,
        outcome=row.outcome,
        first_miss_at=row.thread_first_miss_at,
        next_check_at=row.thread_next_check_at,
        check_count=row.thread_check_count or 0,
        last_result=row.thread_last_result,
        thread_status=row.provider_thread_status,
    )


class ThreadBackfillRepo:
    """The durable state of the thread-id backfill.

    A hole is due when it is open and its next check is unset or past. New
    columns stay null on rows written before this engine existed, which makes
    those rows due on the first pass after an upgrade.
    """

    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def counts(self, now: str | None = None) -> dict[str, HoleCounts]:
        moment = parse_utc(now or utc_now())
        with self._sessions() as session:
            rows = session.execute(
                select(
                    SendAttemptRow.account_id,
                    SendAttemptRow.provider_thread_status,
                    SendAttemptRow.thread_next_check_at,
                    SendAttemptRow.outcome,
                )
                .join(JobRow, JobRow.id == SendAttemptRow.job_id)
                .where(*_base_conditions())
            )
            grouped: dict[str, dict[str, object]] = {}
            for account_id, status, next_check_at, outcome in rows:
                state = grouped.setdefault(
                    account_id,
                    {
                        "due": 0,
                        "waiting": 0,
                        "missing": 0,
                        "unresolved": 0,
                        "uncertain": 0,
                        "next": None,
                    },
                )
                if outcome == "uncertain" and status is None:
                    state["uncertain"] += 1
                if status == HoleStatus.MISSING:
                    state["missing"] += 1
                    continue
                if status == HoleStatus.UNRESOLVED:
                    state["unresolved"] += 1
                    continue
                next_moment = (
                    parse_utc(next_check_at) if next_check_at is not None else None
                )
                if next_moment is not None and next_moment > moment:
                    state["waiting"] += 1
                    current = state["next"]
                    if current is None or next_moment < current:
                        state["next"] = next_moment
                else:
                    state["due"] += 1
            return {
                account_id: HoleCounts(
                    account_id=account_id,
                    due=int(state["due"]),
                    waiting=int(state["waiting"]),
                    missing=int(state["missing"]),
                    unresolved=int(state["unresolved"]),
                    uncertain=int(state["uncertain"]),
                    next_due_at=_stamp(state["next"]),
                )
                for account_id, state in grouped.items()
            }

    def due_holes(
        self, account_id: str, limit: int, *, now: str | None = None
    ) -> list[ThreadHole]:
        moment = now or utc_now()
        with self._sessions() as session:
            rows = session.execute(
                select(SendAttemptRow, JobRow.message_id)
                .join(JobRow, JobRow.id == SendAttemptRow.job_id)
                .where(*_base_conditions())
                .where(SendAttemptRow.account_id == account_id)
                .where(SendAttemptRow.provider_thread_status.is_(None))
                .where(
                    or_(
                        SendAttemptRow.thread_next_check_at.is_(None),
                        SendAttemptRow.thread_next_check_at <= moment,
                    )
                )
                .order_by(SendAttemptRow.started_at, SendAttemptRow.id)
                .limit(limit)
            )
            return [_to_hole(row, message_id) for row, message_id in rows]

    def detail(self, attempt_id: str) -> HoleDetail | None:
        with self._sessions() as session:
            found = session.execute(
                select(SendAttemptRow, JobRow.message_id, JobRow.state)
                .join(JobRow, JobRow.id == SendAttemptRow.job_id)
                .where(SendAttemptRow.id == attempt_id)
            ).first()
            if found is None:
                return None
            row, message_id, job_state = found
            return HoleDetail(
                attempt_id=row.id,
                job_id=row.job_id,
                account_id=row.account_id,
                message_id=message_id,
                outcome=row.outcome,
                started_at=row.started_at,
                finished_at=row.finished_at,
                provider_message_id=row.provider_message_id,
                provider_thread_id=row.provider_thread_id,
                job_state=job_state,
                thread_status=row.provider_thread_status,
                first_miss_at=row.thread_first_miss_at,
                missing_at=row.thread_missing_at,
                last_checked_at=row.thread_last_checked_at,
                next_check_at=row.thread_next_check_at,
                check_count=row.thread_check_count or 0,
                last_result=row.thread_last_result,
                last_scope=row.thread_last_scope,
                last_error=row.thread_last_error,
            )

    def resolve(
        self,
        attempt_id: str,
        thread_id: str,
        *,
        scope: str,
        now: str | None = None,
    ) -> bool:
        moment = now or utc_now()
        with self._sessions.begin() as session:
            result = session.execute(
                update(SendAttemptRow)
                .where(SendAttemptRow.id == attempt_id)
                .where(SendAttemptRow.provider_thread_id.is_(None))
                .values(
                    provider_thread_id=thread_id,
                    thread_last_checked_at=moment,
                    thread_next_check_at=None,
                    thread_check_count=SendAttemptRow.thread_check_count + 1,
                    thread_last_result="resolved",
                    thread_last_scope=scope,
                    thread_last_error=None,
                )
            )
            return bool(result.rowcount)

    def mark_waiting(
        self,
        attempt_id: str,
        *,
        next_check_at: str,
        result: str,
        scope: str | None,
        error: str | None = None,
        now: str | None = None,
    ) -> bool:
        moment = now or utc_now()
        with self._sessions.begin() as session:
            row = session.get(SendAttemptRow, attempt_id)
            if row is None or row.provider_thread_id is not None:
                return False
            if row.provider_thread_status in {
                HoleStatus.MISSING,
                HoleStatus.UNRESOLVED,
            }:
                return False
            row.thread_last_checked_at = moment
            row.thread_next_check_at = next_check_at
            row.thread_check_count = (row.thread_check_count or 0) + 1
            row.thread_last_result = result
            row.thread_last_scope = scope
            row.thread_last_error = error
            if row.thread_first_miss_at is None:
                row.thread_first_miss_at = moment
            return True

    def mark_missing(
        self,
        attempt_id: str,
        *,
        scope: str | None,
        now: str | None = None,
    ) -> bool:
        return self._close(
            attempt_id,
            status=HoleStatus.MISSING,
            result="absent",
            scope=scope,
            error=None,
            now=now,
        )

    def mark_unresolved(
        self,
        attempt_id: str,
        *,
        scope: str | None,
        error: str | None,
        now: str | None = None,
    ) -> bool:
        return self._close(
            attempt_id,
            status=HoleStatus.UNRESOLVED,
            result="unresolved",
            scope=scope,
            error=error,
            now=now,
        )

    def _close(
        self,
        attempt_id: str,
        *,
        status: HoleStatus,
        result: str,
        scope: str | None,
        error: str | None,
        now: str | None,
    ) -> bool:
        moment = now or utc_now()
        with self._sessions.begin() as session:
            row = session.get(SendAttemptRow, attempt_id)
            if row is None or row.provider_thread_id is not None:
                return False
            if row.provider_thread_status is not None:
                return False
            row.provider_thread_status = status
            row.thread_missing_at = moment
            row.thread_last_checked_at = moment
            row.thread_next_check_at = None
            row.thread_check_count = (row.thread_check_count or 0) + 1
            row.thread_last_result = result
            row.thread_last_scope = scope
            row.thread_last_error = error
            if row.thread_first_miss_at is None:
                row.thread_first_miss_at = moment
            return True

    def reopen(self, attempt_id: str, *, now: str | None = None) -> bool:
        moment = now or utc_now()
        with self._sessions.begin() as session:
            row = session.get(SendAttemptRow, attempt_id)
            if row is None or row.provider_thread_id is not None:
                return False
            row.provider_thread_status = None
            row.thread_missing_at = None
            row.thread_next_check_at = moment
            row.thread_last_result = "reopened"
            return True

    def uncertain_with_thread(self) -> list[tuple[str, str]]:
        """(attempt, account): uncertain, thread captured, job still unsettled.

        These never become holes (the thread id exists), so the worker
        settles them directly instead of searching. All accounts: the
        verdict needs no lane, token, or provider access.
        """
        return self._uncertain_attempts(SendAttemptRow.provider_thread_id.is_not(None))

    def uncertain_missing(self) -> list[tuple[str, str]]:
        """(attempt, account): uncertain attempts already proven absent.

        Rows closed as missing before promotion existed still strand their
        job in ``sent_unconfirmed``; the recorded verdict settles them
        without another search.
        """
        return self._uncertain_attempts(
            SendAttemptRow.provider_thread_status == HoleStatus.MISSING
        )

    def _uncertain_attempts(self, verdict) -> list[tuple[str, str]]:
        with self._sessions() as session:
            rows = session.execute(
                select(SendAttemptRow.id, SendAttemptRow.account_id)
                .join(JobRow, JobRow.id == SendAttemptRow.job_id)
                .where(
                    SendAttemptRow.outcome == "uncertain",
                    SendAttemptRow.account_id.is_not(None),
                    verdict,
                    JobRow.state == "sent_unconfirmed",
                )
                .order_by(SendAttemptRow.started_at, SendAttemptRow.id)
            ).all()
            return [(str(attempt), str(account)) for attempt, account in rows]

    def promote_found(self, attempt_id: str) -> bool:
        """Settle a sent_unconfirmed job whose attempt is now confirmed sent.

        CAS from ``sent_unconfirmed`` only: a job a human already retried or
        cancelled is never touched. ``sent_at`` reuses the attempt's own
        finish time so stats keep the original send day.
        """
        with self._sessions.begin() as session:
            attempt = session.get(SendAttemptRow, attempt_id)
            if attempt is None or attempt.outcome != "uncertain":
                return False
            job = session.get(JobRow, attempt.job_id)
            if job is None or job.state != "sent_unconfirmed":
                return False
            stamp = attempt.finished_at or attempt.started_at
            job.state = "sent"
            job.sent_at = stamp
            job.updated_at = stamp
            job.next_attempt_at = None
            job.lease_owner = None
            job.lease_expires_at = None
            job.last_error_code = None
            job.last_error_message = None
            job.retryable = None
            job.paused_at = None
            job.paused_reason = None
            return True

    def promote_missing(self, attempt_id: str) -> bool:
        """Re-queue a sent_unconfirmed job the searches proved absent.

        CAS from ``sent_unconfirmed`` only. The job returns to
        ``retry_wait`` due immediately; the dispatcher applies quota and
        spacing as for any other retry. ``attempts`` is left alone so the
        dispatcher's max-attempts accounting still sees the failed try.
        """
        with self._sessions.begin() as session:
            attempt = session.get(SendAttemptRow, attempt_id)
            if attempt is None or attempt.outcome != "uncertain":
                return False
            job = session.get(JobRow, attempt.job_id)
            if job is None or job.state != "sent_unconfirmed":
                return False
            moment = utc_now()
            job.state = "retry_wait"
            job.next_attempt_at = moment
            job.updated_at = moment
            job.lease_owner = None
            job.lease_expires_at = None
            job.last_error_code = "reconciled_absent"
            job.last_error_message = "send not found in Sent after full search"
            job.retryable = True
            self._reopen_batch(session, job.batch_id)
            return True

    @staticmethod
    def _reopen_batch(session: Session, batch_id: str | None) -> None:
        """Return a finished batch to sending so its re-queued job can be picked.

        The dispatcher only sends jobs under a sending batch, and a batch
        finalizes to done while its job sits in ``sent_unconfirmed``. Without
        this the re-queued job would strand under the done batch.
        """
        if not batch_id:
            return
        batch = session.get(BatchRow, batch_id)
        if batch is not None and batch.state == "done":
            batch.state = "sending"


def _stamp(moment: object) -> str | None:
    if moment is None:
        return None
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")
