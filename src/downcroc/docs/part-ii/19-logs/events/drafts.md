---
title: Draft log events
commands: []
flags: []
concepts: []
screens: []
---

# Draft log events

Events around server-side compose drafts. Primary emitter:
`src/downcroc/api/routes/drafts.py`.

- `draft.created` (**info**) — a draft was created.
  - `draft`: draft id.
  - `thread`: thread id when set.
- `draft.updated` (**info**) — a draft was updated.
  - `draft`: draft id.
- `draft.discarded` (**info**) — a draft was discarded.
  - `draft`: draft id.
- `draft.sent` (**info**) — a draft was sent and removed.
  - `draft`: draft id.
  - `job`: created job id.
