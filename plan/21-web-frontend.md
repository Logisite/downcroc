# 21 - Web frontend

Status: active design for the browser client.

Owner: frontend agent and designer.

Companion: `20-web-daemon-api.md`.

This document defines the SPA mechanism: stack, routing, data flow, session
integration, build, testing, and the boundary with the daemon. It does not
define the visual language. Colours, typography, components, layout, responsive
composition, motion, and copy belong to the designer and the frontend agent.

## 1. Decisions

- Vite, SolidJS, and TypeScript.
- Client-side rendering only. No SolidStart SSR. No Node runtime in production.
- The daemon serves the built static bundle.
- The client is thin. The server owns state, policy, validation, actions,
  previews, idempotency, and audit.
- pnpm is the default package manager. Bun is acceptable if the frontend agent
  standardizes on it.
- The API contract is the generated OpenAPI document.
- The browser tests are a separate decision. No Playwright suite is assumed.

## 2. Overrides and relationship to existing plans

In one line: this plan supersedes the single-client, TUI-first, and
no-web-client claims in `plan/README.md`, `plan/08-tui.md`,
`plan/10-build-order.md`, `plan/11-decision-log.md`, and
`plan/13-interactive-cli.md`. It supersedes the old browser-reuse note in
`plan/02-api-contract.md` and the bearer-only assumption for browser clients.
It extends the schema, security, send, and inbound documents through
`20-web-daemon-api.md`, and it adds the `web/` module to
`plan/12-module-map.md`.

The old design documents remain in the repository as history. For the browser
client, this document and `20-web-daemon-api.md` are authoritative. Code wins
when code and plan drift.

| Old file | Specific claim or section | Effect |
|---|---|---|
| `README.md` | Opening: "It is not a mail client" and the single-client statement | Superseded for the browser client. The browser is a first-class write client. |
| `README.md` | Doc map and reading order | Extended by `20` and `21`. |
| `01-architecture.md` | Client diagram with CLI and TUI only | Extended with the browser client. |
| `01-architecture.md` | "There is no browser login, cookie, pairing flow, or GUI session" | Superseded. Browser login and a session cookie are part of the client. |
| `02-api-contract.md` | "All routes live under `/api/v1`" | Superseded. The client uses `/api`. |
| `02-api-contract.md` | Authentication is bearer-only | Superseded for the browser. The SPA uses the session cookie and CSRF. |
| `02-api-contract.md` | "Web client reuse" says only static assets and one route | Superseded by this document and `20`. |
| `03-data-model.md` | Schema as currently complete | Extended by `20`, section 9. Drafts, read state, and idempotency are server-side. |
| `04-security.md` | Token invariant and local trust model | Extended. The SPA never holds the bearer token. The session cookie is HttpOnly, and CSRF is mandatory for writes. |
| `06-send-pipeline.md` | Inputs are files and the CLI is the composing surface | Extended. The browser composes through the daemon API and the same send pipeline. No client SMTP. |
| `07-inbound.md` | Inbound storage and threading | Extended with read state, search, and the thread timeline. |
| `08-tui.md` | TUI is the planned primary surface | Superseded for client order. The TUI stays deferred. The browser client is primary. |
| `10-build-order.md` | P7 omits new surfaces; "After this plan: a web client" | Superseded. The browser client is planned here. |
| `11-decision-log.md` | Q10: "Not a mail client, and not a composer" | Superseded for the browser client. The daemon remains orchestration, but composition is part of the web surface. |
| `11-decision-log.md` | Q13: "Client order. TUI first. The web client comes later" | Superseded. The browser client comes first. |
| `11-decision-log.md` | Deferred table row: "Web client" | Removed from the deferred set. |
| `12-module-map.md` | Top-level modules and tree do not include `web/` | Extended. The frontend lives in `web/` or is delivered as a separate artifact. |
| `13-interactive-cli.md` | "Any TUI or browser UI. No Textual, no web client, no GUI login" | Superseded. |
| `13-interactive-cli.md` | D39: no single-message compose without a campaign file | Extended. The browser composer sends through the job pipeline. The CLI guided send stays separate. |

The old files are not edited by this plan.

## 3. Scope and non-goals

In scope:

