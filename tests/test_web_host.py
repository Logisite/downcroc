from __future__ import annotations

import urllib.request
from typing import Any

import pytest

from tests.conftest import Stack
from tests.harness.web import Browser, write_bundle

NO_REDIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _handoff(stack: Stack, browser: Browser) -> tuple[int, Any, dict[str, str]]:
    return browser.request(
        "POST",
        "/api/ui/handoff",
        bearer=True,
    )


def _login(browser: Browser, url: str) -> tuple[int, Any, dict[str, str]]:
    status, _body, headers = browser.request("GET", url)
    browser.store_cookie(headers)
    return status, _body, headers


def test_handoff_requires_bearer(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url)
    status, body, _headers = _handoff(stack, browser)
    assert status == 401
    assert body["error"] == "unauthorized"


def test_handoff_returns_login_url(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url, stack.api.token())
    status, body, _headers = _handoff(stack, browser)
    assert status == 200
    assert body["url"].startswith(f"{stack.daemon.base_url}/login?nonce=")
    assert body["expires_in"] > 0


def test_login_sets_cookie_and_redirects(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url, stack.api.token())
    _status, body, _headers = _handoff(stack, browser)
    status, _page, headers = _login(browser, str(body["url"]))
    assert status == 303
    set_cookie = headers.get("set-cookie", "")
    assert "downcroc_web=" in set_cookie
    assert "HttpOnly" in set_cookie or "httponly" in set_cookie
    assert "SameSite=strict" in set_cookie or "samesite=strict" in set_cookie
    assert browser.cookie is not None


def test_nonce_is_single_use(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url, stack.api.token())
    _status, body, _headers = _handoff(stack, browser)
    first_status, _page, _headers = _login(browser, str(body["url"]))
    assert first_status == 303
    second_status, page, _headers = browser.request("GET", str(body["url"]))
    assert second_status == 401
    assert "expired" in str(page) or "invalid" in str(page)


def test_session_endpoint_returns_csrf_and_state(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url, stack.api.token())
    _status, body, _headers = _handoff(stack, browser)
    _login(browser, str(body["url"]))
    status, session, _headers = browser.request("GET", "/api/ui/session")
    assert status == 200
    assert session["csrf"]
    assert session["version"]
    assert session["vault"]["state"] == "unlocked"
    assert session["setup"]["accounts"] >= 1
    assert isinstance(session["capabilities"]["extensions"], bool)


def test_cookie_read_and_csrf_write(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url, stack.api.token())
    _status, body, _headers = _handoff(stack, browser)
    _login(browser, str(body["url"]))
    _status, session, _headers = browser.request("GET", "/api/ui/session")
    csrf = str(session["csrf"])

    status, _body, _headers = browser.request("GET", "/api/status")
    assert status == 200

    status, payload, _headers = browser.request(
        "POST", "/api/service/pause", body={"reason": "web test"}
    )
    assert status == 403
    assert payload["error"] == "csrf_invalid"

    status, payload, _headers = browser.request(
        "POST",
        "/api/service/pause",
        body={"reason": "web test"},
        csrf=csrf,
    )
    assert status == 200

    resumed, _payload, _headers = browser.request(
        "POST",
        "/api/service/resume",
        body={"reason": "web test"},
        csrf=csrf,
    )
    assert resumed == 200


def test_bearer_write_skips_csrf(stack: Stack) -> None:
    stack.api.post("/api/service/pause", {"reason": "cli test"})
    stack.api.post("/api/service/resume", {"reason": "cli test"})


def test_missing_session_expired(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url)
    status, body, _headers = browser.request("GET", "/api/ui/session")
    assert status == 401
    assert body["error"] == "session_expired"


def test_other_api_unauthorized_without_auth(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url)
    status, body, _headers = browser.request("GET", "/api/status")
    assert status == 401
    assert body["error"] == "unauthorized"


def test_untrusted_origin_rejected(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url, stack.api.token())
    _status, body, _headers = _handoff(stack, browser)
    _login(browser, str(body["url"]))
    status, body, _headers = browser.request(
        "GET",
        "/api/status",
        headers={"Origin": "http://evil.test"},
    )
    assert status == 403
    assert body["error"] == "forbidden_origin"


