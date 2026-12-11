<p align="center">
  <img src="assets/downcroc-logo.png" alt="downcroc" width="440">
</p>

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.14%2B-3776AB?logo=python&logoColor=white" alt="Python 3.14 or newer"></a>
  <a href="https://github.com/Logisite/downcroc"><img src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows-2ea44f" alt="Platform: Linux or Windows"></a>
  <a href="https://github.com/Logisite/downcroc/releases"><img src="https://img.shields.io/github/v/release/Logisite/downcroc" alt="Latest release"></a>
  <a href="https://github.com/Logisite/downcroc/actions/workflows/wheel.yml"><img src="https://github.com/Logisite/downcroc/actions/workflows/wheel.yml/badge.svg?branch=master" alt="Wheel CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-WTFPL-blue" alt="License: WTFPL"></a>
</p>

<p align="center">
  A local-first mail daemon for personalized outbound mail from your own Gmail and IMAP/SMTP accounts.
</p>

Downcroc is a daemon you run on your own machine. It does three things: it sends campaign and batch mail from your own mailboxes under your own quota and scheduling policy, it tracks the replies and bounces that come back, and it sends follow-up steps threaded to the parent message each recipient actually received. State lives in a local SQLite database and content store. Credentials live in an encrypted vault. Nothing is hosted, and nothing phones home.

## Contents

