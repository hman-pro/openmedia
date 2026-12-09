# Research: Files up to 512 MiB through a Local Bot API Server

Sources: the 2026-12-09 spike (spec Assumptions), three research passes on 2026-12-09 (server
source at the pinned commits with a real arm64 build; the 008 release/source policy; the 010
updater), and the cold design review. Server source references are to
`tdlib/telegram-bot-api@5df614c91dab8662cfbb24a501ec89949fdcfebb` (`tba/`) and
`tdlib/td@f10611ee1f03f91ddae8185483a1ccfd3d664668` (`td/`).

## R1. Server version and pin

- **Decision**: pin `tdlib/telegram-bot-api` commit `5df614c91dab8662cfbb24a501ec89949fdcfebb`
  ("Update version to 10.5.", 2026-11-22; Bot API 10.5) and its `td` submodule commit
  `f10611ee1f03f91ddae8185483a1ccfd3d664668` (TDLib 1.8.71).
- **Rationale**: the project publishes no releases or tags; a commit is the only exact pin.
  `--version` prints `Bot API 10.5`.
- **Alternatives**: tracking `master` (not reproducible); the community image (rejected in the
  design).

## R2. How the binary reaches the image

- **Decision**: a separate workflow, `.github/workflows/telegram-bot-api.yml`, compiles the
  pinned sources natively per architecture (ubuntu-24.04 amd64, ubuntu-24.04-arm arm64) inside
  the runtime's own `PYTHON_IMAGE@digest` (Debian bookworm) with only `make git zlib1g-dev
  libssl-dev gperf cmake g++`, strips nothing, and publishes a `FROM scratch` image holding only
  `/telegram-bot-api` to `ghcr.io/hman-pro/openmedia-telegram-bot-api` (multi-arch index,
  build-provenance attestation). The Dockerfile pins it like uv and Deno:
  `ARG TELEGRAM_BOT_API_IMAGE=ghcr.io/hman-pro/openmedia-telegram-bot-api:10.5-5df614c@sha256:…`,
  `FROM ${TELEGRAM_BOT_API_IMAGE} AS telegram-bot-api`, `COPY --from=telegram-bot-api
  /telegram-bot-api /usr/local/bin/telegram-bot-api`.
- **Rationale**: the source policy's `unmanaged` kind needs exact per-platform
  `binary_checksums` (`scripts/release/collect_sources.py:128-134`); a binary compiled on every
  CI run is not byte-reproducible, so it must be built once and pinned. The digest-pinned image
  is the existing uv/Deno precedent (`Dockerfile:4-11`), keeps PR CI from compiling (about
  5 min wall / 3.5 GB per compiler job measured at `-j4`), and needs no new fetch mechanism.
  The workflow triggers on `push` to the feature branch or `main` when its own file changes,
  and on `workflow_dispatch`, so it can run before the first merge.
- **Alternatives**: GitHub release asset + `ADD --checksum` (works, but a new fetch pattern and
  a release that the updater's release listing would have to ignore); compiling in the image
  build (non-reproducible checksums; 20–40 min per PR per arch).

## R3. Source policy, notices and licenses

- **Decision**: one `unmanaged` policy component `telegram-bot-api` (version `10.5`,
  `source_revision` = the commit) with `binary_checksums` for `/usr/local/bin/telegram-bot-api`
  on both platforms; `source_files` = the codeload tarballs of telegram-bot-api and td at their
  exact commits (codeload omits submodules, so td is listed separately) plus the build workflow
  as a build material; `incorporated_sources` edges to the existing Debian `openssl`, `zlib`
  and `gcc-12` sources; `license` "BSL-1.0 plus vendored components"; `embedded_review:
  complete`; free-text `provenance` naming the workflow run and attestation. Add the path to
  `collect_sources.py` (`mapping` ~:91, version prefix ~:65, build list ~:318) and to
  `inventory_probe.py:71`. Regenerate `release/runtime-notices.*` and update the bundle hashes
  in the policy; add a row to `THIRD_PARTY_NOTICES.md`. Extend `publish.audit_pins` to require
  four digest-pinned `ARG …_IMAGE` lines.
- **Licenses at the pins**: telegram-bot-api and td BSL-1.0; linked vendored SQLCipher
  (`td/sqlite/`, SQLite 3.31.0 amalgamation: SQLite public domain, SQLCipher BSD-3-Clause ©
  Zetetic LLC). Build-time only, not linked: `td/td/generate/tl-parser` (GPLv2+ / LGPL-2.1+),
  which ships in the source tarball but not in the binary. Dynamically linked from Debian:
  OpenSSL 3, zlib, libstdc++ (already inventoried as Debian packages).
- **Rationale**: no new policy kind; the edge walk resolves the Debian edges to components
  already present.

## R4. Server flags and output

- **Decision**: `telegram-bot-api --local --http-ip-address=127.0.0.1 --http-port=8081
  --http-stat-port=0 --dir=/tmp/openmedia-bot-api/data --temp-dir=/tmp/openmedia-bot-api/temp
  --verbosity=0 --memory-verbosity=0`, with `TELEGRAM_API_ID`/`TELEGRAM_API_HASH` only in the
  child's environment (`tba/telegram-bot-api.cpp:195-206`), stdin/stdout/stderr to
  `/dev/null`.
- **Rationale**: at verbosity 1–3 the server logs the token (`tba/Query.cpp:61`,
  `tba/Client.cpp:181,9101`, `tba/ClientManager.cpp:130,480-490`); a crash dumps a 1 MiB INFO
  memory log unless `--memory-verbosity=0`; the stats port is unauthenticated, prints tokens and
  changes verbosity (`tba/ClientManager.cpp:195-300`), so it stays off. Discarding all output is
  the only way to guarantee FR-007.
- **Note**: the per-bot directory under `--dir` is named by the token and holds an unencrypted
  auth key (`tba/Client.cpp:9118-9129`). It lives on the container's RAM tmpfs and disappears
  with the container.

## R5. Health in local mode

- **Finding**: once logged in, `getUpdates` is served from the server's own queue and returns
  OK `[]` while Telegram is unreachable (`tba/Client.cpp:18392-18474`); `getMe` is cached
  (`:14406`); there is no client-visible connection flag (`getWebhookInfo`'s
  `last_synchronization_error_date` appears only after a >180 s outage ends).
- **Decision**: in local mode, health records a successful poll only while a separate
  **reachability check** is fresh: every 30 s the bot opens an HTTPS request to
  `https://api.telegram.org/` **without the token** (any HTTP response counts as reachable). Health is
  `last_successful_poll` refreshed only when both the local poll succeeded and the last
  reachability success is under 90 s old. Hosted mode is unchanged.
