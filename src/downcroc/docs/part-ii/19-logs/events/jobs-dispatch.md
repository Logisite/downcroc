---
title: Dispatch, job, and batch log events
commands: []
flags: []
concepts: [job, batch]
screens: []
---

# Dispatch, job, and batch log events

Events around the dispatch/send cycle, job leasing and retries, and batch completion. Primary emitters: `src/downcroc/core/dispatch/service.py`, `src/downcroc/core/holds.py` (hold actions on jobs/batches).

## Dispatch cycle

- `job.leased` (**debug**) — a job was claimed/leased for sending to an account.
  - `job`: job id.
  - `account`: account id the job is leased to.

- `dispatch.failed` (**debug**) — one or more sends in a dispatch cycle ended in failure.
  - `count`: number of failed results in the cycle.

- `dispatch.error` (**debug**, **warning**, or **error** depending on case) — an error while dispatching/sending a job or within the cycle. Emitted for domain errors (level chosen by error kind), for per-job exceptions (a job failure must not kill the cycle), and for unexpected cycle errors.
  - Common fields (as applicable): `job`, `account`, `code`, `error` (exception/type name), `detail` (truncated message), `traceback` (truncated). Field set varies by path.

- `gmail.thread_retry` (**warning**) — a Gmail API send was rejected with 404 for the supplied `threadId` (the recorded thread does not exist in the sending mailbox), so the send is retried once without it. The wire message still carries `In-Reply-To`/`References` headers.
  - `job`: job id.
  - `account`: account id.
  - `binding`: transport binding id.
  - `thread_id`: the discarded thread id.
  - `code`: the original failure code.

- `dispatch.allowance_spent` (**warning**) — an account had due work but no remaining daily allowance for the day (logged once per account/day while the condition holds).
  - `account`: account id.
  - `day`: the quota day.
  - `limit`: daily allowance limit.
  - `due`: number of due jobs observed.

- `dispatch.idle` (**debug**, or **warning** when work is due but nothing was picked) — the dispatcher is idle. The warning form carries `reason` (`window`, `allowance`, `spacing`, `seat_waiting`, or `nothing due`) plus counts (`due_accounts`, `auto_jobs`, `blocked_window`, `blocked_allowance`, `blocked_spacing`) so a stalled cycle is diagnosable from logs alone.
  - `reason`: why it is idle (e.g. `paused`).

- `dispatch.spacing` (**debug**) — the dispatcher applied spacing/delay between sends.
  - `delay_ms`: spacing delay in milliseconds.

- `dispatch.send_start` (**debug**, when emitted) — a send attempt is starting for a job/account (see the record for fields such as `job`, `account`, `kinds`).

- `outbound.unlock` (**debug**) — outbound processing checked/unlocked vault access for a job before delivery.
  - `job`: job id.

- `outbound.account` (**debug**) — outbound processing resolved the sending account for a job.
  - `job`: job id.

## Retries and completion

- `job.retry` (**info**) — a job is scheduled for another attempt after a retryable outcome and attempts remain below the limit.
  - `job`: job id.
  - `attempt`: attempt count at the time of scheduling.
  - `in_s`: backoff delay in seconds before the next attempt.
  - `code`: error/retry code.

- `batch.approved` (**info**) — a batch was approved to proceed with sending.
  - `batch`: batch id.
  - `sample`: whether approval was in sample/single mode (as applicable).

- `batch.released` (**info**) — held jobs of one account in a batch were released to queued (account-gated follow-up release).
  - `batch`: batch id.
  - `account`: account id.
  - `released`: jobs moved to queued.
  - `held_after`: jobs still awaiting approval/release in the batch.

- `batch.release_partial` (**warning**) — an account release skipped listed accounts that still cannot send.
  - `batch`: batch id.
  - `refused`: comma-separated `address: reason` entries.

- `batch.cancelled` (**info**) — a batch was cancelled.
  - `batch`: batch id.
  - `sent_so_far`: number of jobs already sent.

- `batch.done` (**info**) — a batch in the `sending` state finished with no remaining active jobs (`awaiting_approval`, `queued`, `sending`, `retry_wait`).
  - `batch`: batch id.
  - `sent`: number of sent jobs.
  - `failed`: number of failed jobs.

- `batch.completed` (**published event**) — emitted alongside batch completion.
  - `batch_id`: batch id.
  - `sent`: number of sent jobs.
  - `failed`: number of failed jobs.

- `job.cancelled` (**info**) — a job was cancelled.
  - `job`: job id.
  - `batch`: batch id.

- `job.cancelled` (**info**) — a job was cancelled.
  - `job`: job id.
  - `batch`: batch id.

## Job and batch hold actions

State changes from hold controls emit their own records (primary emitter: `src/downcroc/core/holds.py`):

- `job.paused` (**info**, log; also published) — a job was paused. Key fields: `job`, `batch`, and `reason` (on the published event/where emitted).
- `job.resumed` (**info**, log; also published) — a job was resumed. Key fields: `job`, `batch`, `reason` (as applicable).
- `batch.paused` (**info**, log; also published) — a batch was paused. Key fields: `batch`, `reason`, and held-job counts/impact as emitted.
- `batch.resumed` (**info**, log; also published) — a batch was resumed. Key fields: `batch`, `reason`, held-job counts as emitted.

(See [service-holds.md](service-holds.md) for service/account-level holds and capacity events; see [failures.md](failures.md) for terminal failures and retry-from-failure actions.)

## Batch creation and routing

- `batch.created` (**info**, log; also published) — a batch was created from an input/campaign.
  - `batch`: batch id.
  - `source`: source path (log).
  - `jobs`: number of jobs created.
  - `followups`: number of follow-up steps.
  - Published fields may include `batch_id`, `jobs`, `source_kind`, `state`.

