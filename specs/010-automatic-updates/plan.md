# Implementation Plan: Automatic Server Updates with Rollback

**Branch**: `010-automatic-updates` | **Date**: 2026-12-07 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/010-automatic-updates/spec.md`, design input
[proposal.md](proposal.md).

## Summary

A host-side updater, scheduled by a systemd timer, keeps the operator's server on the newest
accepted release. Each run lists releases anonymously, verifies the newest candidate with the
verifier installed beside it (a new image-only verify mode that skips the 2 GB source archives),
swaps the Compose service exactly as the 008 guide does, watches the candidate for 10 minutes of
Telegram-reachable time, and either persists the selection or rolls back to the previous digest.
Every outcome is recorded in the journal and sent to the operator through the Bot API with the
deployment's existing token file. A small CLI gives status, pause, resume and clearing marks.
The container image, the bot and the release workflow are unchanged.

## Technical Context

**Language/Version**: Host Python 3.11+ standard library only (Ubuntu 24.04 ships 3.12; 26.04
newer). No third-party package on the host. Code must also run under the repository's Python
3.13 test environment.

**Primary Dependencies**: Docker Engine and the Compose plugin (already required by 008);
systemd (Ubuntu default); the checksum-pinned GitHub CLI 2.103.3 installed by
`scripts/release/install_tools.py` (already the 008 verifier dependency);
`scripts/release/validate_release.py` copied at install time.

**Storage**: One root-owned JSON state file under `/var/lib/openmedia-updater/`, written
atomically; a root-owned config file. No database.

**Testing**: pytest controlled tests with injected fakes for Docker/Compose, GitHub HTTP,
the verifier subprocess and the Telegram Bot API; network stays disabled by `tests/conftest.py`.
Acceptance in a disposable Lima VM (Ubuntu 24.04, systemd, Docker) against real published
releases, with the dev bot token.

**Target Platform**: The 008 supported hosts: Ubuntu 24.04/26.04 LTS, amd64/arm64, rootful Docker.

**Project Type**: Host CLI plus systemd units, shipped in the repository under `deploy/updater/`.

**Performance Goals**: A check that finds nothing makes one GitHub API call (well within the
60/hour anonymous limit at 2–3 calls/hour). A candidate costs about 25 MB of release assets plus
the image pull.

**Constraints**: Never two pollers per token; never stop the bot while Telegram is unreachable;
token never in logs, argv, errors or state; outbound HTTPS only; no self-update; the Compose file,
settings and credential are never edited except the `OPENMEDIA_IMAGE` line, exactly as 008's
`persist_selected`.

**Scale/Scope**: One server, one token, one operator chat.

## Constitution Check

| Principle | Status |
|---|---|
| I. Social media downloading | Serves "the operation of the downloader": it keeps the deployed bot current. |
| II. Telegram bot interface | Users see no change. The operator receives plain outcome messages from the same bot account; the bot's message handling is untouched. |
| III. Python by default; simplest architecture; extra services need justification | Python stdlib. **Justification for the host component**: the operator is regularly away from the server's network (spec Input), and 008's update needs a privileged local session. A oneshot service on the host's existing service manager is the smallest arrangement that can act without the operator: no daemon, no container, no inbound interface. Recorded in Complexity Tracking. |
| IV. Reuse open source | Watchtower, Diun and similar were evaluated (research R1): none verifies Sigstore attestations against a pinned repository identity, follows digests instead of tags, or rolls back to the last healthy digest. systemd timers and Docker Compose are reused. |
| V. Container deployment | The container and its deployment contract are unchanged; the updater drives the same Compose project. The 008 container verification still gates releases. |
| Credentials | Reuses the 008 token file read-only; no new credential. The chat ID is nonsecret config. |
| No databases/queues/services without requirement | A state file only. |

Post-design re-check: no new violations.

## Project Structure

### Documentation (this feature)

```text
specs/010-automatic-updates/
├── proposal.md          # agreed design input
├── spec.md
├── plan.md              # this file
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── updater-cli.md   # commands, files, config, units, messages, journal
│   └── verify-image.md  # the image-only verifier mode
├── checklists/requirements.md
└── tasks.md
```

### Source Code (repository root)

```text
deploy/updater/
├── openmedia_updater/
│   ├── __init__.py
│   ├── __main__.py      # CLI entry: run, status, pause, resume, clear, install-check
│   ├── versions.py      # semantic version parsing and order
│   ├── releases.py      # anonymous GitHub listing, candidate filter, asset download
│   ├── verify.py        # runs the installed verifier, classifies outcomes
│   ├── compose.py       # env -i Compose wrapper, inspect, persist/confirm selection
│   ├── telegram.py      # getMe probe and sendMessage, token-safe
│   ├── state.py         # state record, atomic writes, lock, pause request
│   └── engine.py        # the check: reconcile, decide, swap, watch, rollback, notify
├── run.py               # path-pinning launcher for `python3 -I`
├── openmedia-updater.service
├── openmedia-updater.timer
└── install.sh           # reviewed install/upgrade/remove helper (operator runs with sudo)

scripts/release/validate_release.py   # gains `verify-image`

