from __future__ import annotations

from fastapi import APIRouter, Query, Request

from downcroc.api.schemas.logs import LogQueryOut
from downcroc.cli.logs_addresses import AddressBook
from downcroc.domain.errors import DomainError
from downcroc.logs.reader import parse_since, read_logs

router = APIRouter(prefix="/api/logs", tags=["logs"])


@router.get("", response_model=LogQueryOut)
def query_logs(
    request: Request,
    event: str | None = None,
    level: str | None = None,
    account: str | None = None,
    batch: str | None = None,
    job: str | None = None,
    since: str | None = None,
    limit: int = Query(default=100, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    order: str = "oldest",
    extension: str | None = None,
    addresses: bool = False,
) -> LogQueryOut:
    paths = request.app.state.paths
    try:
        cutoff = parse_since(since or "")
    except ValueError as error:
        raise DomainError("invalid since") from error
    found = read_logs(
        paths.log_file,
        event=event,
        level=level,
        account=account,
        batch=batch,
        job=job,
        since=cutoff,
        extension=extension,
    )
    if order == "newest":
        found.reverse()
    total = len(found)
    page = found[offset : offset + limit]
    if addresses:
        book = AddressBook(paths)
        book.refresh()
        page = [book.apply(entry, json_mode=True) for entry in page]
    request.app.state.log.info(
        "logs.queries",
        filters={"event": event, "level": level, "extension": extension},
        returned=len(page),
        total=total,
    )
    return LogQueryOut(items=page, total=total)