- `batch.reused` (**info**, when emitted) — an existing batch was reused (e.g. retrying a submit with the same key).
  - Batch/id and context fields as emitted.

- `batch.duplicate_warning` (**info/warning**, when emitted) — duplicate recipients/overlap was detected for a batch/input.
  - Fields as emitted (counts/recipients/context).

- `batch.reassigned` (**info**, when emitted) — jobs in a batch were reassigned.
  - Batch/target/count fields as emitted.

- `batch.deleted` (**info**, when emitted) — a batch was deleted.
  - Batch/id and count fields as emitted.

## Job send outcomes and transport results

- `job.send_start` (**debug**, when emitted) — a send attempt is starting.
  - `job`, `account`, and selected transport/kinds as emitted.

- `job.sent` (**info**) — a job was sent successfully (or delivery was confirmed/reconciled).
  - `job`, `account`, `batch`/message identifiers and provider/transport details as emitted.

- `job.sent_unconfirmed` (**info/warning**, when emitted) — a send completed but could not be fully confirmed.
  - `job`, `account`, `code`/reason and context as emitted.

- `job.reconciled` (**info**, when emitted) — an uncertain send was reconciled against provider state (e.g. Sent folder).
  - `job`, `account`, outcome/state as emitted. Backfill verdicts add `attempt`, `verdict` (`found`/`absent`), and `medium`; `found` settles the job to `sent`, `absent` returns it to `retry_wait`.

- `job.deleted` (**info**, log; also published) — a job was deleted.
  - `job` and `batch`/`id` as emitted.

- `job.blocked` (**info/warning**, when emitted) — a job could not proceed due to a blocking condition.
  - `job`, `account`, `code`/`reason` as emitted.

- `smtp.accepted` (**info**) — the SMTP transport accepted a message for delivery.
  - `account`, `job`, `binding`/transport identifiers and server response details as emitted.

- `smtp.rejected` (**warning/error**) — the SMTP transport rejected a message.
  - `account`, `job`, `code`/reason and server/transport detail as emitted.

- `smtp.uncertain` (**warning**, when emitted) — the SMTP outcome is uncertain (delivery could not be confirmed).
  - `account`, `job`, reason/detail as emitted.

- `smtp.session_open` (**debug/info**, when emitted) — an SMTP session was opened.
  - `account`/binding and connection details as emitted.

- `smtp.session_closed` (**debug/info**, when emitted) — an SMTP session was closed.
  - `account`/binding and reason/duration as emitted.

- `smtp.session_reused` (**debug**, when emitted) — an existing SMTP session was reused.
  - `account`/binding as emitted.

- `smtp.session_dropped` (**debug/warning**, when emitted) — a pooled SMTP session was dropped.
  - `account`/binding and reason as emitted.

## Follow-up threading

Follow-ups reference the parent's delivered `Message-ID` so recipients group them into
one conversation. The Gmail API replaces the self-minted id on delivery; these events
record when the real delivered id is learned and which id a follow-up anchored to.

- `followup.delivered_id_captured` (**info**) — the delivered id was read back at send time and stored on the job.
  - `job`: job id.
  - `account`: account id.
  - `minted`: the self-generated Message-ID from the outgoing wire.
  - `delivered`: the Message-ID actually stamped on the delivered message.
  - `source`: `smtp` (minted id kept) or `send_readback` (read from Gmail after an API send).

- `followup.delivered_id_recovered` (**info**) — a legacy API job's delivered id was recovered in the background or on demand and cached.
  - `job`, `account`, `minted`, `delivered` as above.
  - `source`: `opaque` (recovered from the send attempt's provider id) or `search` (Sent-folder search by minted id).

- `followup.delivered_id_failed` (**info**) — delivered-id recovery failed; the job keeps a NULL delivered id and a later pass retries.
  - `job`: job id.
  - `account`: account id (when known).
  - `minted`: the self-generated Message-ID.
  - `opaque_error`, `search_error`: error classes from the two recovery paths, when attempted.
  - `detail`: reason when no credentials or no account were available.

- `followup.stop_check` (**info**) — one batched pass over pending follow-ups cancelling those whose parent batch was cancelled or whose thread was replied to, bounced, or suppressed. Runs on the follow-ups cadence (`followups.check_s`), not per dispatch tick.
  - `jobs`: pending follow-up jobs examined.
  - `cancelled`: jobs cancelled by this pass.
  - `duration_ms`: pass duration.

- `followup.send_account_unknown` (**warning**) — a `send_accounts` entry named no existing account when a step was planned, so that entry was dropped from the effective list.
  - `account`: the unknown id or address as written.

- `thread.linked` (**info**) — a follow-up was threaded onto a parent job. In addition to the usual fields, it now carries:
  - `reference_source`: `delivered` (anchored to the parent's delivered id) or `minted_fallback` (no delivered id available; the self-generated id was used).
  - `in_reply_to`, `references_head`, `references_count`: the headers built for the follow-up.

## See also

- [../logs.md](../logs.md) — reading and understanding the log
- [failures.md](failures.md) — job failures and retry/forget/reconcile
- [../../09-job/job.md](../../09-job/job.md) — inspect jobs
- [../../08-batch/inspect.md](../../08-batch/inspect.md) — inspect batches
- [../../part-iii/30-pipeline.md](../../part-iii/30-pipeline.md) — how work moves through the system
- [../../part-iii/33-states.md](../../part-iii/33-states.md) — job and batch states


- `batch.test_send` (**info**) — a rendered batch row was sent as a test send.
  - `batch`: batch id.
  - `key`: key when selected.
  - `row`: row when selected.
  - `recipient`: override recipient.
  - `outcome`: resulting job state.
