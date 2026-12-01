from __future__ import annotations

import os
import shutil

from downcroc.cli.context import load
from downcroc.cli.errors import CliError
from downcroc.cli.output import json_out, record
from downcroc.cli.ui.session import build
from downcroc.runtime import keyring
from downcroc.runtime.install_layout import (
    active_venv,
    install_prefix,
    install_trees,
    is_link,
    launchers,
    remove_link,
)
from downcroc.runtime.service.lifecycle import status, stop


def run(args: object) -> int:
    ui = build(args)
    prefix = install_prefix()
    if prefix is None:
        raise CliError(
            "this downcroc is not a managed install",
            code="not_managed_install",
            hint="uninstall a checkout with git, or remove the virtual environment you created",
        )
    paths, settings, _ = load()
    was_running = status(paths).get("state") == "running"
    if was_running:
        stop(paths, settings)
    removed: list[str] = []
    deferred: list[str] = []
    active = active_venv(prefix)
    for launcher in launchers(prefix):
        if launcher.exists() or launcher.is_symlink():
            try:
                launcher.unlink(missing_ok=True)
            except OSError:
                deferred.append(str(launcher))
            else:
                removed.append(str(launcher))
    for tree in install_trees(prefix):
        if is_link(tree):
            remove_link(tree)
            removed.append(str(tree))
        elif tree.exists():
            try:
                running = (
                    os.name == "nt" and active is not None and tree.resolve() == active
                )
            except OSError:
                running = False
            if running:
                deferred.append(str(tree))
                continue
            try:
                shutil.rmtree(tree)
            except OSError:
                deferred.append(str(tree))
            else:
                removed.append(str(tree))
    if args.purge:
        keyring.delete(str(paths.data / "vault.enc"))
        for directory in (paths.config, paths.data, paths.state):
            if directory.exists():
                shutil.rmtree(directory)
                removed.append(str(directory))
    body = {
        "removed": removed,
        "deferred": deferred,
        "data": "purged" if args.purge else "kept",
        "stopped": was_running,
    }
    if ui.json_mode:
        json_out(body)
        return 0
    record({"removed": len(removed), "data": body["data"]})
    for item in removed:
        print(f"  {item}")
    for item in deferred:
        print(f"  remove after this process exits: {item}")
    if not args.purge:
        print("config, data, and state were kept")
        print("use --purge to remove them as well")
    return 0