- **Rationale**: keeps 010's "unreachable → health goes stale" (spec FR-013) with no new
  credential use and no login effect; a token-less request cannot log the bot in to the hosted
  service.
- **Alternatives**: calling a network-bound Bot API method through the server (no method is
  guaranteed uncached); the stats port (unsafe, R4).

## R6. Switching to and from the hosted service

- **Decision**: at every local-mode start, before starting the server's first request, the bot
  calls hosted `logOut` once. OK, or 400 with description "Logged out", is success. 401 is a
  fatal token error. Network errors and 429/5xx retry with a 5 s→60 s backoff while health stays
  not-ready. After success the bot never calls the hosted API again in that process.
- **Rationale**: "logged in on both" splits updates (server README "Moving a bot"); one call per
  start is the minimum. The spike showed hosted calls answer 400 "Logged out" inside the
  lockout.
- **Return to hosted**: no code. A hosted-mode start simply polls; Telegram allows it after its
  lockout (spike: messages flowed at +432 s; plan for 10 min).

## R7. Sending by path, and the file name

- **Finding**: `file:` URIs upload from disk with no copy (`tba/Client.cpp:11341-11348`), up to
  2000 MiB; the server URL-decodes the path (`:11326-11338`), so `Path.as_uri()` round-trips
  non-ASCII names; the recipient sees the **last path component** as the file name and no
  request field overrides it (`td/td/telegram/files/FileManager.cpp:908-924`); the file must not
  change during the upload; the call returns after the send. python-telegram-bot 22.8 turns a
  `Path` into `file://…` when `local_mode=True` and ignores `filename` then
  (`telegram/_utils/files.py:142-154`).
- **Decision**: in local mode, delivery hard-links the validated download to
  `<request dir>/send/<labels.filename>` (same volume, no copy) and passes that `Path`; the
  request directory's cleanup removes both names. Hosted mode keeps today's open-handle
  multipart upload. Covers stay multipart (small).
- **Alternatives**: rename the download (breaks the validated-path checks); multipart in local
  mode (reads up to 512 MiB into memory and copies it to `--temp-dir`).

## R8. Effective cap and rollback-safe settings

