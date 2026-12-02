from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile

from downcroc.uploads.service import UploadsService

router = APIRouter(prefix="/api/uploads", tags=["uploads"])


def _service(request: Request) -> UploadsService:
    return request.app.state.services.uploads


@router.post("", status_code=201)
async def create_upload(
    request: Request,
    purpose: Annotated[str, Form()],
    files: Annotated[list[UploadFile], File(alias="files[]")],
    root: Annotated[str, Form()] = "upload",
) -> dict[str, object]:
    service = _service(request)
    record = await service.stage(purpose, root, list(files))
    return record.out()


@router.delete("/{upload_id}")
def delete_upload(upload_id: str, request: Request) -> dict[str, object]:
    service = _service(request)
    service.discard(upload_id, reason="client")
    return {"upload_id": upload_id, "discarded": True}
