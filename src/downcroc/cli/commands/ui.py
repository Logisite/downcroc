from __future__ import annotations

import webbrowser

from downcroc.cli.client import api, post
from downcroc.cli.context import load
from downcroc.cli.output import json_out, record
from downcroc.cli.ui.session import build
from downcroc.runtime.service.lifecycle import start, status


def run(args: object) -> int:
    ui = build(args)
    paths, settings, _ = load()
    if status(paths).get("state") != "running":
        start(paths, settings, timeout=settings.daemon.start_timeout_s)
    with api(paths) as client:
        body = post(client, "/api/ui/handoff")
    url = str(body.get("url") or "")
    opened = False
    if not getattr(args, "no_browser", False) and not ui.json_mode:
        opened = webbrowser.open(url)
    if ui.json_mode:
        json_out({"url": url, "opened": opened})
        return 0
    print(url)
    record({"browser": "opened" if opened else "skipped"})
    return 0
