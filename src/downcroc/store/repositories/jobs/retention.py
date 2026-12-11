from __future__ import annotations

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from downcroc.domain.jobs import Job, JobState
from downcroc.runtime.clock import utc_now
from downcroc.store.db.models.jobs import JobRow
from downcroc.store.repositories.jobs.archive import archive_jobs
from downcroc.store.repositories.jobs.mapping import to_job


class JobRetentionRepo:
    """Job pruning and content retention, mixed into ``JobRepo``."""

    _sessions: sessionmaker[Session]

    _TERMINAL = (
        JobState.SENT.value,
        JobState.SENT_UNCONFIRMED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
    )

    def prunable(self, cutoff: str | None, keep: int) -> list[Job]:
        """Terminal jobs past ``keep`` or older than ``cutoff``, oldest first."""
        aged = func.coalesce(JobRow.sent_at, JobRow.updated_at)
        terminal = JobRow.state.in_(self._TERMINAL)
        with self._sessions() as session:
            total = session.scalar(
                select(func.count()).select_from(JobRow).where(terminal)
            )
            expired = 0
            if cutoff is not None:
                expired = session.scalar(
                    select(func.count())
                    .select_from(JobRow)
                    .where(terminal, aged < cutoff)
                )
            need = max(int(expired or 0), int(total or 0) - keep)
            if need <= 0:
                return []
            rows = session.scalars(
                select(JobRow).where(terminal).order_by(aged, JobRow.id).limit(need)
            )
            return [to_job(row) for row in rows]

    def content_prunable(self, cutoff: str) -> list[Job]:
        """Terminal jobs whose stored body is past its retention horizon."""
        aged = func.coalesce(JobRow.sent_at, JobRow.updated_at)
        with self._sessions() as session:
            rows = session.scalars(
                select(JobRow)
                .where(
                    JobRow.state.in_(self._TERMINAL),
                    JobRow.body_ref != "",
                    aged < cutoff,
                )
                .order_by(aged, JobRow.id)
            )
            return [to_job(row) for row in rows]

    def clear_body_refs(self, job_ids: list[str]) -> None:
        if not job_ids:
            return
        with self._sessions.begin() as session:
            session.execute(
                update(JobRow).where(JobRow.id.in_(job_ids)).values(body_ref="")
            )

    def delete_many(self, job_ids: list[str]) -> int:
        """Delete jobs, keeping their threading ids in the archive first."""
        if not job_ids:
            return 0
        with self._sessions.begin() as session:
            rows = list(session.scalars(select(JobRow).where(JobRow.id.in_(job_ids))))
            archive_jobs(session, [to_job(row) for row in rows], archived_at=utc_now())
            result = session.execute(delete(JobRow).where(JobRow.id.in_(job_ids)))
            return int(result.rowcount or 0)