- SPA architecture, routing, data layer, auth integration, uploads, forms.
- Build, dev workflow, type generation, packaging handoff.
- Frontend tests and the lead decision on browser testing.
- The route and action map for the full client.

Out of scope:

- Visual design, tokens, components, copy, responsive layout, motion.
- Daemon business logic, API schemas, database changes.
- Server-side rendering and a Node production server.
- Direct SMTP or IMAP access.
- Bearer token handling or vault key handling.
- Update installation and daemon start or restart.

## 4. Stack and constraints

| Piece | Choice |
|---|---|
| Build | Vite with `vite-plugin-solid` |
| UI | SolidJS |
| Language | TypeScript |
| Router | `@solidjs/router` |
| Server state | `@tanstack/solid-query` |
| API types | `openapi-typescript` |
| API client | `openapi-fetch` |
| Live events | native `EventSource` |
| Unit and component tests | Vitest plus `@solidjs/testing-library` |
| Package manager | pnpm default; Bun acceptable |
| Styling and components | Designer and frontend agent |

Constraints:

- The SPA is a static build. `index.html` plus hashed assets.
- The router uses history mode. The daemon handles the SPA fallback.
- The client calls `/api` with `credentials: "same-origin"`.
- The client never stores the bearer token, a vault key, or a password in
  localStorage, sessionStorage, or the query string.
- No Node server, no SSR, no edge runtime.

## 5. Application architecture

```text
web/
  package.json
  pnpm-lock.yaml
  vite.config.ts
  index.html
  src/
    index.tsx
    app.tsx
    api/
      client.ts        generated types plus fetch wrapper
      keys.ts          query keys
      csrf.ts          CSRF bootstrap and header
    routes/
    features/
    components/        designer-owned primitives and patterns
    styles/            designer-owned tokens and CSS
  dist/
```

- `index.tsx` mounts the app and the providers.
- `app.tsx` owns the router, query client, and session bootstrap.
- `api/client.ts` wraps `openapi-fetch`, adds `X-CSRF` to unsafe requests, and
  maps server errors.
- `api/keys.ts` defines stable query keys per resource and list filter.
- `features/` is organized by product surface, not by technical layer.
- `components/` and `styles/` are owned by the designer and frontend agent.

Environment:

- `VITE_API_BASE` is empty by default, so requests are same-origin.
- `VITE_MOCK` enables local mocks during UI work.
- No secret is ever placed in a `VITE_` variable.

## 6. Thin-client rules

The server is the source of truth.

- Do not derive whether an action is allowed from object state.
- Do not compute ETA, quota, holds, suppression, or send windows.
- Do not duplicate validation rules. Client checks are for immediate feedback.
- Do not guess an action id. Unknown ids are ignored.
- Do not invent a second send path. All sends go through the API.
- Do not generate a Message-ID, threading header, or MIME body in the browser.
- Do not implement retries for non-idempotent writes without reusing the same
  `client_request_id`.
- Do not cache secrets or sensitive payloads in persistent browser storage.

The client owns:

- Mapping action ids to designed controls.
- Labels, copy, layout, styling, and responsive behavior.
- Local UI state: open panels, form input, selection, modals.
- Rendering server errors, blockers, empty states, and loading states.
- Query cache and invalidation.
- Optimistic updates as hints, rolled back by the server response.

## 7. Auth and session integration

The handoff is a full-page navigation. The SPA does not fetch the login URL
itself.

```text
downcroc ui or Kotlin shell
  -> POST /api/ui/handoff with the bearer
  -> login URL
browser
  -> GET /login?nonce=...
  -> Set-Cookie
  -> redirect to /
SPA
  -> GET /api/ui/session
  -> CSRF and bootstrap
  -> GET /api/...
```

- The session cookie is HttpOnly. JavaScript never reads it.
- The CSRF token is held in memory and sent as `X-CSRF` on unsafe requests.
- A `401 session_expired` shows the session-expired screen and tells the user to
  run `downcroc ui` again.
- A `403 csrf_invalid` refreshes the session bootstrap once, then reports.
- Logout posts to `/api/ui/logout`, clears the query cache, and returns to the
  login instruction screen.