tests/unit/test_updater_versions.py
tests/unit/test_updater_state.py
tests/contract/test_updater_releases.py
tests/contract/test_updater_verify.py
tests/contract/test_updater_telegram.py
tests/contract/test_release_policy.py           # verify-image cases added
tests/integration/test_updater_engine.py        # full state machine with fakes
tests/integration/test_updater_reconcile.py     # interruption table
tests/fixtures/updater/                          # fake Docker/Compose, release listings
```

**Structure Decision**: The updater is operator tooling that runs on the host, not part of the
`openmedia` container package, so it lives beside the other deployment files in `deploy/` and
is imported by tests via `sys.path`, the way `scripts/release` is today. It has no dependency on
`src/openmedia`.

## Design

### One check (engine)

1. Take the run lock (non-blocking; another run in progress means exit 0).
2. Flush queued operator messages.
3. **Reconcile** an attempt left in state by an interrupted run (research R6 table).
4. If paused or `manual_attention`: record "skipped", exit.
5. **Ownership check** (FR-018): inspect the Compose service. No running container, or running
   digest ≠ `left.digest`, or saved selection ≠ `left.digest` → pause with reason, message once.
6. List releases; filter candidates (FR-002/003); pick the newest newer one. None → exit.
7. Pause requested → exit before touching anything.
8. Download assets into a fresh root-only work directory; run `verify-image` with the installed
   verifier. Classify (research R4): success / transient (count; message at 6) / rejected.
9. `config --quiet`, `pull`, offline `--check-config` with the candidate override. Failure of
   config or check-config → mark failed, message; pull failure → transient.
10. Probe Telegram (`getMe`). Unreachable → exit, retry next check.
11. Write attempt `phase=swapping` (previous and candidate refs) **before** stopping anything.
12. `stop_selected(previous)`, confirm stopped; `up --wait --wait-timeout 180` for the candidate,
    while probing Telegram; confirm running, healthy, `Config.Image` = candidate.
13. `phase=watching`: every 15 s inspect running/health/restart count and probe Telegram. Watch
    time accrues only while the probe succeeds. Unhealthy counts as failure only after Telegram
    has been reachable for 120 s without a gap (the health check needs up to 3 × 30 s to clear).
    A crash or restart fails immediately. 10 minutes accrued → pass. 2 hours since start → abort
    as interruption.
14. Pass → `phase=persisting`, `persist_selected`, `confirm_selection`, record `left`, prune old
    images, message "updated", clear attempt.
15. Fail → **rollback**: `phase=rolling_back`; stop candidate (confirm); start previous with
    `up --no-build --pull never --force-recreate` and **no** health-gated cleanup; wait until it
    is running (180 s), then monitor 10 minutes for crashes (≥ 3 restarts or not running) →
    `manual_attention`. Persist previous selection, confirm running = selected, record `left`,
    mark candidate failed (or count an interruption), message, clear attempt.

The oneshot runs until the attempt ends (at most about 5 h, `TimeoutStartSec=6h`); the timer cannot start a
second run while it is active.

### Interfaces reused from 008

The Compose wrapper is the guide's `dc()` in Python: `env -i PATH=… OPENMEDIA_IMAGE=<ref> docker
compose --project-name openmedia --env-file /opt/openmedia/deploy.env --file
/opt/openmedia/compose.yaml …`, digest grammar `^ghcr\.io/hman-pro/openmedia@sha256:[0-9a-f]{64}$`.
Persistence is `persist_selected` (atomic same-directory replace, root:root 0600, exactly one
`OPENMEDIA_IMAGE=` line). The deploy file paths are config with these defaults.

### Verifier

`validate_release.py verify-image` (contract `verify-image.md`): same arguments and policy as
`verify`, the same two `gh attestation verify` calls, the same index/child/config/inventory/SBOM
joins, and hashing of every manifest artifact **except** the source and notice archive parts
listed in `source-manifest.json`. Distinct exit codes let the updater classify outcomes.

### Telegram

`https://api.telegram.org/bot<token>/getMe` and `/sendMessage` via `urllib`. The URL is built
in one function and never logged; exceptions are re-raised as a fixed `TelegramError(kind)` with
`from None`. The token is read from the file named by `OPENMEDIA_TOKEN_FILE` in `deploy.env`.

### Install

`install.sh` (operator runs with sudo from a reviewed checkout): copies the package, the verifier
and policy, installs pinned `gh` into `/opt/openmedia/updater/tools/`, writes config with the chat
ID read from a prompt, runs `install-check` (deploy files present, running digest matches a
verified release, test message delivered), clears rejections, then enables the timer. `remove`
disables the timer and deletes updater files; the bot and its selection are untouched.

## Complexity Tracking

| Addition | Why needed | Simpler alternative rejected because |
|---|---|---|
| Host oneshot service + timer | The operator is away when releases appear; updates need local privilege | Manual updates (status quo) leave releases uninstalled; a container updater needs the Docker socket; push deployment needs inbound access and stored credentials |
| `verify-image` mode | Full verify downloads ~2 GB of source archives per release | Skipping verification is unacceptable; source archives do not contribute to runtime trust |
