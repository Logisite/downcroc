from __future__ import annotations

from downcroc.domain.errors_base import DomainError


class IdempotencyConflict(DomainError):
    code = "idempotency_conflict"
    status = 409


class MailSuppressed(DomainError):
    code = "suppressed"
    status = 422


class MailRejected(DomainError):
    code = "mail_rejected"
    status = 422


class QuotaExhausted(DomainError):
    code = "quota_exhausted"
    status = 409


class WindowClosed(DomainError):
    code = "window_closed"
    status = 409


class HoldActive(DomainError):
    code = "hold_active"
    status = 409
