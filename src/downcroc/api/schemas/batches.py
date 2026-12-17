from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from downcroc.api.schemas.actions import ActionsMixin, Envelope
from downcroc.core.batches import (
    BatchDetail,
    Preview,
    PreviewAttachments,
    PreviewFollowUp,
    PreviewMessage,
    PreviewRouting,
    Sample,
)
from downcroc.domain.batches import Batch

from .jobs import JobOut, ReassignSkipped


class BatchSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str | None = Field(default=None, max_length=4096)
    upload_id: str | None = Field(default=None, max_length=128)
    template: str | None = Field(default=None, max_length=64)
    account: str | None = Field(default=None, max_length=64)
    key: str | None = Field(default=None, min_length=1, max_length=128)
    client_request_id: str | None = Field(default=None, max_length=128)


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["one", "all", "accounts"]
    account_ids: list[str] = []


class FollowUpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=4096)
    template: str | None = Field(default=None, max_length=64)
    step: str = Field(min_length=1, max_length=64)
    require_approval: bool = False
    send_accounts: list[str] = []


class TestSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str | None = Field(default=None, max_length=128)
    row: int | None = Field(default=None, ge=0)
    recipient: str = Field(min_length=3, max_length=320)


class BatchReassignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_account_id: str = Field(min_length=1, max_length=64)
    states: list[str] = Field(default_factory=list, max_length=16)
    include_failed: bool = False
    force: bool = False
    dry_run: bool = False
    confirm: bool = False


class BatchReassignOut(BaseModel):
    batch_id: str
    jobs: int
    skipped: list[ReassignSkipped]
    dry_run: bool


class BatchDeleteOut(BaseModel):
    batch_id: str
    jobs: int
    bytes: int = 0
    dry_run: bool = False


class FollowUpLastOut(BaseModel):
    step: str
    at: str


class FollowUpPendingStepOut(BaseModel):
    step: str
    waiting: int
    state: str


class FollowUpPendingOut(BaseModel):
    total: int
    steps: list[FollowUpPendingStepOut] = Field(default_factory=list)


class BatchFollowUpsOut(BaseModel):
    steps: list[str] = Field(default_factory=list)
    last: FollowUpLastOut | None = None
    pending: FollowUpPendingOut = Field(
        default_factory=lambda: FollowUpPendingOut(total=0, steps=[])
    )
    last_activity: str | None = None


class BatchOut(ActionsMixin):
    id: str
    kind: str
    parent_batch_id: str | None
    name: str
    source_kind: str
    source_ref: str
    source_hash: str
    schema_version: str | None
    campaign_key: str | None
    template_ref: str | None
    account_id: str | None
    approval: str
    routing: dict[str, object]
    options: dict[str, object]
    state: str
    counts: dict[str, int]
    created_at: str
    approved_at: str | None
    paused_at: str | None = None
    paused_reason: str | None = None
    eta: dict[str, object] | None = None
    followups: BatchFollowUpsOut | None = None
    client_request_id: str | None = None
    idempotent: bool = False

    @classmethod
    def of(
        cls,
        batch: Batch,
        counts: dict[str, int],
        eta: dict[str, object] | None = None,
        followups: dict[str, object] | None = None,
        *,
        envelope: Envelope | None = None,
        idempotent: bool = False,
    ) -> BatchOut:
        extra = envelope.as_kwargs() if envelope is not None else {}
        return cls(
            id=batch.id,
            kind=batch.kind.value,
            parent_batch_id=batch.parent_batch_id,
            name=batch.name,
            source_kind=batch.source_kind,
            source_ref=batch.source_ref,
            source_hash=batch.source_hash,
            schema_version=batch.schema_version,
            campaign_key=batch.campaign_key,
            template_ref=batch.template_ref,
            account_id=batch.account_id,
            approval=batch.approval,
            routing=json.loads(batch.routing_json or "{}"),
            options=json.loads(batch.options_json or "{}"),
            state=batch.state.value,
            counts=counts,
            created_at=batch.created_at,
            approved_at=batch.approved_at,
            paused_at=batch.paused_at,
            paused_reason=batch.paused_reason,
            eta=eta,
            followups=BatchFollowUpsOut(**followups) if followups is not None else None,
            client_request_id=batch.client_request_id,
            idempotent=idempotent,
            **extra,
        )


class SampleOut(BaseModel):
    job_id: str
    key: str
    row: int | None
    email: str
    name: str | None
    subject: str
    text: str
    html: str | None
    attachments: list[str]
    account_id: str | None

    @classmethod
    def of(cls, sample: Sample) -> SampleOut:
        return cls(
            job_id=sample.job_id,
            key=sample.key,
            row=sample.row,
            email=sample.email,
            name=sample.name,
            subject=sample.subject,
            text=sample.text,
            html=sample.html,
            attachments=list(sample.attachments),
            account_id=sample.account_id,
        )


