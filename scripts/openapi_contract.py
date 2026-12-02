from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def _operations(document: dict) -> set[str]:
    found: set[str] = set()
    for path, methods in document.get("paths", {}).items():
        if not isinstance(methods, dict):
            continue
        for method in methods:
            found.add(f"{method.upper()} {path}")
    return found


def _regenerate(output: Path, executable: list[str]) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="openapi-contract-") as temporary:
        env = {
            **os.environ,
            "HOME": temporary,
            "XDG_CONFIG_HOME": temporary,
            "XDG_DATA_HOME": temporary,
            "XDG_STATE_HOME": temporary,
        }
        result = subprocess.run(
            [*executable, "openapi", "-o", str(output)], env=env, check=False
        )
        if result.returncode != 0:
            raise SystemExit(f"openapi export failed with {result.returncode}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Regenerate OpenAPI and fail on operation removals"
    )
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--previous", type=Path, default=None)
    parser.add_argument(
        "--executable", nargs="+", default=[sys.executable, "-m", "downcroc"]
    )
    args = parser.parse_args(argv)
    _regenerate(args.output, args.executable)
    document = json.loads(args.output.read_text(encoding="utf-8"))
    current = _operations(document)
    if args.previous is not None and args.previous.is_file():
        previous_doc = json.loads(args.previous.read_text(encoding="utf-8"))
        removed = _operations(previous_doc) - current
        if removed:
            print("unexpected OpenAPI operation removals:", file=sys.stderr)
            for item in sorted(removed):
                print(f"  {item}", file=sys.stderr)
            return 1
    print(f"openapi contract ok: {len(current)} operations -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
