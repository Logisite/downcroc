---
title: Web session and hosting log events
commands: []
flags: []
concepts: []
screens: []
---

# Web session and hosting log events

Events around the browser client: one-time handoff, session cookies, sign-in
failures, and logout. Primary emitters: `src/downcroc/web/api.py` and
`src/downcroc/api/auth.py` (auth rejections are covered under
`api.auth_rejected` in the allowlist).

## Handoff and session

- `web.handoff_created` (**info**) — the CLI or a shell requested a browser
  sign-in URL and the daemon minted a one-time nonce.
  - `expires_in`: seconds until the nonce expires.

- `web.session_created` (**info**) — a nonce was redeemed and a browser session
  cookie was issued.
  - `session_hint`: short SHA-256 prefix of the session id, never the cookie
    value.

- `web.login_failed` (**warning**) — a sign-in URL was missing, reused, or
  expired.
  - `reason`: why the sign-in failed (for example `nonce_invalid`).

- `web.logout` (**info**) — the browser signed out and the session was revoked.
  - `session_hint`: short SHA-256 prefix of the session id.
