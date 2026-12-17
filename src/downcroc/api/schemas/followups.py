from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from downcroc.api.schemas.actions import ActionsMixin, Envelope
from downcroc.core.followups.status import StatusReport, StepStatus


class FollowUpDeclareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str | None = Field(default=None, max_length=4096)
    upload_id: str | None = Field(default=None, max_length=128)
    kind: Literal["shared", "payload"] | None = None
    version: int | None = Field(default=None, ge=1)
    dry_run: bool = False
    send_accounts: list[str] = []


class FollowUpStepOut(BaseModel):
    step: str
    kind: str
    state: str
    after_days: int
    when: str
    require_approval: bool
    version: int | None
    child_batch_id: str | None
    counts: dict[str, int]
    detail: str | None = None
    next_due_at: str | None = None
    send_accounts: list[str] = []
    held: int = 0

    @classmethod
    def of(cls, row: StepStatus) -> FollowUpStepOut:
        return cls(
            step=row.step,
            kind=row.kind,
            state=row.state,
            after_days=row.after_days,
            when=row.when,
            require_approval=row.require_approval,
            version=row.version,
            child_batch_id=row.child_batch_id,
            counts=row.counts,
            detail=row.detail,
            next_due_at=getattr(row, "next_due_at", None),
            send_accounts=list(getattr(row, "send_accounts", ()) or ()),
            held=int(getattr(row, "held", 0) or 0),
        )


class FollowUpStatusOut(ActionsMixin):
    batch_id: str
    steps: list[FollowUpStepOut]
    dry_run: bool = False
    changed: bool = False

    @classmethod
    def of(
        cls,
        report: StatusReport,
        *,
        envelope: Envelope | None = None,
    ) -> FollowUpStatusOut:
        extra = envelope.as_kwargs() if envelope is not None else {}
        return cls(
            batch_id=report.batch_id,
            steps=[FollowUpStepOut.of(row) for row in report.steps],
            dry_run=report.dry_run,
            changed=report.changed,
            **extra,
        )


class FollowUpOutlookItemOut(BaseModel):
    batch_id: str
    batch_name: str
    step: str
    state: str
    kind: str
    after_days: int
    when: str
    version: int | None = None
    child_batch_id: str | None = None
    counts: dict[str, int]
    next_due_at: str | None = None
    last_sent_at: str | None = None


class FollowUpOutlookOut(ActionsMixin):
    items: list[FollowUpOutlookItemOut]
