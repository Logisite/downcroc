from __future__ import annotations

from downcroc.domain.errors_base import DomainError


class UploadRejected(DomainError):
    code = "upload_rejected"
    status = 422


class UploadNotFound(DomainError):
    code = "upload_not_found"
    status = 404