class BatchDetailOut(BatchOut):
    samples: list[SampleOut]
    recipients: list[JobOut]
    ignored: list[str]
    warnings: list[str]
    reused: bool = False
    capacity: dict[str, object] | None = None

    @classmethod
    def from_detail(
        cls,
        detail: BatchDetail,
        eta: dict[str, object] | None = None,
        capacity: dict[str, object] | None = None,
        *,
        envelope: Envelope | None = None,
        include_recipients: bool = True,
        idempotent: bool = False,
    ) -> BatchDetailOut:
        base = BatchOut.of(
            detail.batch, detail.counts, eta, envelope=envelope, idempotent=idempotent
        )
        return cls(
            **base.model_dump(),
            samples=[SampleOut.of(sample) for sample in detail.samples],
            recipients=[JobOut.of(job) for job in detail.jobs]
            if include_recipients
            else [],
            ignored=list(detail.batch.ignored),
            warnings=list(detail.batch.warnings),
            reused=detail.reused,
            capacity=capacity,
        )


class SuppressionPreviewOut(BaseModel):
    address: str
    account_id: str
    reason: str


class PreviewMessageOut(BaseModel):
    key: str
    row: int | None
    email: str
    name: str | None
    subject: str
    text: str
    html: str | None
    attachments: list[str]
    account_id: str | None

    @classmethod
    def of(cls, message: PreviewMessage) -> PreviewMessageOut:
        return cls(
            key=message.key,
            row=message.row,
            email=message.email,
            name=message.name,
            subject=message.subject,
            text=message.text,
            html=message.html,
            attachments=list(message.attachments),
            account_id=message.account_id,
        )


class PreviewRoutingOut(BaseModel):
    mode: str
    account_id: str | None
    counts: dict[str, int]
    unresolved: bool

    @classmethod
    def of(cls, routing: PreviewRouting) -> PreviewRoutingOut:
        return cls(
            mode=routing.mode,
            account_id=routing.account_id,
            counts=dict(routing.counts),
            unresolved=routing.unresolved,
        )


class PreviewFollowUpOut(BaseModel):
    key: str
    after_days: int
    when: str
    require_approval: bool

    @classmethod
    def of(cls, step: PreviewFollowUp) -> PreviewFollowUpOut:
        return cls(
            key=step.key,
            after_days=step.after_days,
            when=step.when,
            require_approval=step.require_approval,
        )


class PreviewAttachmentsOut(BaseModel):
    count: int
    bytes: int

    @classmethod
    def of(cls, value: PreviewAttachments) -> PreviewAttachmentsOut:
        return cls(count=value.count, bytes=value.bytes)


class PreviewOverlapOut(BaseModel):
    count: int
    batches: list[str]


class PreviewOut(BaseModel):
    source_kind: str
    campaign_key: str
    campaign_name: str
    routing_mode: str
    messages: list[PreviewMessageOut]
    ignored: list[str]
    total: int
    valid: int
    sampled: int
    sample_limit: int
    warnings: list[str]
    routing: PreviewRoutingOut | None
    followups: list[PreviewFollowUpOut]
    duplicates: int
    overlap: PreviewOverlapOut | None = None
    attachments: PreviewAttachmentsOut | None
    capacity: dict[str, object] | None = None

    @classmethod
    def of(
        cls,
        preview: Preview,
        capacity: dict[str, object] | None = None,
    ) -> PreviewOut:
        return cls(
            source_kind=preview.source_kind,
            campaign_key=preview.campaign_key,
            campaign_name=preview.campaign_name,
            routing_mode=preview.routing_mode,
            messages=[PreviewMessageOut.of(message) for message in preview.messages],
            ignored=list(preview.ignored),
            total=preview.total,
            valid=preview.valid,
            sampled=preview.sampled,
            sample_limit=preview.sample_limit,
            warnings=list(preview.warnings),
            routing=(
                PreviewRoutingOut.of(preview.routing) if preview.routing else None
            ),
            followups=[PreviewFollowUpOut.of(step) for step in preview.followups],
            duplicates=preview.duplicates,
            overlap=(
                PreviewOverlapOut(
                    count=preview.overlap.count,
                    batches=list(preview.overlap.batches),
                )
                if preview.overlap
                else None
            ),
            attachments=(
                PreviewAttachmentsOut.of(preview.attachments)
                if preview.attachments
                else None
            ),
            capacity=capacity,
        )


class BatchRecipientsOut(BaseModel):
    items: list[JobOut]
    total: int
