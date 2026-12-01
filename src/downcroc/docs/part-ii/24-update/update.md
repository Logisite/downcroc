---
title: update
commands: [update]
flags: [--check, --pre, --force, --version, --no-restart, --wheel]
concepts: []
screens: []
---

# update

`update` checks for and installs newer releases of downcroc from the project’s GitHub releases. It can report available versions, download and install a wheel, and (when appropriate) restart the daemon.

`update` operates on a managed installation (one installed via the supported install scripts/layout). Running it from a non-managed install (for example a checkout or ad-hoc environment) is refused with guidance.

## Usage

```text
downcroc update [--check] [--pre] [--force] [--version VERSION] [--no-restart] [--wheel PATH]
```

## Modes

### Check for updates

```text
downcroc update --check [--pre] [--version VERSION]
```

- Fetches the release feed and reports the current and latest (or requested) version, the release URL, and release notes.
- `--pre` includes pre-release versions. `--version VERSION` targets/checks a specific release.
- With `--json`, prints the check result as JSON (current, latest, url, notes).

### Install an update

```text
downcroc update [--pre] [--force] [--version VERSION] [--no-restart]
```

- Selects the target release (latest stable by default, or latest including pre-releases with `--pre`, or a specific `--version`).
- If the target is the same as the current version, it reports “up to date” and makes no changes (unless `--force`).
- Downgrades (installing an older version than current) are refused unless `--force` is provided.
- Downloads the release wheel and verifies its checksum when a digest is provided.
- Builds a complete new environment at `venv-<version>` beside the active one. The active install is never modified during this step.
- Verifies that the new environment imports downcroc and reports the expected version.
- Stops the daemon only after the new environment is ready, switches the stable `venv` link to it, and starts the daemon again unless `--no-restart` is set.
- Keeps the previous environment. If verification or the daemon start fails, the stable link returns to the previous version and the new environment is removed.
- If the old layout is still a plain `venv` directory, `update` migrates it on Linux. On Windows, rerun the installer once to create the versioned layout.

The stable `venv` link is a symlink on Linux and a directory junction on Windows. Launchers and service definitions keep using that stable name, so they do not pin a version.

**Output**

- Default: reports current/latest (and release notes), installation progress, and the installed/previous versions and restart status.
- With `--json`: prints the result, including the installed version, the active environment, the previous environment, the restart status, and install health.

## Options

`--check`
: Report available/current versions without installing.

`--pre`
: Include pre-release versions.

`--force`
: Allow reinstalling the same version or downgrading.

`--version VERSION`
: Install or check a specific release version.

`--no-restart`
: Do not restart the daemon after installing (even if it was running).

`--wheel PATH`
: Install a local wheel instead of selecting a release from GitHub. The wheel name must be `downcroc-<version>-py3-none-any.whl`. This also works offline.

Common flags: `--json`, `--no-input`, `--wide`, `--full`, `--glyphs {auto,nerd,ascii}`, `--color {auto,always,never}`, `--quiet`, `--timeout TIMEOUT`, `--no-pager`.

## Errors and requirements

- Requires network access to reach the release feed/downloads; failures are reported (for example offline or feed/download errors).
- Must run from a managed install; otherwise the command refuses with a hint to use the supported install scripts.
- A missing wheel or checksum mismatch fails the update without installing an unverified artifact.
- A failed install or verification removes the new environment and leaves the previous version active.
- If the managed install cannot be repaired (for example no supported Python interpreter is available) the update refuses with an actionable message.
- On Windows, the first update from the old single-directory layout is refused with a hint to rerun `scripts/install.ps1` once. After that, updates use the versioned layout and do not touch the running environment.

## Examples

- `downcroc update --check` — check for a newer stable release.
- `downcroc update --check --pre` — include pre-releases when checking.
- `downcroc update` — install the latest stable release.
- `downcroc update --version 1.2.3` — install a specific version.
- `downcroc update --version 1.2.3 --force` — force a downgrade/reinstall to a specific version.
- `downcroc update --no-restart` — install without restarting the daemon.
- `downcroc update --wheel ./downcroc-1.3.6.post5-py3-none-any.whl` — install a downloaded wheel.

## See also

- [../01-service/service.md](../01-service/service.md) — service start/stop/restart
- [../25-uninstall/uninstall.md](../25-uninstall/uninstall.md) — remove a managed install
- [../02-status/status.md](../02-status/status.md) — check running version/state
