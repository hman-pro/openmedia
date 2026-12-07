# Tasks: Automatic Server Updates with Rollback

**Input**: design documents in `specs/010-automatic-updates/`: spec, plan, research,
data-model, contracts and quickstart.

**Tests**: required. Write each story's controlled tests first and see them fail, then
implement. Network and Docker stay out of controlled tests (fakes only).

**Organization**: by user story. One commit per phase: `feat(010): phase N <name>`.

## Phase 1: Setup

- [X] T001 Create `deploy/updater/` with the package skeleton (`openmedia_updater/__init__.py`,
  `__main__.py`), `run.py` launcher, and `tests/fixtures/updater/` with a `FakeDocker` (records
  Compose/inspect calls, scripted container states, restart counts, health sequences), a
  `FakeGitHub` (listing pages and asset bytes), a `FakeVerifier` and a `FakeTelegram`. Add a
  `tests/conftest.py`-compatible import path helper like the release tests use.

## Phase 2: Foundational (blocks all stories)

- [X] T002 [P] `versions.py`: parse and order versions per data-model "Version"; tests in
  `tests/unit/test_updater_versions.py` (preview.10 > preview.9, stable > preview, leading zeros
  and build metadata refused, `sources-` refused).
- [X] T003 [P] `state.py`: UpdaterState load/validate/atomic save (0600, same-dir replace,
  fsync), `flock` run lock, outbox truncation to 20, unknown schema refused; tests in
  `tests/unit/test_updater_state.py`.
- [X] T004 [P] `compose.py`: the `env -i` Compose wrapper, digest grammar, `inspect` (running,
  health, restart count, `Config.Image`), `stop_selected`, `up_candidate` (wait 180),
  `up_previous` (no health-gated cleanup), `check_config`, `pull`, `persist_selected`
  (008 algorithm), `confirm_selection`, `prune_images`, deploy.env reader for
  `OPENMEDIA_IMAGE`/`OPENMEDIA_TOKEN_FILE`; tests in `tests/contract/test_updater_compose.py`
  with a fake runner asserting exact argv and the empty environment.
- [X] T005 [P] `telegram.py`: `probe()` (`getMe`) and `send(chat_id, text)`; token read from the
  token file; fixed `TelegramError` kinds; no URL or token in exceptions, `repr` or logs; tests in
  `tests/contract/test_updater_telegram.py` with an injected opener.
- [X] T006 `validate_release.py verify-image` per contracts/verify-image.md, with exit codes 2/3/4
  for the new command; tests in `tests/contract/test_release_policy.py` using the signed-boundary
  fixture: verifies without source parts present, rejects tampered index/manifest/SBOM/
  inventory, rejects a source part rebound in `source-manifest.json`, makes the same gh calls as
  `verify`; existing `verify` tests unchanged.

**Checkpoint**: building blocks ready; nothing scheduled yet.

## Phase 3: User Story 1 - A new release installs itself (P1) 🎯 MVP

- [X] T007 [US1] `releases.py`: anonymous listing, candidate filter (draft, immutable, title,
  tag shape, `sources-`), newest newer than `left`, skip failed/rejected; asset download with
  host allowlist, size limits and timeouts into a 0700 directory. Tests in
  `tests/contract/test_updater_releases.py`.
- [X] T008 [US1] `verify.py`: run the installed verifier as `python3 -I validate_release.py
  verify-image` with the pinned `gh` on PATH and `HOME` under the state dir; classify per research
  R4 (re-download once on exit 3, TUF CDN probe on exit 4). Tests in
  `tests/contract/test_updater_verify.py`.
- [X] T009 [US1] `engine.py` happy path: lock, flush outbox, ownership check, candidate, verify,
  config/pull/check-config, Telegram probe, attempt record before stopping, stop previous,
  start candidate, watch with accrual (injected clock and sleeper), persist, confirm, prune,
  "updated" message. Integration tests in `tests/integration/test_updater_engine.py`: nothing new
  (no calls beyond listing, no message), newest of two, draft/incomplete ignored, rejected
  signature (one message, never installed, not retried), transient failures counted with one
  message at 6, Telegram unreachable before swap (nothing stopped), check-config failure (failed,
  bot untouched).
- [X] T010 [US1] `__main__.py` commands `run`, `run --dry-run`, `status`, `install-check`
  (deploy files, token file, running digest ↔ verified release sets `left`, test message,
  clears rejections). Tests in `tests/integration/test_updater_engine.py`.

