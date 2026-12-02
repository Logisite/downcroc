---
title: Mail send log events
commands: []
flags: []
concepts: []
screens: []
---

# Mail send log events

Events around the browser send path. Primary emitter:
`src/downcroc/core/mail_send/service.py` and `src/downcroc/api/routes/mail.py`.

- `mail.send_requested` (**info**) — a mail send was requested.
  - `thread`: thread id when replying.
  - `account`: account id.
  - `send_now`: whether the existing outbound send is called.
- `mail.reply_resolved` (**info**) — thread resolution completed.
  - `thread`: thread id.
  - `account`: account id.
  - `recipient`: resolved recipient.
  - `parent_job`: parent job id when known.
- `mail.idempotent_hit` (**info**) — `client_request_id` matched an existing job.
  - `job`: existing job id.
  - `request`: client request id.
- `mail.attachment_stored` (**info**) — a composer attachment was stored.
  - `job`: job id when known.
  - `filename`: attachment filename.
  - `size`: byte size.
  - `hash`: content hash.
