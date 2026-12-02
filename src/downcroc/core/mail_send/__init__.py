from downcroc.core.mail_send.errors import (
    HoldActive,
    IdempotencyConflict,
    MailRejected,
    MailSuppressed,
    QuotaExhausted,
    WindowClosed,
)
from downcroc.core.mail_send.service import MailService

__all__ = [
    "HoldActive",
    "IdempotencyConflict",
    "MailRejected",
    "MailService",
    "MailSuppressed",
    "QuotaExhausted",
    "WindowClosed",
]