def test_logout_revokes_session(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url, stack.api.token())
    _status, body, _headers = _handoff(stack, browser)
    _login(browser, str(body["url"]))
    _status, session, _headers = browser.request("GET", "/api/ui/session")
    status, _payload, headers = browser.request(
        "POST",
        "/api/ui/logout",
        csrf=str(session["csrf"]),
    )
    assert status == 200
    assert "downcroc_web=" in headers.get("set-cookie", "") or browser.cookie
    status, _body, _headers = browser.request("GET", "/api/ui/session")
    assert status == 401


def test_missing_bundle_page(
    stack_factory, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setenv("DOWNCROC_WEB_DIST", str(tmp_path / "no-bundle"))
    stack = stack_factory(accounts=[])
    browser = Browser(stack.daemon.base_url)
    status, page, headers = browser.request("GET", "/")
    assert status == 200
    assert "web bundle" in str(page)
    assert headers.get("x-frame-options") == "DENY"
    assert "default-src 'self'" in headers.get("content-security-policy", "")
    status, page, _headers = browser.request("GET", "/inbox/42")
    assert status == 200
    assert "web bundle" in str(page)


def test_api_unknown_stays_json_404(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url, stack.api.token())
    status, body, _headers = browser.request("GET", "/api/unknown", bearer=True)
    assert status == 404
    assert body["error"] == "not_found"


def test_bundle_serving_and_spa_fallback(
    stack_factory, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = write_bundle(tmp_path / "dist")
    monkeypatch.setenv("DOWNCROC_WEB_DIST", str(bundle))
    stack = stack_factory(accounts=[])
    browser = Browser(stack.daemon.base_url)

    status, page, headers = browser.request("GET", "/")
    assert status == 200
    assert page == "<html>web shell</html>"
    assert headers.get("cache-control") == "no-store"

    status, body, headers = browser.request("GET", "/assets/app.js")
    assert status == 200
    assert body == "// bundle\n"
    assert "immutable" in headers.get("cache-control", "")

    status, body, _headers = browser.request("GET", "/assets/missing.js")
    assert status == 404
    assert body["error"] == "not_found"

    status, page, _headers = browser.request("GET", "/inbox/42")
    assert status == 200
    assert page == "<html>web shell</html>"


def test_dev_origin_allowed(stack_factory, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOWNCROC_WEB_DIST", "missing-dir-on-purpose")
    stack = stack_factory(
        accounts=[],
        config_extra='\n[web]\ndev_origins = ["http://127.0.0.1:5173"]\n',
    )
    browser = Browser(stack.daemon.base_url, stack.api.token())
    status, body, _headers = browser.request(
        "GET",
        "/api/status",
        bearer=True,
        headers={"Origin": "http://127.0.0.1:5173"},
    )
    assert status == 200
    assert body["state"] == "running"
    rejected, _body, _headers = browser.request(
        "GET",
        "/api/status",
        bearer=True,
        headers={"Origin": "http://127.0.0.1:5174"},
    )
    assert rejected == 403


def test_cli_ui_prints_url(stack: Stack) -> None:
    from tests.harness.inbound import cli

    result = cli(stack, "ui", "--no-browser", "--json")
    assert result.returncode == 0
    payload = result.stdout.strip()
    assert '"url"' in payload
    url = _extract_url(payload)
    assert url.startswith(f"{stack.daemon.base_url}/login?nonce=")
    browser = Browser(stack.daemon.base_url)
    status, _page, _headers = browser.request("GET", url)
    assert status == 303


def _extract_url(payload: str) -> str:
    start = payload.index('"url": "')
    rest = payload[start + len('"url": "') :]
    end = rest.index('"')
    return rest[:end]


def test_health_is_public(stack: Stack) -> None:
    browser = Browser(stack.daemon.base_url)
    status, body, _headers = browser.request("GET", "/api/health")
    assert status == 200
    assert body["status"] == "ok"
