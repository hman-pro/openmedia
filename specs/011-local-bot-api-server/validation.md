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

## Operator-run checks

Quickstart live steps use the dev bot (a different bot from production) and the Keychain
credential; updater steps need a Lima VM or the production host. On 2026-12-10 the checks marked
PASS or PARTIAL ran on the production host instead, after local mode was switched on there at
14:28 UTC (preview.12, digest `sha256:6f228284…b5a7`, credential reused from the Keychain).

| Check | Source | Status |
|---|---|---|
| L1 `scripts/dev.sh` shows `delivery=local (max 536870912 bytes)` | quickstart live 1 | PASS on production 2026-12-10, not through `scripts/dev.sh`: `--check-config` in the running container printed `delivery=local (max 536870912 bytes)`, with the `telegram-bot-api` child running and the container healthy |
| L2 `js6zXgxk0cQ` audio arrives byte-identical in under 3 minutes (SC-001) | quickstart live 2 | PARTIAL 2026-12-10 on production: the 3-hour video's `Audio only` (over 50 MB) arrived through local mode, first on preview.12 as an Opus WebM document, then on preview.14 as M4A playing in Telegram's music player. Byte identity and elapsed time were not measured |
| L3 e2e suite against the dev bot in local mode | quickstart live 3 | OPEN |
| L4 Telegram blocked 3 minutes: `--healthcheck` stale within about 2 minutes, healthy after restore (FR-013) | quickstart live 4 | OPEN |
| L5 credential removed, hosted mode reaches Telegram within 10 minutes (SC-005) | quickstart live 5 | OPEN |
| U1 `openmedia-updater status` shows `telegram: local` | quickstart updater 1 | PASS on production 2026-12-10: status `telegram: local`; a manual check at about 14:33 UTC ended `outcome=up_to_date` |
| U2 newer release is installed and one message arrives through `--send-notice` | quickstart updater 2 | PASS on production 2026-12-10: the timer run at 20:45 UTC verified preview.14, watched it 10 minutes, logged `updated previous=v0.1.0-preview.12 version=v0.1.0-preview.14` and `message outcome=sent kind=updated` at 20:56 UTC; the operator confirmed the message arrived |
| U3 host capture: no `api.telegram.org` request carries the token (SC-004) | quickstart updater 3 | OPEN |
| Image: `docker build`, `scripts/smoke-container.sh` (`Bot API 10.5`, volume, tmpfs, read-only) | quickstart image | PASS arm64 on the maintainer's Mac 2026-12-09 (image sha256:823bd983…52ff); `--check-config` with credential files → `delivery=local (max 536870912 bytes)`. amd64: PR CI native job |

## CI and image build

- Server build workflow run 48340099032 (2026-12-09): build amd64 + arm64 and publish succeeded; index `ghcr.io/hman-pro/openmedia-telegram-bot-api:10.5-5df614c@sha256:0bd73df76616207ac18bd8c7c29b1d846abfb40fffbb487fa6b32a82b53d76f7`, attested. Binary sha256 amd64 `9a613e66…a220`, arm64 `965931d0…a8a5` (arm64 re-checked from the pulled image). Earlier runs 48332991204 (version check judged by exit code) and 48336092885 (push-by-digest unsupported on the docker driver) failed and were fixed. The published binary prints its version on stderr with exit 0.
- Pull request CI: PR #8 green on head `0d629f6`; merged 2026-12-09 as `f4eaeb5`.
- Release: `v0.1.0-preview.12` (run 48365189996, 2026-12-09) passed its checks and published both architectures; index `sha256:6f228284…b5a7`. `v0.1.0-preview.14` (run 48627292079, 2026-12-10), index `sha256:cca92b8e…748e`.
