# Tasks: Files up to 512 MiB through a Local Bot API Server

**Input**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/](contracts/), [quickstart.md](quickstart.md)

Tests are written first in each task and must fail before the change. `[P]` = no file overlap
with the other `[P]` tasks of the same phase. One commit per phase: `feat(011): phase N <name>`.

## Phase 1: Setup — server build pipeline

- [ ] T001 `.github/workflows/telegram-bot-api.yml` per contracts/server-build.md (build matrix in
  `PYTHON_IMAGE@digest`, pinned codeload tarballs with sha256, `--version` check, scratch image
  per arch, index, attestation, summary with digests and binary sha256). Only reviewed action
  pins; job-scoped permissions. Controlled test `tests/contract/test_server_build.py`: workflow
  uses only reviewed pins, pins both commits and both tarball sha256, never `pull_request*`
  triggers, `publish.audit_pins()` still passes.
- [ ] T002 Extend `scripts/release/publish.py` `audit_pins` to require four digest-pinned
  `ARG (PYTHON|UV|DENO|TELEGRAM_BOT_API)_IMAGE` lines; test in `tests/contract/test_server_build.py`
  (fails on a tag-only `TELEGRAM_BOT_API_IMAGE`). (The Dockerfile ARG lands in T013 once the
  workflow has produced the digest.)

## Phase 2: Foundational — mode, settings, effective cap

- [ ] T003 `src/openmedia/config.py`: `DeliveryMode`, `TelegramApiCredential` (repr-safe), credential
  file loader (rules in data-model), mode selection, local settings (`OPENMEDIA_TELEGRAM_API_DIR`,
  `OPENMEDIA_LOCAL_MAX_FILE_BYTES`, `OPENMEDIA_LOCAL_WORKSPACE_BYTES`, `OPENMEDIA_LOCAL_WORK_DIR`),
  `health_path` always `OPENMEDIA_WORK_DIR/.openmedia-health.json`; hosted mode identical. Tests
  `tests/unit/test_config_local_mode.py`: every error text of contracts/local-runtime.md, no value
  in any error or `repr`, hosted defaults unchanged, local defaults (cap 536870912, workspace
  2×cap×workers), ceiling, a pre-011-style env (only shared variables at hosted values) with
  credential files → local mode valid; shared `OPENMEDIA_MAX_FILE_BYTES=536870912` still rejected.
- [ ] T004 [P] Effective cap everywhere: `sources/ytdlp.py` adapter uses `request.output_limit`
  (no 50,000,000 default), `sources/linkedin.py` uses the request's limit and formats the reason
  from it, `sources/__init__.py` and `workers.py` defaults removed or derived from the request.
  Tests: a 60 MB LinkedIn image and a 300 MB yt-dlp option are selectable at the local cap and
  excluded at 50,000,000; `grep` test that no `50_000_000`/`50000000` remains in `src/` outside
  `config.py`.
- [ ] T005 [P] `src/openmedia/bot.py`: help and description texts built from the effective cap
  (contracts/local-runtime.md "Texts"); `register_handlers`/`publish_profile` take the cap. Update
  `tests/contract/test_bot_preview.py`/`test_bot_errors.py`: hosted texts byte-identical to today;
  local texts say 512 MB; description ≤ 512 chars.

## Phase 3: US1 — a long video's audio arrives (P1) 🎯 MVP

- [ ] T006 `src/openmedia/bot_api_server.py`: `BotApiServer` (argv/env exactly per contract,
  output to `/dev/null`, readiness by TCP accept within 30 s, SIGTERM→5 s→SIGKILL, exit watcher
  with the 60 s floor and the fixed console line), `hosted_log_out(token)` (success/fatal/retry
  rules), `Reachability` (30 s HEAD loop, no redirects, `last_reachable`). Tests
  `tests/unit/test_bot_api_server.py` with a fake executable (a tiny Python script on PATH that
  records argv/env and listens on a port): argv/env exact, no token in argv/env/output, readiness
  timeout, exit → fixed line + 60 s floor (fake clock), logOut 200/400 "Logged out"/401/429/network
  (fake HTTP), reachability fresh/stale.
- [ ] T007 `src/openmedia/__main__.py` wiring: local mode starts the server, logs out, builds the
  bot with `base_url`/`base_file_url`/`local_mode=True`; `HealthTrackingBot` refreshes health only
  while reachability is fresh in local mode; health file at `settings.health_path`;
  `--check-config` prints the delivery line and checks `telegram-bot-api` on PATH without starting
  it; `--healthcheck` unchanged. Tests `tests/integration/test_local_mode_runtime.py` against a fake
  local Bot API HTTP server on loopback (conftest: allow `127.0.0.1` for that fixture only):
  getUpdates goes to the fake, logOut happens once before polling, stale reachability blocks
  health, hosted mode never starts a server.
