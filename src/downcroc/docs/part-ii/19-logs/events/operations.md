---
title: Operations log events
commands: []
flags: []
concepts: []
screens: []
---

# Operations log events

Events around log query, templates, and backups.

- `logs.queries` (**info**) — historical log query was served.
  - `filters`: applied filters.
  - `returned`: items returned.
  - `total`: total matching items.
- `template.written` (**info**) — a template file was written atomically.
  - `name`: template name.
  - `bytes`: byte size.
- `template.validate_failed` (**warning**) — template validation failed.
  - `name`: template name.
  - `fields`: missing or invalid fields.
- `backup.downloaded` (**info**) — a backup bundle was downloaded.
  - `name`: bundle name.
