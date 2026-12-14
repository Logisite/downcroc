from __future__ import annotations

import asyncio

from downcroc.core.events import EventBus
from downcroc.core.oauth_clients import OAuthClientService
from downcroc.core.outbound.attempts import AttemptRecorder
from downcroc.core.outbound.result import AttemptResult
from downcroc.core.transports import TransportService
from downcroc.domain.accounts import Account
from downcroc.domain.errors import OAuthClientNotFound
from downcroc.domain.jobs import Job
from downcroc.domain.providers import ProviderSpec
from downcroc.domain.transports import AccountTransport
from downcroc.mail.gmail import api as gmail_api
from downcroc.mail.smtp.sender import SmtpCredentials
from downcroc.runtime.config.schema import OutboundSettings
from downcroc.runtime.logging.setup import EventLogger
from downcroc.store.repositories.jobs import JobRepo
from downcroc.store.repositories.send_attempts import SendAttemptRepo


class GmailDelivery:
    """Runs one Gmail API attempt through one binding."""

    def __init__(
        self,
        transports: TransportService,
        recorder: AttemptRecorder,
        clients: OAuthClientService,
        bus: EventBus,
        log: EventLogger,
        settings: OutboundSettings,
        attempts: SendAttemptRepo,
        jobs: JobRepo,
    ) -> None:
        self._transports = transports
        self._recorder = recorder
        self._clients = clients
        self._bus = bus
        self._log = log
        self._settings = settings
        self._attempts = attempts
        self._jobs = jobs

    async def attempt(
        self,
        job: Job,
        account: Account,
        spec: ProviderSpec,
        binding: AccountTransport,
        credentials: SmtpCredentials,
        wire: bytes,
        started_at: str,
        attempt_id: str,
    ) -> AttemptResult:
        self._bus.publish(
            "transport.selected",
            {
                "job": job.id,
                "account": account.id,
                "binding": binding.id,
                "transport": binding.kind.value,
                "reason": "priority",
            },
        )
        project_id = self._project_id(binding)
        thread_id = self._resolve_thread_id(job, account)

        async def call(with_thread: str | None) -> gmail_api.GmailSendResult:
            return await asyncio.to_thread(
                gmail_api.send,
                spec,
                account,
                credentials.access_token or "",
                wire,
                timeout_s=self._settings.api_timeout_s,
                project_id=project_id,
                thread_id=with_thread,
                address_family=self._settings.address_family,
            )

        try:
            result = await call(thread_id)
        except gmail_api.GmailApiFailure as error:
            if error.status != 404 or thread_id is None:
                return self._failed(
                    job,
                    account,
                    binding,
                    started_at,
                    attempt_id,
                    error,
                    project_id,
                    thread_id=thread_id,
                )
            # The recorded thread does not exist in this mailbox (deleted, or
            # recorded under another account). The wire still carries correct
            # In-Reply-To/References headers, so retry once without threadId
            # instead of failing the job permanently.
            self._log.warning(
                "gmail.thread_retry",
                job=job.id,
                account=account.id,
                binding=binding.id,
                thread_id=thread_id,
                code=error.code,
            )
            try:
                result = await call(None)
            except gmail_api.GmailApiFailure as retry_error:
                return self._failed(
                    job,
                    account,
                    binding,
                    started_at,
                    attempt_id,
                    retry_error,
                    project_id,
                    thread_id=None,
                )
        self._recorder.record(
            job,
            account,
            binding,
            binding.kind.value,
            started_at,
            attempt_id=attempt_id,
            outcome="sent",
            accepted=True,
            provider_message_id=result.provider_message_id,
            provider_thread_id=result.provider_thread_id,
        )
        self._transports.mark_success(binding)
        self._bus.publish(
            "transport.sent",
            {
                "job": job.id,
                "account": account.id,
                "binding": binding.id,
                "transport": binding.kind.value,
                "provider_message_id": result.provider_message_id,
                "provider_thread_id": result.provider_thread_id,
            },
        )
        self._bus.publish(
            "gmail.accepted",
            {
                "account": account.id,
                "binding": binding.id,
                "provider_message_id": result.provider_message_id,
                "provider_thread_id": result.provider_thread_id,
            },
        )
        self._log.info(
            "gmail.accepted",
            job=job.id,
            account=account.id,
            binding=binding.id,
            transport=binding.kind.value,
            provider_message_id=result.provider_message_id,
            provider_thread_id=result.provider_thread_id,
            duration_ms=result.accepted_ms,
        )
        return AttemptResult.sent(result.provider_message_id, result.provider_thread_id)

    def _failed(
        self,
        job: Job,
        account: Account,
        binding: AccountTransport,
        started_at: str,
        attempt_id: str,
        error: gmail_api.GmailApiFailure,
        project_id: str | None,
        thread_id: str | None = None,
    ) -> AttemptResult:
        if error.uncertain:
            return self._uncertain(job, account, binding, started_at, attempt_id, error)
        deferred = error.transient or error.quota
        outcome = "deferred" if deferred else "failed"
        self._recorder.record(
            job,
            account,
            binding,
            binding.kind.value,
            started_at,
            attempt_id=attempt_id,
            outcome=outcome,
            accepted=False,
            code=error.code,
            message=error.message,
        )
        self._transports.mark_failure(
            binding,
            code=error.code,
            message=error.message,
            transient=error.transient,
            auth=error.auth,
            quota=error.quota,
            policy=error.code == "gmail_api_forbidden",
            retry_after_s=error.retry_after_s,
        )
        self._bus.publish(
            "transport.failed",
            {
                "job": job.id,
                "account": account.id,
                "binding": binding.id,
                "transport": binding.kind.value,
                "error_code": error.code,
                "accepted": False,
            },
        )
        if error.code == "gmail_api_disabled":
            self._bus.publish(
                "gmail.api_disabled",
                {
                    "account": account.id,
                    "binding": binding.id,
                    "project_id": error.project_id or project_id,
                },
            )
            self._transports.update(account.id, binding.id, enabled=False)
        self._log.warning(
            "gmail.rejected",
            job=job.id,
            account=account.id,
            binding=binding.id,
            code=error.code,
            quota=error.quota,
            retryable=deferred,
            retry_after_s=error.retry_after_s,
            thread_id=thread_id,
            detail=error.message[:500],
            project_id=error.project_id or project_id,
        )
        if deferred:
            return AttemptResult.deferred(
                error.code, error.message, error.retry_after_s
            )
        return AttemptResult.failed(error.code, error.message, auth=error.auth)

    def _uncertain(
        self,
        job: Job,
        account: Account,
        binding: AccountTransport,
        started_at: str,
        attempt_id: str,
        error: gmail_api.GmailApiFailure,
    ) -> AttemptResult:
        self._recorder.record(
            job,
            account,
            binding,
            binding.kind.value,
            started_at,
            attempt_id=attempt_id,
            outcome="uncertain",
            accepted=None,
            code=error.code,
            message=error.message,
        )
        self._transports.mark_failure(
            binding,
            code=error.code,
            message=error.message,
            transient=False,
        )
        self._bus.publish(
            "transport.uncertain",
            {
                "job": job.id,
                "account": account.id,
                "binding": binding.id,
                "transport": binding.kind.value,
                "error_code": error.code,
            },
        )
        self._log.warning(
            "gmail.uncertain",
            job=job.id,
            account=account.id,
            binding=binding.id,
            code=error.code,
        )
        return AttemptResult.uncertain(error.code, error.message)

    def _project_id(self, binding: AccountTransport) -> str | None:
        if binding.oauth_client_id is None:
            return None
        try:
            return self._clients.get(binding.oauth_client_id).project_id
        except OAuthClientNotFound:
            return None

    def _resolve_thread_id(self, job: Job, account: Account) -> str | None:
        candidates: list[str] = []
        if job.parent_job_id:
            candidates.append(job.parent_job_id)
        if job.thread_root_job_id and job.thread_root_job_id not in candidates:
            candidates.append(job.thread_root_job_id)
        for job_id in candidates:
            # Gmail thread IDs are per-mailbox. A thread recorded under a
            # different account does not exist in this mailbox, and sending
            # with it earns a 404, so never fall back to an unscoped lookup.
            thread_id = self._attempts.provider_thread_id_for_job(
                job_id, account_id=account.id
            )
            if thread_id:
                return thread_id
        return None
