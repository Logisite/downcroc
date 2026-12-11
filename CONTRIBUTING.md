# Contributing to downcroc

Thanks for stopping by. Downcroc is a small, maintainer-run project, and contributions of every size are welcome: bug reports with good logs, documentation fixes, new tests, and code changes alike. A typo fix that makes the docs clearer is a real contribution. So is a well-described bug.

This guide covers how to get set up, how to make a change, and how to get it reviewed. For how the software itself works, read the documentation book (`downcroc docs`); for the maintainers' internal rule set, see `contributing/ai-agents.md`.

## Contributing with an AI agent

If you use a coding agent to make your change, point it at `contributing/ai-agents.md` before it starts. That file is the maintainers' full rule set: project layout and boundaries, testing rules, the schema-change workflow, and commit format. Following it up front saves a round of review comments later. You remain responsible for the pull request either way, and agent-written changes go through exactly the same checks and review as hand-written ones.

## Before you start

For anything beyond a small, obvious fix, please open an issue first and describe the problem and the approach you have in mind. It takes two minutes and saves everyone from spending hours on a change that turns out to be unwanted or headed in the wrong direction. Small fixes (typos, broken links, one-line bugs) do not need an issue; open the pull request directly.

A few project facts worth knowing up front:

- Downcroc targets **Linux and Windows**. macOS is out of scope for release 1, so please do not spend effort on macOS-specific fixes.
- Python 3.14 or newer is required, and [uv](https://docs.astral.sh/uv/) runs every Python command in this project.
- The web bundle in `web/` needs Node 22 and pnpm 9, but only if your change touches it.

## Getting set up

```sh
git clone https://github.com/Logisite/downcroc
cd downcroc
uv sync
uv run downcroc --version
```

Use `uv run ...` for everything, and use `uv add` / `uv remove` for dependencies. Do not call `.venv/bin/python` directly, and do not hand-edit `pyproject.toml` dependency tables or `uv.lock`.

Want to run the daemon by hand without touching your real mail setup? Point its home at a scratch directory:

```sh
HOME=/tmp/opencode/downcroc-home \
XDG_CONFIG_HOME= XDG_DATA_HOME= XDG_STATE_HOME= \
UV_CACHE_DIR=/root/.cache/uv \
uv run downcroc serve
```

The daemon binds to `127.0.0.1:8765` and starts locked. Unlock with `downcroc vault unlock`, and tail its logs with `uv run downcroc logs --follow`.

## Running the checks

Before opening a pull request, run the same checks CI runs:

```sh
uv run ruff check --fix .
uv run ruff format .
uv run ruff check .
uv run ruff format --check .
uv lock --check
uv run python -m compileall -q src
```

Ruff uses its default settings; there is intentionally no project-specific Ruff config. If Ruff flags something, fix the code rather than suppressing the warning.

For tests, run the file for the area you touched while you work, and the full suite once before you submit:

```sh
uv run pytest -q tests/test_batches.py   # area you changed
uv run pytest                            # full suite, once at the end
```

If a test fails and the output is long, save it to a file and search the file instead of rerunning:

```sh
uv run pytest -vv tests/test_lifecycle.py > /tmp/opencode/pytest.log 2>&1
grep -n "FAILED\|assert\|Error" /tmp/opencode/pytest.log
```

## How the tests work

The test suite is **black-box acceptance testing**. Each test starts the real daemon and talks to it over real HTTP, with a real SQLite database and real log files. The only things faked are the outside world: SMTP, IMAP, and OAuth servers.

That means:

- Do not mock daemon modules, service objects, SQLite, or the HTTP layer in tests. If a test needs to observe behavior, it should observe it the way a user would: through the API, the CLI, the database file, or the logs.
- Do not add narrow internal unit tests for implementation details. Tests here prove behavior, not internals.
- Seeded test accounts and fake mail servers live in `tests/harness/`; start there when writing a test.

This is the convention reviewers enforce most strictly, so it is worth getting right before you write code rather than after.

## Making a change

1. Branch from `master` (`git checkout -b fix/short-description`).
2. Keep the pull request to **one logical change**. Separate fixes for separate bugs make review faster and releases easier.
3. Add or update tests in `tests/` alongside the change.
4. Update documentation when behavior changes. The docs book lives in `src/downcroc/docs/`; two checks must stay green:

   ```sh
   uv run python scripts/docs_map.py check
   uv run python scripts/glossary.py check
   ```

   Every new config field also needs a line (with its default) in `src/downcroc/docs/part-iii/38-config.md`.
5. Keep files focused and readable. If a file grows past about 400 lines, split it by responsibility rather than compressing the code.

Two project-specific gotchas:

- **Schema changes** are generated, never hand-written. Use the Alembic CLI, review the generated file, remove unrelated noise, and verify it upgrades a fresh database:

  ```sh
  DOWNROC_DB_URL=sqlite:////tmp/downcroc-alembic.db uv run alembic upgrade head
  DOWNROC_DB_URL=sqlite:////tmp/downcroc-alembic.db \
    uv run alembic revision --autogenerate -m "describe the change"
  ```

- **Web bundle:** `web/dist` is build output and gitignored. Build it with `pnpm install` and `pnpm build` inside `web/` when you need it, but never commit `dist`.

A note on boundaries reviewers will check: credentials must never appear in logs, events, API responses, or error messages, and diagnostics go through the structured logger (`EventLogger`), not `print`. If you are unsure where a piece of code belongs, open an issue and ask; that is cheaper than refactoring after review.

## Commit messages

Write commit subjects as `type(scope): lowercase summary`, under 72 characters: for example `fix(dispatch): keep the sticky smtp seat while its owner is idle`. One commit per logical change is ideal. Maintainers may ask you to tidy history before merging; that is normal, not a rejection.

## Opening a pull request

- Describe **what** changed and **why**, in two or three sentences. Link the issue it addresses (`Fixes #123`) when there is one.
- Make sure the checks above pass locally, including the test file for your area.
- Expect feedback. A maintainer will review, may request changes, and may suggest a smaller scope. None of that means the contribution is unwelcome; it usually means the change is worth landing carefully.

## Reporting bugs

A useful bug report includes:

- your `downcroc --version` output and platform (Linux or Windows),
- the exact commands you ran,
- what you expected to happen and what happened instead,
- relevant log lines (`uv run downcroc logs --event <prefix>. --json`), with any credentials or addresses you do not want public removed.

Logs are how most bugs get found in this project, so the more specific the excerpt, the faster the fix.

## Security issues

Please do not open a public issue for vulnerabilities. Follow [SECURITY.md](SECURITY.md) instead.

## License

Downcroc is licensed under the Do What The Fuck You Want To Public License (WTFPL), version 2. By contributing, you agree that your contribution is licensed under the same terms. See [LICENSE](LICENSE) for the full text.
