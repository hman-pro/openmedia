# Implementation Plan: Files up to 512 MiB through a Local Bot API Server

**Branch**: `011-local-bot-api-server` | **Date**: 2026-12-09 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/011-local-bot-api-server/spec.md`, design input
[2026-12-09-local-bot-api-server-design.md](../../docs/superpowers/specs/2026-12-09-local-bot-api-server-design.md),
research [research.md](research.md).

## Summary

When the operator provides a Telegram `api_id`/`api_hash`, the bot starts Telegram's own Bot API
server (`tdlib/telegram-bot-api --local`, pinned commit, built once by a dedicated workflow and
shipped inside the existing image) as a child process on `127.0.0.1:8081`, logs out of the hosted
service once, and points python-telegram-bot at the child. Media then travels by file path
(hard-linked under the title name) instead of multipart, and the effective cap becomes
536,870,912 bytes with a disk-backed workspace. Without the credential nothing changes. The
updater learns local mode: it stops calling the hosted Bot API with the token, checks
reachability without the token, and sends notices through the running bot
(`docker compose exec … --send-notice`).

## Technical Context

**Language/Version**: Python 3.13 (bot, unchanged); host Python 3.11+ stdlib (updater,
unchanged); C++ server binary built from pinned sources (not our code).

**Primary Dependencies**: python-telegram-bot 22.8 (`base_url`, `local_mode`), httpx (already
present via PTB) for the token-less reachability check; `tdlib/telegram-bot-api@5df614c` with
`tdlib/td@f10611e` (BSL-1.0; vendored SQLCipher BSD-3-Clause); Debian `libssl3`, `zlib1g`,
`libstdc++6` from the base image.

**Storage**: A named Docker volume for the local-mode workspace; the server's own data on the
existing tmpfs. No database.

**Testing**: pytest controlled tests: a fake local Bot API server on loopback (conftest network
block extended to allow `127.0.0.1` only for that fixture), a fake child process, updater fakes
with a mode; smoke test of the image (`--version`, volume layout); live/e2e: the operator runs the
spike-style check against the shipped binary with the dev bot.

**Target Platform**: The 008 hosts (Ubuntu 24.04/26.04, amd64/arm64, rootful Docker).

**Project Type**: Bot runtime + deployment + release pipeline + host updater.

**Performance Goals**: 512 MiB delivered within the fixed 600 s download-and-send deadline (spike:
~31 s upload, ~26 MB/s download).

**Constraints**: One container; deadlines fixed; byte-for-byte; token/api_hash never in output or
argv; server output discarded; no hosted call with the token from the updater in local mode; a
pre-011 image must start on a local-mode host's compose/env; PR CI never compiles the server.

**Scale/Scope**: One server, one bot, two workers.

## Constitution Check

| Principle | Status |
|---|---|
| I. Social media downloading | Serves delivery: files up to 512 MiB reach the person. |
| II. Telegram bot interface | Users see more choices and a 512 MB limit in help; download logic stays separate from message handling. |
| III. Python; simplest architecture; extra services need justification | **Justification for the second process**: Telegram's hosted Bot API refuses uploads over 50 MB; only its own local server lifts that, and it ships only as C++ source. It runs as a child inside the one container (no second container, image or digest), on loopback only. Simpler alternatives (splitting files; a separate image; a community image) were rejected in the design. |
| IV. Reuse open source | Reuses Telegram's own server unchanged; license and version recorded (research R1, R3). |
| V. Container deployment | Same image; the credential is runtime configuration in files; the image check runs `telegram-bot-api --version`; smoke test extended. |
| Limits | Hosted 50,000,000 B; local 536,870,912 B (operator may lower); users see "Too large to send" as today. |
| Timeouts/concurrency/temp storage | Deadlines unchanged; workers unchanged; local workspace volume sized 2 × cap × workers; cleanup unchanged (request directories removed on success, failure and sweep). |
| Secrets | Token and api_hash only in the child's environment and files; server output discarded; stats port off. |
| Validation | Controlled tests + smoke + operator-run live check (quickstart). |

Post-design re-check: no violations; the only exception is the justified second process.

## Project Structure

### Documentation (this feature)

```text
specs/011-local-bot-api-server/
├── plan.md  research.md  data-model.md  quickstart.md  tasks.md  validation.md
├── contracts/
│   ├── local-runtime.md      # mode selection, settings, server child, health, delivery, --send-notice
│   ├── updater-local-mode.md # amendment to 010
│   └── server-build.md       # build workflow, pin, policy entry, image layout
└── checklists/requirements.md
```

### Source Code (repository root)

```text
src/openmedia/
├── config.py          # mode selection, local settings, credential files (R8, R11)
├── bot_api_server.py  # NEW: child process supervision, logOut, reachability (R4-R6, R12)
├── __main__.py        # wiring: base_url/local_mode, health gating, --send-notice
├── delivery.py        # by-path send with hard link (R7)
├── bot.py             # help/profile texts from the effective cap
├── sources/{ytdlp,linkedin,__init__}.py, workers.py   # effective cap, no literal 50_000_000
deploy/
├── compose.yaml, deploy.env.example, README.md       # volume, credential mount, guide
└── updater/openmedia_updater/{telegram,engine,compose,__main__}.py  # local mode (R9)
Dockerfile                                            # pinned server image stage, work dir
.github/workflows/telegram-bot-api.yml                # NEW: build + publish + attest
release/source-policy.json, runtime-notices.*         # component + notices (R3)
scripts/release/{collect_sources,inventory_probe,publish}.py
scripts/{smoke-container.sh,dev.sh}, tests/fixtures/deployment/probe.py
tests/unit|contract|integration/...                   # see tasks
```

**Structure Decision**: one new bot module (`bot_api_server.py`) owns everything about the child
server so `__main__.py` only wires it; the updater change stays inside its existing modules.

## Phasing

1. **Setup**: build workflow + pin (needs a GitHub run; the operator approves publishing the
   server image before the first push that triggers it).
2. **Foundational**: config/mode, effective cap plumbing, texts.
3. **US1** (P1): server child, logOut, health, by-path delivery, image + compose + volume.
4. **US2** (P2): opt-in/opt-out, rollback compatibility, deploy guide, dev.sh.
5. **US3** (P3): updater local mode, `--send-notice`.
6. **Polish**: release policy/notices, smoke, docs/contracts amendments (001/003/008/010),
   validation record.

## Complexity Tracking

| Violation | Why needed | Simpler alternative rejected because |
|---|---|---|
| Second process in the container | Only Telegram's local server lifts the 50 MB upload limit | Splitting files breaks "one choice = one file"; a second image doubles the updater's work; a community image breaks matching sources |
| New pinned image input (4th `ARG …_IMAGE`) | Binary must be byte-stable for the source policy | Compiling per build is non-reproducible and slow |
