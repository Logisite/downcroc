# Contributing to downcroc

This file describes how downcroc is developed. `contributing/ai-agents.md` is the full rule set for maintainers and agents; `plan/` (maintainer-local, untracked) is the design it follows. When they disagree, code wins.

If you are an AI agent, read `contributing/ai-agents.md` first and follow it. Maintainers keep an untracked local copy at the repository root as `AGENTS.md`; the tracked copy under `contributing/` is the same text.

## Prerequisites

- Python 3.14 or newer
- [uv](https://docs.astral.sh/uv/) for every Python command
- Node 22 and pnpm 9, only for work on the web bundle in `web/`

macOS is out of scope for release 1: no CI leg, no artifact, no installer, no support commitment. Linux and Windows are the targets. The darwin fallbacks in `runtime/paths.py` and `runtime/service/units.py` stay untouched. Do not delete them, and do not refactor around them.

## Setup

```sh
git clone https://github.com/Logisite/downcroc
cd downcroc
uv sync
uv run downcroc --version
```

Use `uv run ...` for every Python command. Do not call `.venv/bin/python` or other virtualenv binaries directly. Do not hand-edit dependency tables or `uv.lock`; use `uv add` and `uv remove`.

For manual checks that must not touch real config, database, vault, or logs, isolate the home directory:

```sh
HOME=/tmp/opencode/downcroc-home \
XDG_CONFIG_HOME= XDG_DATA_HOME= XDG_STATE_HOME= \
UV_CACHE_DIR=/root/.cache/uv \
uv run downcroc serve
```

The daemon binds `127.0.0.1:8765` and starts locked. Unlock through `POST /api/vault/unlock`. `uv run downcroc logs --follow` tails the JSONL log.

## Code rules

- **Vertical slices.** Each slice owns one feature end to end. Shared primitives live in their layer: `domain` pure, adapters isolated, orchestration in `core`. Wire services in `core/bootstrap.py`, not in routes or feature modules.
- **File size.** Every Python source and test file stays under 400 lines. Split by responsibility into focused package modules. Do not compress code to fit, and do not grow god modules.
- **Short functions**, formatted by Ruff defaults. Break long expressions into named helpers. Few comments. No `TODO` or `FIXME`. No em dashes in code, output, docs, or commits.
- **Boundaries that do not move.** IMAP watcher threads never touch SQLite; they hand work to the ingester. The API is loopback-only behind the per-run bearer token; `/api/health` and the OAuth callback are the only public routes. Credentials must never reach logs, events, API responses, error messages, or backup bundles.
- **Diagnostics through `EventLogger`** with structured fields (`log.info("event.name", field=value)`), never `print`. If an error cannot be found from the logs, the logs are not doing their job. Unexpected failures log the event, ids, error class, detail, and traceback.
- **Provider declarations** live in `src/downcroc/providers/declarations/*.toml`. A new provider should not require a code change.
- **Terminal UI.** Textual is the invisible engine under custom Rich widgets; `cli/docs/blocks.py` is the design system. Do not use a stock Textual widget without restyling it through that system.

## Lint, format, fast checks

Ruff runs with its shipped defaults. There is no `[tool.ruff]` config, and adding one is out of bounds. Fix findings in code instead of suppressing them. Do not write to linter override or exception allowlist files to silence checks; fix the underlying issue or report a linter bug.

After a change, in this order. Fix first, then check once:

```sh
uv run ruff check --fix .
uv run ruff format .
uv run ruff check .
uv run ruff format --check .
uv lock --check
uv run python -m compileall -q src
```

## Tests

Acceptance is proven by black-box tests in `tests/` that start the real daemon and drive it over real HTTP, storage, and logs. Run them with `uv run pytest`.

- While working on a ticket, run only that ticket's file, for example `uv run pytest -q tests/test_batches.py`. Run the full suite once at the end, not after every ticket.
- Fake only external SMTP, IMAP, and OAuth servers. Do not mock daemon modules, service objects, SQLite, or the HTTP layer.
- Do not add internal-only unit tests unless asked. The external suite is the acceptance gate.
- When a check needs detail, capture the full output to a file once and search it. Do not rerun the suite to see a failure:

```sh
uv run pytest -vv tests/test_lifecycle.py > /tmp/opencode/pytest.log 2>&1
grep -n "FAILED\|assert\|Error" /tmp/opencode/pytest.log
```

## Schema changes

Generate revisions with the Alembic CLI, never by hand:

```sh
DOWNROC_DB_URL=sqlite:////tmp/downcroc-alembic.db uv run alembic upgrade head
DOWNROC_DB_URL=sqlite:////tmp/downcroc-alembic.db \
  uv run alembic revision --autogenerate -m "describe the change"
```

Review the generated file, remove unrelated autogenerate noise, and add a downgrade only where the template lacks one. Run `uv run alembic upgrade head` against a fresh database before committing. Revisions live in `src/downcroc/store/db/migrations/versions`; the daemon runs `upgrade head` at startup.

## Web bundle

The browser client is built from `web/` (Vite and SolidJS):

```sh
cd web && pnpm install --no-frozen-lockfile && pnpm build
```

CI copies `web/dist` into `src/downcroc/web/dist` before `uv build`. Build output is gitignored. Do not commit `dist`.

## Docs

`plan/` is the design; update it when behavior changes. Two checks must stay green:

```sh
uv run python scripts/docs_map.py check
uv run python scripts/glossary.py check
```

Every config field must be documented in `src/downcroc/docs/part-iii/38-config.md` with its default. The docs map enforces this.

## Commits and releases

One commit per ticket, after live checks: `type(scope): lowercase summary`, under 72 characters, no body, footers, or emoji. Leave the code better than you found it.

Do not bump the version in a feature change. Releases are maintainer-driven: `scripts/bump_version.py` (for example `--bump minor`), a real note at `release-notes/vX.Y.Z.md`, summaries in `CHANGELOG.md` and the docs release-notes index, then tag `vX.Y.Z`.

## Reporting bugs and security issues

For bugs, attach the relevant log lines (`uv run downcroc logs --event <prefix>. --json`) with credentials redacted, plus reproduction steps. For security issues, follow `SECURITY.md` instead of opening a public issue.