**Checkpoint**: a newer verified release installs itself and the operator is told.

## Phase 4: User Story 2 - Automatic rollback (P2)

- [X] T011 [US2] Engine rollback: failure during start wait (Telegram reachable) → failed;
  outage during start wait → `outage`; crash/restart/unhealthy-after-120 s-reachable during the
  watch → failed; outage pauses accrual; 2 h cap; previous started without health-gated cleanup,
  left running when unhealthy; ≥3 restarts or not running in 180 s → `manual_attention`;
  selection persisted to previous; messages. Tests in `tests/integration/test_updater_engine.py`.
- [X] T012 [US2] Reconcile table (research R6) for `swapping`, `watching`, `rolling_back`,
  `persisting`; interruption counting with failure at 2. Tests in
  `tests/integration/test_updater_reconcile.py`, including "bot stopped by an interrupted swap is
  restored, not treated as an operator stop".

**Checkpoint**: a broken or interrupted release always ends with a known version running.

## Phase 5: User Story 3 - The operator stays in control (P3)

- [X] T013 [US3] Ownership pause (stopped bot, different running digest, changed selection),
  `pause [--wait]` with `pause_requested` honoured at the pre-swap safe point, `resume` (refused
  unless running = selected and verified), `clear`, `clear-attention`, unknown-image starting
  state. Tests in `tests/integration/test_updater_engine.py`.
- [X] T014 [US3] `install.sh` (`install`, `upgrade`, `remove`) and the systemd units per
  contracts/updater-cli.md; a controlled test that parses the units (timer values, oneshot,
  timeout, `HOME`) and checks `install.sh` with `bash -n` and for forbidden patterns (token
  echo, `set -x`).

## Phase 6: Polish and cross-cutting

- [X] T015 [P] Token and chat-ID redaction sweep test: run every engine path with a sentinel token
  and chat ID; assert neither appears in captured stdout/stderr, state file, exceptions, or
  message texts (chat ID only as the send target).
- [X] T016 [P] Docs: `deploy/README.md` "Automatic updates" section (install, chat test, status,
  pause/resume, clear, journal, remove); pause/resume steps in the manual update, rollback,
  rotation, migration and removal procedures; correct `:23` and `:417`. Amend 008 `spec.md`
  (FR-012, Assumptions) and `follow-up.md`; add a "Automatic updates (010)" section to
  `CLAUDE.md`; README overview mention.
- [X] T017 Run the full controlled suite and `uv build`. VM acceptance per quickstart (all
  steps). Record in `specs/010-automatic-updates/validation.md`.
- [ ] T018 Code review: a fresh reviewer reads the diff against the spec and contracts. Fix
  findings, re-run suites, push, open the PR and watch CI.

## Dependencies

- Setup → Foundational (T002–T006 parallel) → US1 (T007 → T008 → T009 → T010) → US2 (T011 →
  T012) → US3 (T013, T014) → Polish (T015–T018).
- T009 needs T002–T005, T007, T008. T006 is needed by T017 (real verifier in the VM).

## Analysis (2026-12-07)

| Requirement | Tasks |
|---|---|
| FR-001 | T014 (timer), T007 (anonymous) |
| FR-002, FR-003 | T002, T007 |
| FR-004, FR-005, FR-006 | T006, T008 |
| FR-007, FR-008, FR-009 | T009 |
| FR-010, FR-011 | T009, T011 |
| FR-012 | T004 |
| FR-013 – FR-016 | T011 |
| FR-017 | T012 |
| FR-018 – FR-021 | T013, T003 (one run at a time) |
| FR-022 | T010, T014 |
| FR-023 – FR-025 | T003, T005, T009, T011, T013 |
| FR-026, FR-027 | T005, T015, T014 |
| FR-028 | T004, T009 |
| FR-029, FR-030 | T016 |
| SC-001 – SC-007 | T017 (VM), T015 (SC-007) |

Findings:
- Fixed before implementation: the spec's "watch may span several checks" became one run that
  lasts until the attempt ends (plan "One check"); FR-010's cap still holds and reconcile is
  simpler. Interrupted watches roll back instead of resuming (research R6), which FR-017 allows.
- Ruling: outage aborts and the 2 h cap are not counted as interruptions toward FR-017's
  "interrupted twice"; only crash or reboot interruptions count (data-model transitions).
- Constitution: the host component is justified in plan Complexity Tracking; no conflicts.
- No unmapped tasks; terminology matches the spec ("selection", "watch", "manual attention").
