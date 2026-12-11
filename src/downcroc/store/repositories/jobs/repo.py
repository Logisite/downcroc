from __future__ import annotations

import json

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from downcroc.domain.errors import JobNotFound
from downcroc.domain.jobs import Job, JobState, NewJob
from downcroc.runtime.clock import utc_now
from downcroc.store.db.models import JobRow
from downcroc.store.repositories.jobs.archive import (
    archived_initial_jobs,
    archived_job_by_id,
    archived_thread_jobs,
)
from downcroc.store.repositories.jobs.mapping import to_job, to_row
from downcroc.store.repositories.jobs.retention import JobRetentionRepo
from downcroc.store.repositories.jobs.senders import JobSenderRepo
from downcroc.store.repositories.jobs.states import JobStateRepo

_SENDABLE = (JobState.QUEUED.value, JobState.RETRY_WAIT.value)
_ACTIVE = (
    JobState.AWAITING_APPROVAL.value,
    JobState.QUEUED.value,
    JobState.SENDING.value,
    JobState.RETRY_WAIT.value,
)


class JobRepo(JobSenderRepo, JobStateRepo, JobRetentionRepo):
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def create(self, job: NewJob) -> Job:
        with self._sessions.begin() as session:
            session.add(to_row(job))
        return self.get(job.id)

    def create_many(self, jobs: list[NewJob]) -> None:
        if not jobs:
            return
        with self._sessions.begin() as session:
            session.add_all([to_row(job) for job in jobs])

    def get(self, job_id: str) -> Job:
        with self._sessions() as session:
            row = session.get(JobRow, job_id)
            if row is None:
                raise JobNotFound(f"no job {job_id}")
            return to_job(row)

    def set_delivered_message_id(self, job_id: str, message_id: str) -> None:
        with self._sessions.begin() as session:
            row = session.get(JobRow, job_id)
            if row is None:
                raise JobNotFound(f"no job {job_id}")
            row.delivered_message_id = message_id
            row.updated_at = utc_now()

    def sent_without_delivered_id(self, account_id: str, limit: int) -> list[Job]:
        with self._sessions() as session:
            rows = session.scalars(
                select(JobRow)
                .where(
                    JobRow.account_id == account_id,
                    JobRow.state.in_(("sent", "sent_unconfirmed")),
                    JobRow.delivered_message_id.is_(None),
                )
                .order_by(JobRow.created_at, JobRow.id)
                .limit(limit)
            )
            return [to_job(row) for row in rows]

    def list(
        self,
        *,
        batch_id: str | None = None,
        account_id: str | None = None,
        state: str | None = None,
        limit: int = 100,
        offset: int = 0,
        newest_first: bool = False,
    ) -> list[Job]:
        query = self._filtered(batch_id, account_id, state)
        order = (
            (JobRow.created_at.desc(), JobRow.id.desc())
            if newest_first
            else (JobRow.created_at, JobRow.id)
        )
        query = query.order_by(*order).offset(offset).limit(limit)
        with self._sessions() as session:
            return [to_job(row) for row in session.scalars(query)]

    def initial_jobs_for_batch(self, batch_id: str, limit: int) -> list[Job]:
        """Live roots of a batch plus any pruned roots kept in the archive."""
        live = self.list(batch_id=batch_id, limit=limit)
        with self._sessions() as session:
            archived = archived_initial_jobs(session, batch_id, limit)
        known = {job.id for job in live}
        merged = [*live, *(job for job in archived if job.id not in known)]
        merged.sort(key=lambda job: (job.created_at, job.id))
        return merged[:limit]

    def thread_job(self, job_id: str) -> Job:
        """A job for thread walks: the live row, else its archived copy."""
        try:
            return self.get(job_id)
        except JobNotFound:
            pass
        with self._sessions() as session:
            archived = archived_job_by_id(session, job_id)
        if archived is None:
            raise JobNotFound(f"no job {job_id}")
        return archived

    def count(
        self,
        *,
        batch_id: str | None = None,
        account_id: str | None = None,
        state: str | None = None,
    ) -> int:
        query = self._filtered(batch_id, account_id, state)
        count = select(func.count()).select_from(query.subquery())
        with self._sessions() as session:
            return int(session.scalar(count) or 0)

    def list_related(
        self,
        *,
        thread_id: str,
        root_message_id: str | None,
        job_ids: list[str],
    ) -> list[Job]:
        conditions = [
            JobRow.thread_root_job_id == thread_id,
            JobRow.id == thread_id,
        ]
        if root_message_id:
            conditions.append(JobRow.message_id == root_message_id)
        if job_ids:
            conditions.append(JobRow.id.in_(job_ids))
            conditions.append(JobRow.thread_root_job_id.in_(job_ids))
        query = (
            select(JobRow)
            .where(or_(*conditions))
            .order_by(JobRow.created_at, JobRow.id)
        )
        with self._sessions() as session:
            return [to_job(row) for row in session.scalars(query)]

    @staticmethod
    def _filtered(
        batch_id: str | None,
        account_id: str | None,
        state: str | None,
    ):
        query = select(JobRow)
        if batch_id is not None:
            query = query.where(JobRow.batch_id == batch_id)
        if account_id is not None:
            query = query.where(JobRow.account_id == account_id)
        if state is not None:
            query = query.where(JobRow.state == state)
        return query

    def thread_jobs(self, thread_root_job_id: str) -> list[Job]:
        return self.thread_jobs_many([thread_root_job_id]).get(thread_root_job_id, [])

    def thread_jobs_many(self, root_ids: list[str]) -> dict[str, list[Job]]:
        if not root_ids:
            return {}
        with self._sessions() as session:
            rows = session.scalars(
                select(JobRow)
                .where(JobRow.thread_root_job_id.in_(root_ids))
                .order_by(JobRow.created_at, JobRow.id)
            )
            grouped: dict[str, list[Job]] = {}
            for row in rows:
                grouped.setdefault(row.thread_root_job_id or "", []).append(to_job(row))
            for root, archived in archived_thread_jobs(session, root_ids).items():
                combined = grouped.setdefault(root, [])
                known = {job.id for job in combined}
                combined.extend(job for job in archived if job.id not in known)
                combined.sort(key=lambda job: (job.created_at, job.id))
            return grouped

    def pending_followups(self, limit: int = 1000) -> list[Job]:
        active = (
            JobState.QUEUED.value,
            JobState.AWAITING_APPROVAL.value,
            JobState.RETRY_WAIT.value,
        )
        with self._sessions() as session:
            rows = session.scalars(
                select(JobRow)
                .where(JobRow.step_key.is_not(None), JobRow.state.in_(active))
                .order_by(JobRow.created_at, JobRow.id)
                .limit(limit)
            )
            return [to_job(row) for row in rows]

    def get_by_client_request_id(self, client_request_id: str) -> Job | None:
        with self._sessions() as session:
            row = session.scalar(
                select(JobRow).where(JobRow.client_request_id == client_request_id)
            )
            return to_job(row) if row is not None else None

    def message_id_exists(self, message_id: str) -> bool:
        with self._sessions() as session:
            row = session.scalar(
                select(JobRow.id).where(JobRow.message_id == message_id).limit(1)
            )
            return row is not None

    def overlap(self, recipients: set[str], since: str) -> dict[str, int]:
        if not recipients:
            return {}
        with self._sessions() as session:
            rows = session.execute(
                select(JobRow.batch_id, func.count())
                .where(
                    JobRow.recipient.in_(recipients),
                    JobRow.created_at >= since,
                    JobRow.batch_id != "manual",
                )
                .group_by(JobRow.batch_id)
            )
            return {batch_id: int(count) for batch_id, count in rows}

    def due(self, account_id: str, now: str, limit: int = 50) -> list[Job]:
        sendable = JobRow.state.in_(_SENDABLE) & (
            (JobRow.next_attempt_at.is_(None)) | (JobRow.next_attempt_at <= now)
        )
        expired = (JobRow.state == JobState.SENDING.value) & (
            JobRow.lease_expires_at.is_(None) | (JobRow.lease_expires_at <= now)
        )
        query = (
            select(JobRow)
            .where(
                JobRow.account_id == account_id,
                JobRow.paused_at.is_(None),
                sendable | expired,
            )
            .order_by(
                func.coalesce(JobRow.next_attempt_at, JobRow.created_at),
                JobRow.created_at,
                JobRow.id,
            )
            .limit(limit)
        )
        with self._sessions() as session:
            return [to_job(row) for row in session.scalars(query)]

    def due_auto(self, now: str, limit: int = 50) -> list[Job]:
        sendable = (
            (JobRow.sender_policy == "auto")
            & JobRow.state.in_(_SENDABLE)
            & ((JobRow.next_attempt_at.is_(None)) | (JobRow.next_attempt_at <= now))
        )
        expired = (
            (JobRow.sender_policy == "auto")
            & (JobRow.state == JobState.SENDING.value)
            & (JobRow.lease_expires_at.is_(None) | (JobRow.lease_expires_at <= now))
        )
        query = (
            select(JobRow)
            .where(JobRow.paused_at.is_(None), sendable | expired)
            .order_by(
                func.coalesce(JobRow.next_attempt_at, JobRow.created_at),
                JobRow.created_at,
                JobRow.id,
            )
            .limit(limit)
        )
        with self._sessions() as session:
            return [to_job(row) for row in session.scalars(query)]

    def active_batch_ids(self) -> set[str]:
        with self._sessions() as session:
            rows = session.scalars(
                select(JobRow.batch_id).where(JobRow.state.in_(_ACTIVE))
            )
            return {str(row) for row in rows}

    def set_thread(
        self,
        job_id: str,
        *,
        parent_job_id: str | None,
        thread_root_job_id: str | None,
    ) -> None:
        with self._sessions.begin() as session:
            row = session.get(JobRow, job_id)
            if row is not None:
                row.parent_job_id = parent_job_id
                row.thread_root_job_id = thread_root_job_id

    def set_extension(self, job_id: str, extension: str) -> None:
        with self._sessions.begin() as session:
            row = session.get(JobRow, job_id)
            if row is not None:
                values = json.loads(row.vars_json) if row.vars_json else {}
                values["extension"] = extension
                row.vars_json = json.dumps(values)

    def counts(self, batch_id: str) -> dict[str, int]:
        with self._sessions() as session:
            rows = session.execute(
                select(JobRow.state, func.count())
                .where(JobRow.batch_id == batch_id)
                .group_by(JobRow.state)
            )
            return {state: count for state, count in rows}

    def last_activity(self, batch_ids: list[str]) -> dict[str, str]:
        if not batch_ids:
            return {}
        moment = func.max(func.coalesce(JobRow.sent_at, JobRow.updated_at))
        with self._sessions() as session:
            rows = session.execute(
                select(JobRow.batch_id, moment)
                .where(JobRow.batch_id.in_(batch_ids))
                .group_by(JobRow.batch_id)
            )
            return {
                batch_id: value
                for batch_id, value in rows
                if isinstance(value, str) and value
            }

    def account_counts(self, account_id: str) -> dict[str, int]:
        with self._sessions() as session:
            rows = session.execute(
                select(JobRow.state, func.count())
                .where(JobRow.account_id == account_id)
                .group_by(JobRow.state)
            )
            return {state: count for state, count in rows}

    def delete(self, job_id: str) -> Job:
        with self._sessions.begin() as session:
            row = self._row(session, job_id)
            job = to_job(row)
            session.delete(row)
        return job

    def activity_rows(
        self,
    ) -> list[tuple[str, str | None, str | None, str | None, str]]:
        with self._sessions() as session:
            rows = session.execute(
                select(
                    JobRow.id,
                    JobRow.account_id,
                    JobRow.sent_at,
                    JobRow.updated_at,
                    JobRow.state,
                )
            )
            return [(row[0], row[1], row[2], row[3], row[4]) for row in rows]

    def ids_in_states(self, batch_id: str, states: tuple[JobState, ...]) -> list[str]:
        wanted = tuple(state.value for state in states)
        with self._sessions() as session:
            rows = session.scalars(
                select(JobRow.id)
                .where(JobRow.batch_id == batch_id, JobRow.state.in_(wanted))
                .order_by(JobRow.created_at, JobRow.id)
            )
            return list(rows)

    def _row(self, session: Session, job_id: str) -> JobRow:
        row = session.get(JobRow, job_id)
        if row is None:
            raise JobNotFound(f"no job {job_id}")
        return row