- **Decision**: hosted mode keeps `OPENMEDIA_MAX_FILE_BYTES` (≤ 50,000,000) and
  `OPENMEDIA_WORKSPACE_BYTES` exactly. Local mode reads new variables
  `OPENMEDIA_LOCAL_MAX_FILE_BYTES` (default and ceiling 536,870,912) and
  `OPENMEDIA_LOCAL_WORKSPACE_BYTES` (default 2 × cap × `max_workers`, must be ≥ 2 × cap) and
  `OPENMEDIA_LOCAL_WORK_DIR` (default `/var/lib/openmedia/work`, the volume). The shared
  variables keep their hosted meaning, so a pre-011 image on a local-mode host still validates
  (`config.py:152`). Health stays in `OPENMEDIA_WORK_DIR` (the tmpfs) in both modes, so the
  volume never carries health across containers.
- **Hard-coded 50,000,000 sites** that must follow the effective cap: `sources/ytdlp.py:662`
  (adapter default; `min()` at :694), `sources/linkedin.py:283-285`, `sources/__init__.py:365`,
  `workers.py:552`; texts `bot.py:49,56` (help and profile).

## R9. Updater on a local-mode host (amends 010)

- **Finding**: today the updater probes with hosted `getMe` before a swap, during the start wait,
  during the watch and while checking a rollback (`engine.py:228,315,343,459`), and sends
  notices with hosted `sendMessage` (`telegram.py:18,55,86`; outbox `state.py:19,104-119`).
  Replacing the probe with the bot's own health would erase 010's outage-vs-broken distinction
  (a broken release would be retried forever; the watch could never judge it).
- **Decision** (maintainer ruling, amends spec FR-015's first sentence):
  - Local mode = either `<deploy_dir>/telegram-api/api_id` or `api_hash` exists (checked on
    every Telegram operation, never opened, path fixed in code).
  - **Reachability** in local mode = a token-less HTTPS request to `https://api.telegram.org/`
    succeeds (any HTTP response). Container health keeps judging the release exactly as 010
    does.
  - **Notices** in local mode go through the running bot: `docker compose exec -T openmedia
    python -m openmedia --send-notice <chat_id>` with the text on stdin; the bot sends it
    through its own server. If no 011+ bot is running (mid-swap, pre-011 rollback target), the
    send fails and the notice stays in the 010 outbox (20 most recent).
  - Without the files the updater is byte-for-byte 010.
- **Rationale**: FR-014 holds (no hosted call with the credential); 010's judgement is kept; no
  port is published, so the server stays reachable only inside the container.
- **Alternatives**: publish 127.0.0.1:8081 on the host (needs the server on the container's
  0.0.0.0 and a compose port); judge by health (above).

## R10. Workspace volume and memory

- **Decision**: compose gains a named volume `openmedia-work` at `/var/lib/openmedia/work`; the
  image creates that directory owned by 10001 (a named volume inherits it). Local mode sweeps it
  at start like today's work dir. Memory: by-path delivery keeps the bot's RSS flat; the server
  is ~100–200 MB; `mem_limit: 2g` stays.

## R11. Credential files and compose

- **Decision**: the operator creates `/opt/openmedia/telegram-api/api_id` and `api_hash`
  (root:10001 0640, like the token secret) and the host compose bind-mounts that directory
  read-only at `/run/openmedia/telegram-api`. Compose `secrets:` is not used: a missing secret
  file fails `docker compose up`. The bundled `deploy/compose.yaml` ships the volume and the
  mount, with the host directory created empty by the install steps, so a host without the
  files starts in hosted mode. The bot reads `OPENMEDIA_TELEGRAM_API_DIR` (default
  `/run/openmedia/telegram-api`); absent directory or both files absent = hosted.
- **Validation**: `api_id` is 1–10 ASCII digits, `api_hash` 32 lowercase hex, each file ≤ 128
  bytes, regular, one optional trailing newline; errors name the file, never the value.

## R12. Server supervision

- **Decision**: an asyncio-owned child process started before polling; readiness = TCP connect
  to 127.0.0.1:8081 within 30 s; SIGTERM on shutdown with 5 s then SIGKILL (inside the 20 s
  shutdown budget); if it exits, the bot logs one fixed line `openmedia: bot api server exited
  (code N)`, waits until 60 s have passed since the server started, then exits non-zero.
- **Rationale**: FR-008; the server limits new instances to 20/min per IP
  (`tba/ClientManager.cpp:107-124`) and Telegram login floods return 429; 60 s keeps restarts
  well inside both.
