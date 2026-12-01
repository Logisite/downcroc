from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(newurl, code, msg, headers, fp)


class Browser:
    """Small urllib client that can hold a cookie and never follows redirects."""

    def __init__(self, base_url: str, token: str | None = None) -> None:
        self.base_url = base_url
        self.token = token
        self.cookie: str | None = None
        self._opener = urllib.request.build_opener(
            _NoRedirect(),
            urllib.request.ProxyHandler({}),
        )

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        csrf: str | None = None,
        bearer: bool = False,
    ) -> tuple[int, Any, dict[str, str]]:
        payload = None if body is None else json.dumps(body).encode()
        merged = dict(headers or {})
        if payload is not None:
            merged.setdefault("Content-Type", "application/json")
        if self.cookie:
            merged.setdefault("Cookie", self.cookie)
        if csrf:
            merged["X-CSRF"] = csrf
        if bearer and self.token:
            merged["Authorization"] = f"Bearer {self.token}"
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        payload = None if body is None else json.dumps(body).encode()
        merged = dict(headers or {})
        if payload is not None:
            merged.setdefault("Content-Type", "application/json")
        if self.cookie:
            merged.setdefault("Cookie", self.cookie)
        if csrf:
            merged["X-CSRF"] = csrf
        if bearer and self.token:
            merged["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(
            url,
            data=payload,
            method=method,
            headers=merged,
        )
        try:
            response = self._opener.open(request, timeout=60)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read()
        try:
            parsed: Any = json.loads(raw.decode()) if raw else None
        except json.JSONDecodeError, UnicodeDecodeError:
            parsed = raw.decode(errors="replace")
        return (
            response.status,
            parsed,
            {key.lower(): value for key, value in response.headers.items()},
        )

    def store_cookie(self, headers: dict[str, str]) -> None:
        for value in headers.get("set-cookie", "").split("set-cookie: "):
            first = value.split(";", 1)[0].strip()
            if first.startswith("downcroc_web="):
                self.cookie = first
                return


def write_bundle(root: Any, *, index: str = "<html>web shell</html>") -> Any:
    assets = root / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (root / "index.html").write_text(index)
    (assets / "app.js").write_text("// bundle\n")
    return root
