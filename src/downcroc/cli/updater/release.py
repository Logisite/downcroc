from __future__ import annotations

import io
import re
from pathlib import Path

import httpx
from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from packaging.version import InvalidVersion, Version
from rich.console import Console
from rich.markdown import Markdown
from rich.theme import Theme

from downcroc.cli.errors import CliError
from downcroc.cli.ui import panel

API = "https://api.github.com/repos/Logisite/downcroc/releases"
NOTES_THEME = Theme(
    {
        "markdown.h1": "bold orange3",
        "markdown.h2": "bold orange3",
        "markdown.h3": "bold orange3",
        "markdown.h4": "bold orange3",
        "markdown.h5": "bold orange3",
        "markdown.h6": "bold orange3",
    }
)


def version(value: str) -> Version:
    text = value.strip().lstrip("vV")
    try:
        return Version(text)
    except InvalidVersion as error:
        raise CliError(f"invalid version: {value}", code="version_invalid") from error


def _request(url: str, *, timeout: float, **options) -> httpx.Response:
    try:
        return httpx.get(
            url,
            timeout=timeout,
            trust_env=True,
            **options,
        )
    except httpx.RequestError as error:
        raise CliError(
            "cannot reach GitHub",
            code="offline",
            hint="check your internet connection, then try again",
        ) from error


def _releases(*, pre: bool) -> list[dict]:
    response = _request(
        API,
        timeout=20,
        params={"per_page": 30},
        headers={"Accept": "application/vnd.github+json", "User-Agent": "downcroc"},
    )
    if response.status_code != 200:
        raise CliError(
            "the release feed could not be read",
            code="release_feed_failed",
            hint=f"github returned {response.status_code}",
        )
    try:
        feed = response.json()
    except ValueError as error:
        raise CliError(
            "the release feed could not be read",
            code="release_feed_failed",
            hint="github returned an unreadable response",
        ) from error
    if not isinstance(feed, list):
        raise CliError(
            "the release feed could not be read",
            code="release_feed_failed",
            hint="github returned an unreadable response",
        )
    return [
        item
        for item in feed
        if not item.get("draft") and (pre or not item.get("prerelease"))
    ]


def release(target: str | None, *, pre: bool) -> dict:
    releases = _releases(pre=pre)
    if target is not None:
        wanted = version(target)
        for item in releases:
            if version(item["tag_name"]) == wanted:
                return item
        raise CliError(
            f"release {target} was not found",
            code="release_not_found",
            hint="run downcroc update --check --pre to list available releases",
        )
    if not releases:
        raise CliError("no release is available", code="release_not_found")
    return max(releases, key=lambda item: version(item["tag_name"]))


def wheel(release: dict, directory: Path) -> tuple[Path, str | None]:
    assets = release.get("assets") or []
    asset = next(
        (item for item in assets if str(item.get("name", "")).endswith(".whl")),
        None,
    )
    if asset is None:
        raise CliError("the release has no wheel", code="release_invalid")
    response = _request(
        asset["browser_download_url"],
        timeout=60,
        follow_redirects=True,
        headers={"User-Agent": "downcroc"},
    )
    if response.status_code != 200:
        raise CliError(
            "the wheel could not be downloaded",
            code="download_failed",
            hint=f"github returned {response.status_code}",
        )
    name = Path(str(asset.get("name") or "downcroc.whl")).name
    if not name.endswith(".whl"):
        name = "downcroc.whl"
    path = directory / name
    path.write_bytes(response.content)
    digest = asset.get("digest") or ""
    expected = digest.split(":", 1)[-1] if digest.startswith("sha256:") else None
    return path, expected


def local_wheel(args: object) -> Path | None:
    value = getattr(args, "wheel", None)
    if not value:
        return None
    path = Path(str(value)).expanduser()
    if not path.is_file():
        raise CliError(
            "the wheel file was not found",
            code="wheel_not_found",
            hint=str(path),
        )
    return path


def _wheel_release(path: Path) -> tuple[dict, str]:
    try:
        _, found, _, _ = parse_wheel_filename(path.name)
    except (InvalidWheelFilename, ValueError) as error:
        raise CliError(
            "the wheel name is invalid",
            code="wheel_invalid",
            hint="use the downcroc-<version>-py3-none-any.whl asset",
        ) from error
    payload = {
        "tag_name": f"v{found}",
        "html_url": None,
        "body": "",
        "assets": [],
    }
    return payload, str(found)


def target(args: object) -> tuple[dict, str, Path | None]:
    local = local_wheel(args)
    if local is not None:
        if getattr(args, "target_version", None) or getattr(args, "pre", False):
            raise CliError(
                "--wheel cannot be combined with --version or --pre",
                code="usage",
            )
        payload, latest = _wheel_release(local)
        return payload, latest, local
    payload = release(getattr(args, "target_version", None), pre=args.pre)
    return payload, str(payload["tag_name"]).lstrip("vV"), None


def notes(body: str, ui) -> None:
    if not body.strip() or ui.json_mode:
        return
    stream = io.StringIO()
    console = Console(
        file=stream,
        width=panel.content_width(ui),
        force_terminal=ui.colour,
        color_system="256" if ui.colour else None,
        theme=NOTES_THEME,
        highlight=False,
        emoji=False,
        soft_wrap=False,
    )
    console.print(Markdown(body))
    text = stream.getvalue().rstrip("\n")
    text = re.sub(r"\x1b\]8;;.*?\x1b\\", "", text)
    if not text:
        return
    print()
    for line in panel.frame(ui, "Release notes", text.splitlines()):
        print(line)
