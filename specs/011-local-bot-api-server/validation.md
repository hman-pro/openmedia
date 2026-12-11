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
14:28 UTC (preview.12, digest `sha256:6f228284…b5a7`, credential reused from the Keychain). On 2026-12-11 the remaining checks ran: L2, L3 and U3 on production, L4 and L5 on the maintainer's Mac with the production image and the dev bot.

| Check | Source | Status |
|---|---|---|
| L1 `scripts/dev.sh` shows `delivery=local (max 536870912 bytes)` | quickstart live 1 | PASS on production 2026-12-10, not through `scripts/dev.sh`: `--check-config` in the running container printed `delivery=local (max 536870912 bytes)`, with the `telegram-bot-api` child running and the container healthy |
| L2 `js6zXgxk0cQ` audio arrives byte-identical in under 3 minutes (SC-001) | quickstart live 2 | PASS on production 2026-12-11 (preview.14): `Audio only` as M4A, 174,523,685 bytes, sha256 `c7791409…d5ff20` equal to a `yt-dlp -f 140` reference download; 14.9 s from the tap to confirmed delivery (request at 07:30 UTC). On 2026-12-10 it had already arrived (preview.12 as an Opus WebM document, preview.14 as M4A in the music player) without bytes or time measured |
| L3 e2e suite against the dev bot in local mode | quickstart live 3 | PASS 2026-12-11 against the production bot in local mode instead (preview.14, `OPENMEDIA_E2E_TARGET=prod`): 20 passed, 3 failed, 1 skipped (the 15-minute expiry case) in 7 min 46 s. Two failures were stale expectations, fixed in this change: `Audio only` M4A now arrives as audio (PR #9), and the over-50 MB video now gets a card under the 512 MiB cap. `linkedin-image` failed once with `invalid_source_response` at checking and passed on rerun, as did the LinkedIn live source checks |
| L4 Telegram blocked 3 minutes: `--healthcheck` stale within about 2 minutes, healthy after restore (FR-013) | quickstart live 4 | PASS 2026-12-11 on the maintainer's Mac: production image preview.14 (`sha256:cca92b8e…748e`) with the dev bot, started from a copy of `deploy/compose.yaml`; the container's network was disconnected for 180 s (all traffic, a superset of Telegram). `--healthcheck` failed after 80 s, passed again 34 s after the network returned; restart count 0 |
| L5 credential removed, hosted mode reaches Telegram within 10 minutes (SC-005) | quickstart live 5 | PASS 2026-12-11, same setup, right after L4: stopped, `api_id`/`api_hash` removed, started; `--check-config` printed `delivery=hosted (max 50000000 bytes)` and `--healthcheck` passed after 17 s |
| U1 `openmedia-updater status` shows `telegram: local` | quickstart updater 1 | PASS on production 2026-12-10: status `telegram: local`; a manual check at about 14:33 UTC ended `outcome=up_to_date` |
| U2 newer release is installed and one message arrives through `--send-notice` | quickstart updater 2 | PASS on production 2026-12-10: the timer run at 20:45 UTC verified preview.14, watched it 10 minutes, logged `updated previous=v0.1.0-preview.12 version=v0.1.0-preview.14` and `message outcome=sent kind=updated` at 20:56 UTC; the operator confirmed the message arrived |
| U3 host capture: no `api.telegram.org` request carries the token (SC-004) | quickstart updater 3 | PASS on production 2026-12-11: with the timer stopped, the updater ran once through `systemd-run` with the service's properties under a Python audit hook that reported every urllib request, HTTP connection and subprocess (host and method only, long numbers redacted) and whether a bot token appeared in a URL, body, header, argument or environment. It installed preview.15 (`updated previous=v0.1.0-preview.14 version=v0.1.0-preview.15`, `message outcome=sent kind=updated`, 11 min 16 s). 256 events, 0 with a token: 47 token-less `HEAD https://api.telegram.org`, 23 GitHub requests, and commands only; the notice went through `docker compose exec` (`--send-notice`). Encrypted traffic was not captured: it shows only host names, and the bot's own token-less probes reach the same host |
| Image: `docker build`, `scripts/smoke-container.sh` (`Bot API 10.5`, volume, tmpfs, read-only) | quickstart image | PASS arm64 on the maintainer's Mac 2026-12-09 (image sha256:823bd983…52ff); `--check-config` with credential files → `delivery=local (max 536870912 bytes)`. amd64: PR CI native job |

## CI and image build

- Server build workflow run 48340099032 (2026-12-09): build amd64 + arm64 and publish succeeded; index `ghcr.io/hman-pro/openmedia-telegram-bot-api:10.5-5df614c@sha256:0bd73df76616207ac18bd8c7c29b1d846abfb40fffbb487fa6b32a82b53d76f7`, attested. Binary sha256 amd64 `9a613e66…a220`, arm64 `965931d0…a8a5` (arm64 re-checked from the pulled image). Earlier runs 48332991204 (version check judged by exit code) and 48336092885 (push-by-digest unsupported on the docker driver) failed and were fixed. The published binary prints its version on stderr with exit 0.
- Pull request CI: PR #8 green on head `0d629f6`; merged 2026-12-09 as `f4eaeb5`.
- Release: `v0.1.0-preview.12` (run 48365189996, 2026-12-09) passed its checks and published both architectures; index `sha256:6f228284…b5a7`. `v0.1.0-preview.14` (run 48627292079, 2026-12-10), index `sha256:cca92b8e…748e`. `v0.1.0-preview.15` (run 48814317028, 2026-12-11, cut with `scripts/release/cut.py`), index `sha256:a7e31da0…aac60`; installed on production by the U3 run.
