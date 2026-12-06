from __future__ import annotations

import os
from pathlib import Path

from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from downcroc.web.security import apply

RESERVED_ROOTS = ("api", "login", "oauth", "docs", "redoc", "openapi.json")

_MISSING_PAGE = (
    "<!doctype html><html><head><title>downcroc web bundle missing</title></head>"
    "<body><h1>downcroc web bundle missing</h1>"
    "<p>The browser client bundle is not installed.</p>"
    "<p>Build the bundle in <code>web/</code> and restart the daemon, or point "
    "<code>DOWNCROC_WEB_DIST</code> at the build output.</p>"
    "<p>The CLI and the API keep working.</p></body></html>"
)


def bundle_root() -> Path | None:
    override = os.environ.get("DOWNCROC_WEB_DIST")
    candidates = [Path(override)] if override else [packaged_dist()]
    for candidate in candidates:
        if candidate is not None and (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


def packaged_dist() -> Path:
    return Path(__file__).resolve().parent / "dist"


def web_response(dist: Path | None, full_path: str) -> Response:
    rel = (full_path or "").strip("/")
    if rel.split("/", 1)[0] in RESERVED_ROOTS:
        return apply(
            JSONResponse(
                {"error": "not_found", "message": "no such endpoint", "status": 404},
                status_code=404,
                headers={"X-Downcroc-Error": "not_found"},
            )
        )
    if dist is None:
        return apply(HTMLResponse(_MISSING_PAGE, status_code=200))
    if not rel:
        return apply(_shell(dist))
    candidate = (dist / rel).resolve()
    if candidate.is_file() and candidate.is_relative_to(dist):
        response: Response = FileResponse(candidate)
        if rel.startswith("assets/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-store"
        return apply(response)
    if rel.startswith("assets/"):
        return apply(
            JSONResponse(
                {"error": "not_found", "message": "no such asset", "status": 404},
                status_code=404,
                headers={"X-Downcroc-Error": "not_found"},
            )
        )
    return apply(_shell(dist))


def _shell(dist: Path) -> FileResponse:
    response = FileResponse(dist / "index.html", media_type="text/html")
    response.headers["Cache-Control"] = "no-store"
    return response
