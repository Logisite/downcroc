from __future__ import annotations

from downcroc.domain.errors_base import DomainError


class DraftNotFound(DomainError):
    code = "draft_not_found"
    status = 404
