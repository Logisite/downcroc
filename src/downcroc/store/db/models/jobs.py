from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from downcroc.store.db.models.base import Base


class JobRow(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_batch_state", "batch_id", "state"),
        Index("ix_jobs_batch_created", "batch_id", "created_at"),
        Index("ix_jobs_state_next", "state", "next_attempt_at"),
        Index("ix_jobs_account_created", "account_id", "created_at"),
        Index("ix_jobs_thread_root", "thread_root_job_id"),
        Index(
            "ix_jobs_paused",
            "paused_at",
            sqlite_where=text("paused_at IS NOT NULL"),
        ),
        Index(
            "ux_jobs_batch_source_key",
            "batch_id",
            "source_key",
            unique=True,
            sqlite_where=text("source_key IS NOT NULL"),
        ),
        Index(
            "ux_jobs_client_request_id",
            "client_request_id",
            unique=True,
            sqlite_where=text("client_request_id IS NOT NULL"),
        ),
        Index(
            "ux_jobs_parent_step",
            "parent_job_id",
            "step_key",
            unique=True,
            sqlite_where=text("step_key IS NOT NULL"),
        ),
        CheckConstraint(
            "(sender_policy = 'pinned' AND account_id IS NOT NULL) "
            "OR (sender_policy = 'auto' AND account_id IS NULL)",
            name="ck_jobs_sender_policy",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    batch_id: Mapped[str] = mapped_column(Text, nullable=False)
    account_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("accounts.id", ondelete="RESTRICT")
    )
    sender_policy: Mapped[str] = mapped_column(Text, nullable=False, default="pinned")
    recipient: Mapped[str] = mapped_column(Text, nullable=False)
    recipient_name: Mapped[str | None] = mapped_column(Text)
    source_kind: Mapped[str] = mapped_column(Text, nullable=False, default="manual")
    source_key: Mapped[str | None] = mapped_column(Text)
    source_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    step_key: Mapped[str | None] = mapped_column(Text)
    parent_job_id: Mapped[str | None] = mapped_column(Text)
    thread_root_job_id: Mapped[str | None] = mapped_column(Text)
    vars_json: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body_ref: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[str | None] = mapped_column(Text)
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[str | None] = mapped_column(Text)
    message_id: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    delivered_message_id: Mapped[str | None] = mapped_column(Text)
    last_error_code: Mapped[str | None] = mapped_column(Text)
    last_error_message: Mapped[str | None] = mapped_column(Text)
    retryable: Mapped[bool | None] = mapped_column(Boolean)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
    sent_at: Mapped[str | None] = mapped_column(Text)
    paused_at: Mapped[str | None] = mapped_column(Text)
    paused_reason: Mapped[str | None] = mapped_column(Text)
    client_request_id: Mapped[str | None] = mapped_column(Text)


class JobArchiveRow(Base):
    """Planning metadata kept after a job row is pruned.

    Follow-ups rebuild their ancestor chain from parent links and Message-IDs
    and render from the parent's recipient, variables, and subject, so those
    fields must outlive content retention. This row holds no message bodies.
    """

    __tablename__ = "job_thread_archive"
    __table_args__ = (Index("ix_job_thread_archive_root", "thread_root_job_id"),)

    job_id: Mapped[str] = mapped_column(Text, primary_key=True)
    batch_id: Mapped[str] = mapped_column(Text, nullable=False)
    account_id: Mapped[str | None] = mapped_column(Text)
    thread_root_job_id: Mapped[str] = mapped_column(Text, nullable=False)
    parent_job_id: Mapped[str | None] = mapped_column(Text)
    step_key: Mapped[str | None] = mapped_column(Text)
    recipient: Mapped[str] = mapped_column(Text, nullable=False)
    recipient_name: Mapped[str | None] = mapped_column(Text)
    vars_json: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    source_kind: Mapped[str] = mapped_column(Text, nullable=False)
    source_key: Mapped[str | None] = mapped_column(Text)
    source_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message_id: Mapped[str] = mapped_column(Text, nullable=False)
    delivered_message_id: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    sent_at: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    archived_at: Mapped[str] = mapped_column(Text, nullable=False)
