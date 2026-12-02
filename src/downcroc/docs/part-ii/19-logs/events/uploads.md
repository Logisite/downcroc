---
title: Staged upload log events
commands: []
flags: []
concepts: []
screens: []
---

# Staged upload log events

Events around the staged-upload spool. Contents are never logged. Primary
emitter: `src/downcroc/uploads/service.py`.

- `upload.staged` (**info**) — a file set was staged for a path-based service.
  - `upload`: random upload id.
  - `purpose`: `batch_input`, `restore`, or `template`.
  - `files`: number of files staged.
  - `bytes`: total staged bytes.
  - `sha256`: combined content hash.
- `upload.discarded` (**info**) — a staged set was deleted.
  - `upload`: upload id.
  - `reason`: why it was discarded.
- `upload.rejected` (**warning**) — staging or cleanup was rejected.
  - `upload`: upload id when known.
  - `purpose`: upload purpose when known.
  - `reason`: rejection reason.
- `upload.expired` (**info**) — a staged set passed its TTL and was removed.
  - `upload`: upload id.


- `upload.resolved` (**info**) — a staged upload was resolved to a daemon-owned path.
  - `upload`: upload id.
  - `endpoint`: consuming endpoint.