- Development may use a Vite proxy. The daemon must allow the dev origin through
  configuration. Mocked UI work does not need the daemon.

## 8. Data layer

- TanStack Solid Query owns server state.
- Query keys combine resource, id, filters, and pagination.
- List endpoints return arrays with `X-Total-Count`. A small helper wraps them
  into `{items, total}`.
- SSE events invalidate query keys by event type. The client does not patch
  domain objects from events.
- Mutations include `X-CSRF` and a `client_request_id` where the API requires
  one.
- Optimistic updates are allowed for UI state only. Domain state is updated from
  the mutation response and invalidation.
- Uploads use `FormData` to `POST /api/uploads`, then submit `upload_id`. The
  client shows progress and deletes the upload on cancel.
- Attachments use the content upload endpoint, then reference the returned id on
  mail send.
- Errors are mapped by `code`, `fields`, `hint`, `retryable`, and `action`.
  Forms attach `fields` to the designed controls.
- No global client store for server data. No duplicate cache.

## 9. Route and feature map

| Surface | Reads | Writes |
|---|---|---|
| Onboarding and vault | session, vault, accounts, providers | vault init, unlock, lock, account create, connect, verify |
| Dashboard | status, vault, stats summary, accounts, failures, pending, events | pause and resume sending |
| Inbox | threads, thread detail, timeline, messages, accounts | read, unread, handled, prune |
| Composer | message preview, templates, drafts, attachments | send, reply, reply all, save draft, discard draft |
| Campaigns | batches, recipients, preview, stats, follow-ups, suppression | upload, validate, submit, approve, cancel, pause, resume, reassign, delete, test send |
| Templates | template list and detail | create, update, validate |
| Jobs and failures | jobs, job preview, attempts, failures | send, pause, resume, cancel, delete, retry, retry all, forget, purge |
| Follow-ups | status, outlook, batch thread | declare, remove, retire |
| Accounts | accounts, policy, transports, attempts, providers | add, connect, OAuth, verify, sync, watcher, inbound, pause, resume, archive, delete, policy, transport add/update/remove/test |
| Providers | declarations, OAuth clients | add, update, remove, reload, authorize, revoke |
| Stats | summary, daily, hourly, batches, accounts, pending, doctor | rebuild, prune |
| Activity | events, logs | none, read-only |
| Settings | config, schema, extensions | config patch, extension enable, disable, approve, revoke |
| Backups | backup list, restore status | create, download, restore |
| Service | health, status | pause, resume, stop |

Each route implements:

- Loading, empty, error, and session-expired states.
- Server action mapping. Disabled actions show the server reason.
- Pagination or infinite loading for lists.
- A link to the relevant object detail where applicable.
- No domain logic beyond presentation.

## 10. Design handoff

- The designer owns tokens, typography, spacing, component patterns, icons,
  responsive behavior, motion, and copy.
- The frontend agent consumes the server's action ids and blockers. It does not
  invent actions or policy.
- The shell, navigation, and responsive breakpoints are design decisions.
- Loading skeletons, empty states, and error screens are design decisions.
- Accessibility is a shared requirement. The designer defines the visual system;
  the frontend agent implements semantic markup, focus management, keyboard
  behavior, and reduced-motion support.
- This document does not choose colours, layout, or component libraries.

## 11. Forms and dangerous actions

- The server validates. The client adds immediate feedback only and always
  displays server `fields` errors.
- Unsafe requests send `X-CSRF`.
- Send and submit requests include a generated `client_request_id`. A retry
  reuses the same id.
- Preview before send where the server provides it.
- Confirmation is required for approve all, cancel, delete, purge, restore,
  account delete, and bulk actions.
- Account delete, purge, and restore use typed confirmation in the UI.
- The client disables a submit while a request is in flight and re-enables from
  the server response.
- Test send is visually distinct from a real send.
- The client never sends a request to a client-supplied path. Uploads are staged
  through the upload endpoint.

## 12. Build and development workflow

- `pnpm install`
- `pnpm dev` runs Vite.
- `pnpm build` writes `dist`.
- `pnpm typecheck`
- `pnpm lint`
- `pnpm test`
- `pnpm test:browser` only if a browser suite is selected.

Development options:

