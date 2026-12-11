from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from downcroc.domain.jobs import Job, JobState, SenderPolicy
from downcroc.store.db.models.jobs import JobArchiveRow


def archive_jobs(session: Session, jobs: list[Job], *, archived_at: str) -> int:
    """Keep the threading ids of jobs that are about to be deleted."""
    if not jobs:
        return 0
    rows = [
        {
            "job_id": job.id,
            "batch_id": job.batch_id,
            "account_id": job.account_id,
            "thread_root_job_id": job.thread_root_job_id or job.id,
            "parent_job_id": job.parent_job_id,
            "step_key": job.step_key,
            "recipient": job.recipient,
            "recipient_name": job.recipient_name,
            "vars_json": job.vars_json,
            "subject": job.subject,
            "source_kind": job.source_kind,
            "source_key": job.source_key,
            "source_index": job.source_index,
            "message_id": job.message_id,
            "delivered_message_id": job.delivered_message_id,
            "state": job.state.value,
            "sent_at": job.sent_at,
            "created_at": job.created_at,
            "archived_at": archived_at,
        }
        for job in jobs
    ]
    statement = sqlite_insert(JobArchiveRow).values(rows)
    statement = statement.on_conflict_do_nothing(index_elements=["job_id"])
    session.execute(statement)
    return len(rows)


def archived_job(row: JobArchiveRow) -> Job:
    """Rebuild the planning fields of a pruned job."""
    stamp = row.created_at
    return Job(
        id=row.job_id,
        batch_id=row.batch_id,
        account_id=row.account_id,
        sender_policy=SenderPolicy.PINNED,
        recipient=row.recipient,
        recipient_name=row.recipient_name,
        source_kind=row.source_kind,
        source_key=row.source_key,
        source_index=row.source_index,
        step_key=row.step_key,
        parent_job_id=row.parent_job_id,
        thread_root_job_id=row.thread_root_job_id,
        vars_json=row.vars_json,
        subject=row.subject,
        body_ref="",
        state=JobState(row.state),
        attempts=0,
        next_attempt_at=None,
        lease_owner=None,
        lease_expires_at=None,
        message_id=row.message_id,
        last_error_code=None,
        last_error_message=None,
        retryable=None,
        created_at=stamp,
        updated_at=stamp,
        sent_at=row.sent_at,
        delivered_message_id=row.delivered_message_id,
    )


def archived_thread_jobs(session: Session, root_ids: list[str]) -> dict[str, list[Job]]:
    if not root_ids:
        return {}
    rows = session.scalars(
        select(JobArchiveRow)
        .where(JobArchiveRow.thread_root_job_id.in_(root_ids))
        .order_by(JobArchiveRow.created_at, JobArchiveRow.job_id)
    )
    grouped: dict[str, list[Job]] = {}
    for row in rows:
        grouped.setdefault(row.thread_root_job_id, []).append(archived_job(row))
    return grouped


_SENT = (JobState.SENT.value, JobState.SENT_UNCONFIRMED.value)


def archived_initial_jobs(session: Session, batch_id: str, limit: int) -> list[Job]:
    """Pruned root jobs of a batch, oldest first, for follow-up planning."""
    rows = session.scalars(
        select(JobArchiveRow)
        .where(
            JobArchiveRow.batch_id == batch_id,
            JobArchiveRow.step_key.is_(None),
            JobArchiveRow.state.in_(_SENT),
        )
        .order_by(JobArchiveRow.created_at, JobArchiveRow.job_id)
        .limit(limit)
    )
    return [archived_job(row) for row in rows]


def archived_job_by_id(session: Session, job_id: str) -> Job | None:
    row = session.get(JobArchiveRow, job_id)
    return archived_job(row) if row is not None else None
