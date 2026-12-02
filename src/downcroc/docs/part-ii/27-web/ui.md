---
title: ui
commands: [ui]
flags: [--no-browser]
concepts: []
screens: []
---

# ui

`ui` opens the browser client that the [[daemon]] serves on the same loopback
port as the API. The browser never receives the daemon bearer token; it signs
in through a one-time link instead, so a stray link or a shared screen cannot
expose the credential the CLI itself uses.

The command keeps one promise: you run one word, and a working client opens in
your browser. If the daemon is stopped, `ui` starts it first and waits until it
answers, because a sign-in link for a daemon that is down is worthless.

The daily round in Part I introduces the browser client. This page is the
complete contract.

## Usage

```text
downcroc ui [--no-browser]
```

By default the command starts the daemon when needed, requests a one-time
sign-in URL, and opens it in your default browser. With `--no-browser` it
prints the URL instead, which is what you want over SSH or when you would
rather copy the link yourself.

With `--json`, prints `{"url": ..., "opened": ...}` and never opens a browser.

## How sign-in works

The browser and the CLI authenticate differently, and the difference is the
point.

1. The CLI calls `POST /api/ui/handoff` with the daemon bearer token.
2. The daemon mints a one-time nonce and returns a `/login?nonce=...` URL.
3. Your browser redeems that nonce and receives an `HttpOnly`, `SameSite=Strict`
   session cookie scoped to the daemon origin.
4. The web client reads `/api/ui/session` for its CSRF token and renders.

The nonce is single-use: a second visit to the same link fails, and the page
tells you to run `downcroc ui` again. It expires quickly (default 300 seconds,
`[web] nonce_ttl_s` in `38-config`). The session itself lives longer (default
12 hours, `[web] session_ttl_s`), and restarting the daemon signs every browser
out at once, because sessions live in daemon memory.

## Options

`--no-browser`
: Print the sign-in URL and skip the browser.

Common flags: `--json`, `--no-input`, `--wide`, `--full`, `--glyphs {auto,nerd,ascii}`, `--color {auto,always,never}`, `--quiet`, `--timeout TIMEOUT`, `--no-pager`.

## Errors and requirements

- Start fails: the error names the reason and points at the daemon log, exactly
  as `service start` would.
- `unauthorized` from the handoff: the daemon token is missing or stale, which
  means the daemon restarted between your token read and the request. Restart
  the daemon (or run `ui` again, which restarts it) and retry.
- The daemon binds loopback only. A remote host is refused by the API Host
  check on purpose; the web client has no separate remote story yet.

## Examples

- `downcroc ui` — open the web client.
- `downcroc ui --no-browser` — print the sign-in URL.
- `downcroc ui --json` — machine-readable URL for scripts and shells.

## See also

- [../01-service/service.md](../01-service/service.md) — start and stop the daemon
- [../02-status/status.md](../02-status/status.md) — daemon health


## Web surface

The browser client is served as a static SPA from `src/downcroc/web/dist`. The
same loopback `/api` backs it; there is no `/ui/api`. Browser sessions use a
cookie plus `X-CSRF` for writes; CLI and extensions keep bearer tokens. See
`plan/20-web-daemon-api.md`.

- Mail: `POST /api/mail/send`, `POST /api/mail/attachments`,
  `GET /api/jobs/{id}/preview`, `POST /api/mail/preview`.
- Staged uploads: `POST /api/uploads`, `DELETE /api/uploads/{id}`.
- Drafts: `GET /api/drafts`, `POST /api/drafts`, `PATCH /api/drafts/{id}`,
  `DELETE /api/drafts/{id}`, `POST /api/drafts/{id}/send`.
- Inbox: `POST /api/threads/{id}/state`, `GET /api/threads/{id}/timeline`.
- Operations: `GET /api/logs`, `GET /api/templates`, `GET /api/backups`.

## Packaging

`web/` is a Vite + SolidJS package. Release builds run `pnpm install && pnpm
build` in `web/`, copy `web/dist` to `src/downcroc/web/dist`, then `uv build`.
Without a bundle the daemon renders a missing-bundle page; the CLI and API keep
working. `PYTHONPATH`-only Python development does not require Node.js. The
published `openapi.json` is the generated contract. `openapi.exported` carries
`paths` and `bytes`. Contract checks fail the build on unexpected operation
removals.