1. Vite dev server with a proxy for `/api`, `/login`, and `/oauth` to the daemon.
   The daemon allows the dev origin in `[web]`.
2. Mock the API with generated types for visual work, then integrate against the
   built bundle.

The build output is static. The daemon serves it from the packaged location or
`DOWNCROC_WEB_DIST`. Python development and tests do not require Node.

## 13. Testing

- Vitest and `@solidjs/testing-library` for components, routing, query keys,
  action mapping, form error mapping, and upload state.
- Contract tests generated from OpenAPI: the client compiles against the
  published artifact.
- The daemon's black-box suite covers auth, CSRF, writes, uploads, and sends.
- Live browser verification uses the agent CDP or browser MCP during development
  and before release. It covers desktop and mobile viewports, console errors,
  network failures, and the real cookie handoff.
- Browser regression gate is open:
  - Narrow Playwright suite for login, vault, inbox, reply send, campaign
    approval, CSRF, and session expiry.
  - Or agent CDP checks plus the daemon and Vitest layers.
- No Playwright suite is assumed until that decision is made. If it is rejected,
  the plan must state the weaker browser regression gate.

## 14. Packaging and release

- The frontend lives in `web/` in this repository or in a separate repository
  with a published artifact. This is an open decision.
- The release pipeline builds `dist`, copies it into the Python package, then
  builds the wheel.
- Assets are content-hashed. `index.html` is not cached; hashed assets are
  immutable.
- The SPA is served at `/` or `/ui`. The daemon plan owns that decision.
- The Kotlin app later bundles the same `dist` or loads it from the local daemon.

## 15. Performance and mobile

- Split routes by feature. Keep the initial shell small.
- Defer heavy editors and attachment previews.
- Use server pagination. Do not load all recipients or all threads.
- Avoid client-side full-text search.
- Keep the query cache bounded by page and filter.
- The responsive behavior is designed by the designer. The frontend implements
  touch targets, safe-area insets, keyboard navigation, and readable text.
- No offline writes. The daemon is the source of truth.
- A service worker may cache the static shell; it must not cache authenticated
  API responses or attachments.

## 16. Risks and tradeoffs

- Thin-client discipline can erode. Server action descriptors and code review
  keep policy out of components.
- Action ids are a contract. Unknown ids must not be treated as allowed.
- Session loss on daemon restart is accepted. The UI must explain rerunning
  `downcroc ui`.
- Cookie auth requires CSRF and strict Origin checks. The client must never send
  writes without `X-CSRF`.
- API expansion can outrun the frontend. The OpenAPI artifact and route map keep
  both sides aligned.
- Bundle size can grow. Route splitting and pagination bound it.
- Browser testing may be weaker if Playwright is rejected. That risk must be
  explicit.

## 17. Open decisions

1. Frontend in `web/` or a separate repository and artifact.
2. Bun as the package manager, only if the frontend agent already standardizes on it. pnpm is the default.
3. Playwright CI gate or agent CDP plus Vitest.
4. Full triage with snooze and labels, or read and handled only.
5. Forward. Reply all is included.
6. Full-text body search.
7. Bulk multi-select job actions.
8. PWA installability for desktop.
9. Serve at `/` or `/ui`, shared with `20`.

## 18. Definition of done

- The SPA builds to a static `dist` and runs under the daemon.
- Login handoff, session bootstrap, CSRF, logout, and session expiry work.
- Every route in section 9 is implemented against the API.
- The client renders server actions and blockers and contains no domain policy.
- Writes use the server endpoints, idempotency keys, and confirmations.
- Uploads stage through the daemon, never through client paths.
- Tests cover components, data mapping, action mapping, and errors.
- Desktop and mobile browser verification is done.
- The OpenAPI client compiles.
- No secrets reach browser storage, logs, or the URL.

## 19. References

- `20-web-daemon-api.md`
- `02-api-contract.md` for the current API, corrected by `20` where stale
- `04-security.md` for the vault and token model, extended by `20`
- `06-send-pipeline.md` for the send pipeline used by all writes
- `07-inbound.md` for threading and inbound storage
- `08-tui.md` for the deferred TUI design
- `11-decision-log.md` for the historical client-order decisions
- `12-module-map.md` for the module and dependency rules