- [ ] T008 `src/openmedia/delivery.py`: local mode hard-links to `<request dir>/send/<filename>` and
  passes the `Path`; hosted unchanged. Tests `tests/unit/test_delivery_local.py`: the request body
  carries `file://…/send/<percent-encoded title>.<ext>` for video/audio/document/photo, no
  multipart media part, covers still multipart, bytes unchanged (inode equal), link failure →
  `local_file`, hosted still multipart.
- [ ] T009 [P] `tests/integration/test_download_flow.py`: a 184 MB-listed audio option of a
  10,784 s video is offered and delivered in local mode (fake transport), and is `too_large` in
  hosted mode.

## Phase 4: US2 — turning the feature on and off (P2)

- [ ] T010 `Dockerfile`: `/var/lib/openmedia/work` owned by 10001; `OPENMEDIA_LOCAL_WORK_DIR`
  default; (server stage in T013). `deploy/compose.yaml`: named volume `openmedia-work` at
  `/var/lib/openmedia/work`, bind `${OPENMEDIA_TELEGRAM_API_HOST_DIR:-/opt/openmedia/telegram-api}`
  → `/run/openmedia/telegram-api:ro`; `deploy/deploy.env.example` documents the local variables.
  Test (`tests/contract/test_deploy_files.py` or existing): compose renders with the directory
  empty; no Compose `secrets:` entry for the credential; shared variables keep hosted defaults.
- [ ] T011 [P] `deploy/README.md`: turn on (pause updater, my.telegram.org app, create
  `/opt/openmedia/telegram-api/{api_id,api_hash}` root:10001 0640, volume, restart, resume), turn
  off (remove files, restart, up to 10 min), volume sizing (2 × cap × workers), reinstall the
  updater once for 011.
- [ ] T012 [P] `scripts/dev.sh`: local mode when the keyring has `openmedia-api-id` and
  `openmedia-api-hash` and `telegram-bot-api` is on PATH — writes them to a `mktemp -d` 0700
  directory removed on exit, sets `OPENMEDIA_TELEGRAM_API_DIR`; otherwise hosted. Never echoes
  values.

## Phase 5: US3 — the updater in local mode (P3)

- [ ] T013 Pin the published server image in `Dockerfile` (`ARG TELEGRAM_BOT_API_IMAGE=…@sha256`,
  stage, `COPY`, `--version` in the `RUN` check) using the digest from the T001 run.
- [ ] T014 `--send-notice <chat_id>` in `src/openmedia/__main__.py` per contract. Tests in
  `tests/integration/test_send_notice.py`: local mode posts to the fake loopback server, hosted
  posts to the hosted URL (fake), stdin limit, exit codes, nothing printed but the fixed failure
  line.
- [ ] T015 `deploy/updater/openmedia_updater/`: `Deployment.local_mode()` (`compose.py`),
  `telegram.py` local branch (token-less HEAD probe, proxies ignored; `send` via
  `compose exec -T openmedia python -m openmedia --send-notice <chat_id>`), `status` line,
  install-check message. Tests: `tests/contract/test_updater_telegram.py` (no token request in
  local mode, either file triggers it, proxies ignored), `tests/integration/test_updater_engine.py`
  local-mode copies of the reachability cases (broken release still ends `failed`, outage still
  `outage`, notices held across the swap and flushed next run), `test_updater_cli.py`
  (install-check local). `tests/fixtures/updater/fakes.py` gains the mode.

## Phase 6: Polish — release policy, smoke, records

- [ ] T016 Release policy: `release/source-policy.json` component (research R3) with the T001
  checksums; `collect_sources.py` mapping/version/build list; `inventory_probe.py`; regenerate
  `release/runtime-notices.*` and the policy bundle hashes; `THIRD_PARTY_NOTICES.md` row. Test:
  policy checksums = collector mapping path = Dockerfile ARG image (`test_server_build.py`).
- [ ] T017 `scripts/smoke-container.sh` + `tests/fixtures/deployment/probe.py`: writable workspace
  volume, `telegram-bot-api --version`, still `--network none`, read-only elsewhere.
- [ ] T018 Records: amend 001 (cap), 003 (help text), 008 (configuration, release inputs), 010
  (`spec.md` clarification/FR-008/FR-010, `contracts/updater-cli.md`) with pointers to 011;
  CLAUDE.md "Local Bot API server (011)" section and the delivery-cap bullet; `validation.md` with
  controlled results and the operator-run checks still open.
- [ ] T019 Full suite, ruff/pyright if configured, fresh whole-branch review, fixes, push, PR,
  CI watch.

## Dependencies

T001 → (operator approves publishing; push; workflow run) → T013, T016. T003 → T004–T009,
T014. T006 → T007 → T008/T014. T015 depends on T014's CLI shape. Phases 2–5 can proceed before the
workflow run; T013/T016/T017 need its digest.
