# Contract: OpenMedia updater (host)

## Files

| Path | Owner/mode | Content |
|---|---|---|
| `/opt/openmedia/updater/openmedia_updater/` | root 0755/0644 | the package |
| `/opt/openmedia/updater/run.py` | root 0644 | launcher: puts its own directory first on `sys.path`, calls `openmedia_updater.__main__.main()` |
| `/opt/openmedia/updater/verifier/validate_release.py` | root 0644 | copy from the reviewed checkout |
| `/opt/openmedia/updater/verifier/verification-policy.json` | root 0644 | copy of `release/verification-policy.json` |
| `/opt/openmedia/updater/tools/gh` | root 0755 | pinned GitHub CLI from `install_tools.py` |
| `/opt/openmedia/updater/config.json` | root 0600 | UpdaterConfig |
| `/var/lib/openmedia-updater/state.json` | root 0600, dir 0700 | UpdaterState |
| `/var/lib/openmedia-updater/lock` | root 0600 | `flock` run lock |
| `/etc/systemd/system/openmedia-updater.{service,timer}` | root 0644 | units |

## Units

```ini
# openmedia-updater.service
[Unit]
Description=OpenMedia automatic update check
Wants=network-online.target docker.service
After=network-online.target docker.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I /opt/openmedia/updater/run.py run
TimeoutStartSec=6h
Environment=HOME=/var/lib/openmedia-updater/home
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
ProtectHome=yes
```

```ini
# openmedia-updater.timer
[Timer]
OnBootSec=3min
OnUnitActiveSec=30min
RandomizedDelaySec=5min

[Install]
WantedBy=timers.target
```

## Commands

`sudo python3 -I /opt/openmedia/updater/run.py <command>`; `install.sh` also installs a
`/usr/local/sbin/openmedia-updater` wrapper with the same arguments.

| Command | Effect | Exit |
|---|---|---|
| `run` | one check (engine), as the timer does; after an interrupted run it only reconciles, and the candidate is retried at the next check | 0 done or nothing to do; 1 internal error (journal) |
| `status` | prints left/running/selected version, paused/manual attention with reason, last check, attempt, failed, rejected, outbox size | 0 |
| `pause [--wait SECONDS]` | sets `paused` (reason "operator"); if an attempt runs, sets `pause_requested` and waits up to SECONDS (default 900) for it to end | 0 paused; 3 still waiting for an attempt (pause takes effect when it ends) |
| `resume` | requires running digest = saved selection and a verified release for it; sets `left` to it; clears `paused` | 0; 2 refused with reason |
| `clear <version>` | removes the version from `failed`, `rejected`, `fetch_failures`, `interruptions` | 0 |
| `clear-attention` | clears `manual_attention`, then behaves like `resume` | 0; 2 |
| `install-check` | checks deploy files, token file readability, running digest matches a verified release (sets `left`), sends the test message; clears `rejected` | 0; 2 with reason |
| `run --dry-run` | lists and verifies the candidate, prints the decision, changes nothing | 0 |

Arguments are never echoed with the token or chat ID.

## Operator messages (plain text)

| Kind | Text |
|---|---|
| `test` | `OpenMedia updater installed. Running <version>. You will get a message after each update attempt.` |
| `updated` | `OpenMedia updated from <old> to <new>.` |
| `rolled_back` | `OpenMedia rolled back from <new> to <old>: <reason>. <new> will not be tried again.` (for `outage`, `cap` or a first interruption, the last sentence is `<new> will be tried again later.`); when the previous version did not stop, `OpenMedia did not install <new>: the previous version did not stop. <old> is running.` |
| `rejected` | `OpenMedia rejected <version>: <reason>. It will not be installed.` |
| `failed_check` | `OpenMedia did not install <version>: <reason>. The running version was not stopped.` |
| `paused` | `OpenMedia updater paused: <reason>. Run "openmedia-updater resume" when done.` |
| `manual_attention` | `OpenMedia needs manual attention: <reason> while rolling back from <new> to <old>. Updates are stopped.` (reason, for example `<old> did not stay running`, `<new> could not be stopped`, `<old> is not available`) |
| `fetch_failing` | `OpenMedia could not fetch or verify <version> for 6 checks in a row. It keeps trying.`, or, when the release list itself cannot be fetched, `OpenMedia could not check for releases for 6 checks in a row. It keeps trying.` |

Reasons are fixed phrases (`not healthy within 180 seconds`, `stopped during the watch`,
`restarted during the watch`, `unhealthy during the watch`, `configuration check failed`,
`signature or identity check failed`, `content does not match the signed manifest`,
`the bot was stopped outside the updater`, `a different version is running`,
`the saved selection changed outside the updater`, `operator`, `Telegram was unreachable`,
`the watch did not finish within 2 hours`, `the update was interrupted`,
`the running image is not a verified release`). No exception text reaches a message.

**Amendment (2026-12-09, feature 011)**: when `<deploy_dir>/telegram-api/api_id` or `api_hash`
exists (local mode, tested with `lexists` at the start of every Telegram operation, never opened):

- `status` adds a last line `telegram: local` (or `telegram: hosted`).
- `install-check` skips the token-file checks and sends the test message through the running bot
  (`docker compose … exec -T openmedia python -m openmedia --send-notice <chat_id>`, 30 s). If that
  fails, exit 2 with `install-check: local mode needs the running bot (011 or later) to send messages`.
- Every operator message is sent the same way; a failure leaves it in the outbox (20 most recent),
  flushed at the next run.
- Reachability is a token-less `HEAD https://api.telegram.org/` (any HTTP status, no redirects,
  10 s, proxies ignored) at every call site that used `getMe`; the reason `Telegram was unreachable`
  is unchanged. No request carrying the token is made and the token file is not read.

See `specs/011-local-bot-api-server/contracts/updater-local-mode.md`.

## Journal

One line per check to stdout (captured by journald), for example
`check outcome=updated from=v0.1.0-preview.9 to=v0.1.0-preview.10`. Fields are versions,
phases, fixed reasons and counts only: never the token, the chat ID, URLs with credentials, or
subprocess output that may contain them. Subprocess output from Docker and the verifier is
summarised as an exit status and a fixed reason.

## Ownership rules

- The updater writes only `OPENMEDIA_IMAGE=` in `deploy.env`, via the 008 `persist_selected`
  algorithm. It never edits `compose.yaml`, the token file or other settings.
- It runs Compose only through the `env -i` wrapper with a digest-shaped `OPENMEDIA_IMAGE`.
- It never starts a container when no attempt is in progress and the bot is stopped.
