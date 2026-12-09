# Validation record

Implementation validation evidence for feature `011-local-bot-api-server`. Each section records
what was actually run, not what is expected to work.

---

## Controlled suite

**Date**: 2026-12-09, branch `011-local-bot-api-server` at `84a6f0a` plus the T018 record edits.

`uv run pytest -q` (network disabled by `conftest`): rc=0, `1729 passed, 38 deselected,
1 xfailed, 35 warnings in 10.69s`. The 38 deselected are the opt-in `live` tests. The warnings are
python-telegram-bot's `retry_after` deprecation notice. T016, T017 and T019 were not yet done when
this was run; rerun at T019.

## Spike evidence (2026-12-09)

Recorded in `spec.md` Assumptions and `research.md`; not re-run here.

| Finding | Evidence |
|---|---|
| Local-mode server accepts large uploads by local path | 536,870,000 bytes delivered on 2026-12-09 |
| A 512 MiB file arrives well inside the 600 s deadline | about 1 minute (SC-002) |
| Returning to the hosted service after `logOut` | messages flowed at +432 s; Telegram documents up to 10 minutes (SC-005) |
| Hosted calls during the lockout | answer 400 "Logged out" (research R6) |
| Server memory | about 100-200 MB (spec Assumptions) |

## Operator-run checks still OPEN

Quickstart live steps use the dev bot (a different bot from production) and the Keychain
credential; updater steps need a Lima VM or the production host.

| Check | Source | Status |
|---|---|---|
| L1 `scripts/dev.sh` shows `delivery=local (max 536870912 bytes)` | quickstart live 1 | OPEN |
| L2 `js6zXgxk0cQ` audio arrives byte-identical in under 3 minutes (SC-001) | quickstart live 2 | OPEN |
| L3 e2e suite against the dev bot in local mode | quickstart live 3 | OPEN |
| L4 Telegram blocked 3 minutes: `--healthcheck` stale within about 2 minutes, healthy after restore (FR-013) | quickstart live 4 | OPEN |
| L5 credential removed, hosted mode reaches Telegram within 10 minutes (SC-005) | quickstart live 5 | OPEN |
| U1 `openmedia-updater status` shows `telegram: local` | quickstart updater 1 | OPEN |
| U2 newer release is installed and one message arrives through `--send-notice` | quickstart updater 2 | OPEN |
| U3 host capture: no `api.telegram.org` request carries the token (SC-004) | quickstart updater 3 | OPEN |
| Image: `docker build`, `scripts/smoke-container.sh` (`Bot API 10.5`, volume, tmpfs, read-only) | quickstart image | OPEN (T017) |

## CI and image build

- Server build workflow (`telegram-bot-api.yml`) run and published index digest: pending.
- Pull request CI: pending.
- Release image build and smoke on both architectures: pending.
