---
title: Inbox read-state log events
commands: []
flags: []
concepts: []
screens: []
---

# Inbox read-state log events

Events around thread read and handled state. Primary emitter:
`src/downcroc/api/routes/messages.py`.

- `thread.state_changed` (**info**) — thread read or handled state changed.
  - `thread`: thread id.
  - `read`: whether the thread is read.
  - `handled`: whether the thread is handled.