- [Quick start](#quick-start)
- [Features](#features)
- [What downcroc is not](#what-downcroc-is-not)
- [Installation](#installation)
- [Sending a campaign](#sending-a-campaign)
- [Follow-ups](#follow-ups)
- [Documentation](#documentation)
- [Configuration](#configuration)
- [Security model](#security-model)
- [How it works](#how-it-works)
- [Development](#development)
- [License](#license)

## Quick start

Requirements: Python 3.14 or newer, on Linux or Windows.

> [!NOTE]
> macOS is not a supported platform. Linux and Windows are the targets.

```sh
curl -fsSL https://raw.githubusercontent.com/Logisite/downcroc/master/scripts/install.sh | sh
downcroc init
downcroc account add --provider gmail --address you@example.com
downcroc account connect <account_id>
downcroc service install
downcroc service start
downcroc vault unlock
downcroc ui        # browser client
downcroc doctor
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/Logisite/downcroc/master/scripts/install.ps1 | iex
```

By default the daemon binds to `127.0.0.1:8765` and starts with the vault locked.

## Features

| Capability | What it does |
| --- | --- |
| Local-first | Configuration, database, message content, logs, and credentials stay on your machine. No telemetry. |
| Your mailboxes | Gmail over OAuth, or IMAP/SMTP accounts including app-password flows. |
| Campaigns | Validate, preview, submit, approve, pause, and monitor batch sends from JSON or CSV input, with per-account quota, sending windows, jitter, and holds. |
| Threaded follow-ups | Steps anchor to the parent message that actually reached each recipient, and stop on reply, bounce, or suppression. |
| One API, three clients | The CLI, the browser client (`downcroc ui`), and extensions share the daemon's loopback HTTP API. The browser signs in with a one-time link and a session cookie; the CLI uses a per-run bearer token. |
| Visibility | Structured JSONL logs, `status` and `doctor` views, per-account statistics, and queue/capacity inspection. ETAs account for quota and holds instead of reporting optimistic finishes. |
| Recovery | Encrypted credential vault, backup and restore, and a self-update path that stages the new version beside the old one and rolls back on failure. |

## What downcroc is not

In the interest of saving you time later:

- **Not hosted.** One daemon per machine and user, by design. There is no multi-user tenancy and no cloud control plane to administer.
- **Not a general mail client.** The inbound side exists to track threads, replies, and bounces for your campaigns. If you need a desktop mail app for a personal archive, use one; Downcroc will still be here for outbound work.
- **Not a way around provider limits.** Quotas, sending windows, and throttling are enforced by Gmail and your SMTP provider. Downcroc plans within them and reports honestly when work is held; it cannot raise a limit it does not set.
- **Not on macOS.** Linux and Windows only, for now.

If none of that is a problem, continue.

## Installation

Linux / POSIX shells:

```sh
curl -fsSL https://raw.githubusercontent.com/Logisite/downcroc/master/scripts/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/Logisite/downcroc/master/scripts/install.ps1 | iex
```

<details>
<summary>Offline install from a release wheel</summary>

```sh
scripts/install.sh --wheel downcroc-<version>-py3-none-any.whl
```

```powershell
.\scripts\install.ps1 -Wheel .\downcroc-<version>-py3-none-any.whl
```

</details>

Update and uninstall:

```sh
downcroc update --check
downcroc update
downcroc uninstall           # removes launcher and environment; keeps config, data, and state
downcroc uninstall --purge   # also removes config, data, and state
```

## Sending a campaign

A campaign starts as a file you control: ready-made messages in JSON, or recipient rows in CSV that a template renders per person. Downcroc validates the input offline and shows a rendered preview before anything is queued. Once you approve it, the daemon sends under your account policies (quota, sending windows, spacing) and tracks every job to a terminal state.

```sh
downcroc batch validate campaign.json
downcroc batch preview campaign.json
downcroc batch submit campaign.json --approve all
downcroc batch list
downcroc job list
downcroc failed list
```

Running `downcroc` with no arguments opens the interactive CLI.

## Follow-ups

Follow-up steps can be declared inside a campaign or added later to an existing batch. Threading is the hard part, and Gmail makes it harder by rewriting the `Message-ID` on API sends: a follow-up that references the ID you minted points at a message nobody received, so it lands as a brand-new top-level email. Downcroc reads back the delivered Message-ID and anchors each step to it. Steps stop when the recipient replies, bounces, or is suppressed.

```sh
downcroc batch followups declare <parent_batch_id> fu1.json --step fu1
downcroc batch followups status <parent_batch_id>
downcroc batch followups remove <parent_batch_id> --step fu1
downcroc batch followups retire <parent_batch_id> --step fu1
```

## Monitoring and control

`status` and `doctor` summarize the daemon, the vault, accounts, holds, and capacity. `logs` tails the structured JSONL log. `stats` reports stored activity totals that survive job pruning.

```sh
downcroc status
downcroc doctor
downcroc service pause --for 1h --reason maintenance
downcroc service resume
downcroc logs --follow
downcroc stats summary --since 7d
downcroc mail list
```

## Documentation

Downcroc ships an offline documentation book (Part I: The Craft, Part II: The Commands, Part III: The Machine), readable in the terminal or the browser.

```sh
downcroc docs                         # open the terminal docs browser
downcroc docs --list                  # list pages
downcroc docs --search seats          # search the book
downcroc docs 31-seats-and-threads    # read a topic
downcroc docs --open                  # open the current page in your browser
downcroc help vault                   # short terminal help
```

See also the [changelog](CHANGELOG.md) and [release notes](release-notes/).

## Configuration

```sh
downcroc config show
downcroc config schema
downcroc config set sending.jitter_min 2
downcroc account policy show <account_id>
```

Configuration is read at runtime; account-level policy overrides take precedence where explicitly set.

## Security model

- Credentials live in an encrypted local vault, never in the application database.
- The daemon API binds to loopback only and requires a per-run bearer token. The browser client never sees that token; it uses an `HttpOnly`, `SameSite=Strict` session cookie with CSRF checks on writes.
- Secrets must not appear in logs, events, API responses, error messages, or backup bundles; sensitive fields are scrubbed at logging boundaries.
- Run the daemon as a regular user, not root.

See [SECURITY.md](SECURITY.md) for reporting vulnerabilities.

## How it works

```mermaid
flowchart TD
    A[Campaign file / CSV / CLI input] --> B[Parse, validate, snapshot, route]
    B --> C[Jobs]
    C --> D[Dispatcher\nwindow · quota · holds · lease · transport · attempts · reconcile]
    D --> E[(Local SQLite)]
    D --> F[Content store]
    D --> G[Structured JSONL logs]
```

The CLI and browser communicate with the daemon over loopback HTTP. The daemon owns all state and orchestrates sending, inbound processing, and follow-up planning. IMAP watcher threads never touch SQLite directly; they hand work to the ingester.

## Development

```sh
uv sync
uv run downcroc --version
uv run pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full development guide, including lint/format commands, the black-box test rules, and schema change workflow.

## Project resources

- [Changelog](CHANGELOG.md)
- [Release notes](release-notes/)
- [Security policy](SECURITY.md)
- [Contributing](CONTRIBUTING.md)
- [License](LICENSE)

## License

Licensed under the Do What The Fuck You Want To Public License (WTFPL), version 2. See [LICENSE](LICENSE), [NOTICE](NOTICE), and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
