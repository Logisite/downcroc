from __future__ import annotations

import json
import time

from downcroc.core.followups.planner import Context, Planner
from downcroc.domain.batches import Batch, BatchState
from downcroc.domain.jobs import Job, JobState
from downcroc.runtime.logging.setup import EventLogger
from downcroc.store.repositories.batches import BatchRepo
from downcroc.store.repositories.jobs import JobRepo

ROOTS_PER_CONTEXT = 200

ACTIVE = frozenset(
    {
        JobState.AWAITING_APPROVAL.value,
        JobState.QUEUED.value,
        JobState.SENDING.value,
        JobState.RETRY_WAIT.value,
    }
)


class FollowUpStopper:
    def __init__(
        self,
        batches: BatchRepo,
        jobs: JobRepo,
        planner: Planner,
        log: EventLogger,
    ) -> None:
        self._batches = batches
        self._jobs = jobs
        self._planner = planner
        self._log = log
        self._skipped: set[tuple[str, str, str]] = set()

    def cancel_stopped(self) -> None:
        """Cancel pending follow-ups whose thread stopped them.

        One planner context serves a chunk of thread roots instead of one
        context per job, so a pass over hundreds of pending follow-ups stays
        a handful of queries. Runs on the follow-ups cadence, not per
        dispatch tick.
        """
        started = time.monotonic()
        pending = self._jobs.pending_followups(limit=5000)
        cancelled = 0
        batches: dict[str, Batch] = {}
        options: dict[str, dict[str, object]] = {}
        for chunk in _chunks(pending, ROOTS_PER_CONTEXT):
            cancelled += self._cancel_chunk(chunk, batches, options)
        self._log.info(
            "followup.stop_check",
            jobs=len(pending),
            cancelled=cancelled,
            duration_ms=round((time.monotonic() - started) * 1000),
        )

    def _cancel_chunk(
        self,
        pending: list[Job],
        batches: dict[str, Batch],
        options: dict[str, dict[str, object]],
    ) -> int:
        roots = _roots(pending)
        root_jobs = _root_jobs(self._jobs.thread_jobs_many(roots), roots)
        present = [root_jobs[root] for root in roots if root in root_jobs]
        context = self._planner.context(present) if present else None
        cancelled = 0
        for job in pending:
            reason = self._reason(job, batches, options, root_jobs, context)
            if reason is None:
                continue
            changed = self._jobs.transition_one(
                job.id,
                from_state=job.state,
                to_state=JobState.CANCELLED,
            )
            if changed is None:
                continue
            cancelled += 1
            self._log_skip(
                job.thread_root_job_id or job.id,
                job.step_key or "",
                reason,
            )
            self._finish_batch(job.batch_id)
        return cancelled

    def _reason(
        self,
        job: Job,
        batches: dict[str, Batch],
        options: dict[str, dict[str, object]],
        root_jobs: dict[str, Job],
        context: Context | None,
    ) -> str | None:
        batch = _batch(batches, self._batches, job.batch_id)
        if batch.parent_batch_id is None or job.thread_root_job_id is None:
            return None
        parent = _batch(batches, self._batches, batch.parent_batch_id)
        if parent.state is BatchState.CANCELLED:
            return "batch_cancelled"
        root = root_jobs.get(job.thread_root_job_id)
        if root is None or context is None:
            return None
        signals = context.signals(root.id)
        wanted = options.get(parent.id)
        if wanted is None:
            wanted = _options(parent)
            options[parent.id] = wanted
        if "reply" in wanted["stop_on"] and signals.reply:
            return "replied"
        if "bounce" in wanted["stop_on"] and signals.bounce:
            return "bounced"
        if wanted["suppress_replies"] and root.recipient in context.suppressed(
            root.account_id
        ):
            return "suppressed"
        return None

    def _finish_batch(self, batch_id: str) -> None:
        batch = self._batches.get(batch_id)
        if batch.state is not BatchState.SENDING and (
            batch.state is not BatchState.AWAITING_APPROVAL
        ):
            return
        counts = self._jobs.counts(batch_id)
        if ACTIVE & set(counts):
            return
        if counts.get(JobState.SENT.value, 0) > 0:
            state = BatchState.DONE
        else:
            state = BatchState.CANCELLED
        self._batches.set_state(batch_id, state)

    def _log_skip(self, job_id: str, step: str, reason: str) -> None:
        key = (job_id, step, reason)
        if key in self._skipped:
            return
        self._skipped.add(key)
        self._log.info(
            "followup.skipped",
            job=job_id,
            step=step,
            reason=reason,
        )


def _chunks(jobs: list[Job], size: int) -> list[list[Job]]:
    return [jobs[start : start + size] for start in range(0, len(jobs), size)]


def _roots(pending: list[Job]) -> list[str]:
    seen: dict[str, None] = {}
    for job in pending:
        if job.thread_root_job_id:
            seen.setdefault(job.thread_root_job_id, None)
    return list(seen)


def _root_jobs(chains: dict[str, list[Job]], roots: list[str]) -> dict[str, Job]:
    found: dict[str, Job] = {}
    for root in roots:
        for job in chains.get(root, []):
            if job.id == root:
                found[root] = job
                break
    return found


def _batch(cache: dict[str, Batch], repo: BatchRepo, batch_id: str) -> Batch:
    batch = cache.get(batch_id)
    if batch is None:
        batch = repo.get(batch_id)
        cache[batch_id] = batch
    return batch


def _options(parent: Batch) -> dict[str, object]:
    try:
        raw = json.loads(parent.options_json or "{}")
    except json.JSONDecodeError:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "stop_on": raw.get("stop_on", ["reply", "bounce"]),
        "suppress_replies": raw.get("suppress_replies", True),
    }
