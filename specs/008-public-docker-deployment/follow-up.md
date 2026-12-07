# Resume feature 008 — updated 2026-12-07

Do not cancel running workflows. Check their actual status before acting on one.
Never move or delete tags, overwrite a published image version, replace immutable
assets, or remove required sources. `validation.md` holds the full evidence for every
step below; this file is only the resume point.

## Where things stand

- **T059–T065 done.** T063 (2026-11-23) installed preview.5 on the operator's Ubuntu
  26.04 amd64 host and migrated the old root-Compose bot. T064 run 2 (2026-11-26)
  passed every update, rollback, failure, shutdown and migration case between
  preview.6 and preview.7. T065 (2026-11-26/27) passed every maintenance case on the
  production host by operator choice.
- **Production:** preview.10 running and selected since 2026-12-07 16:11 UTC, installed by
  the feature 010 updater on its first check (preview.9 kept as the rollback target; it
  pruned preview.8/.7). Real YouTube and SoundCloud deliveries confirmed the same day.
  Before that, preview.9 (2026-11-29) passed e2e 20/20 in production; I001-SOURCES closed.
- **Ubuntu 24.04 amd64, 24.04 arm64 and 26.04 arm64** passed installation, update and
  rollback (every failure/interruption case except the migration-only IR/MRPE), shutdown and
  maintenance in fresh Lima VMs (2026-12-05; arm64 on the Mac, amd64 under KVM on the
  production host; dev bot, robot operator through the e2e test account, VMs deleted
  afterwards). Runners and logs: `~/openmedia-008-acceptance/lima/` on the Mac.
- **T066–T068 done (2026-11-27).** Feature 008 is complete as a preview. T067 reconciled
  `README.md`, `deploy/README.md`, the preview.7 release notes (update paragraph) and the
  validation register. Every supported host combination now has recorded host acceptance; no stable gate in the
  README checklist remains open.

## Next steps

0. Feature 010 (2026-12-07) adds an opt-in automatic updater (`deploy/updater/`, guide
   "Automatic updates"). It is installed on the production host (2026-12-07), so new
   releases install themselves there; run `sudo openmedia-updater pause` before any manual
   work on that host and `resume` after. The manual update block remains for hosts
   without the updater.

1. Done 2026-11-28/29: preview.8 released (run 46175441630), production updated from
   preview.7 with guide block 09, and `tests/e2e` passed against production. Items 4, 5
   and 7 ship in it; 7c stays a recorded Telegram limitation. Open: I001-SOURCES
   (Instagram anonymous single image) and hosts beyond Ubuntu 26.04 amd64 before stable.
   Preview.9 candidate (2026-11-29, uncommitted at the time of writing): the live matrix runs
   per case, and Instagram image posts load through yt-dlp's logged-out route (Instaloader
   fallback). Live 9/9 and dev-bot e2e 20 passed.
   Done 2026-11-29/30: preview.9 released (run 46295681790, tags on `423339c`), production
   updated from preview.8 with block 09 (`p9-update.sh`), production e2e 20 passed. The
   accepted preview.9 notes still list I001-SOURCES as open (true at publication);
   `publish.OPEN_GATES` now names only the open host combinations for the next release.
   Done 2026-11-30: Ubuntu 24.04 arm64 in a Lima VM (`limactl`, Apple `vz`), guide blocks
   01, 30, 32, 02, 04, 05, 09, 11, 24 verbatim; e2e 20 passed against it. Open: Ubuntu 24.04
   amd64 and 26.04 arm64 hosts (Lima can run 26.04 arm64 the same way; amd64 needs an amd64
   machine or slow emulation), shutdown/maintenance on 24.04 arm64.
   Done 2026-12-05: Ubuntu 26.04 arm64 (full INSTALL/UPDATE/SHUTDOWN/OPERATIONS) and the
   Ubuntu 24.04 arm64 rerun with shutdown and maintenance, both in Lima VMs driven by
   `~/openmedia-008-acceptance/lima/chain.sh` (install → T064 cases → update → T065 A, B1–B3,
   C) with `robot_operator.py` answering prompts.
   Done 2026-12-05: Ubuntu 24.04 amd64 in a Lima VM under KVM on the production host
   (QEMU user-mode networking, no host firewall change; Lima 2.3.0 in `~/.local`, QEMU from
   APT), driven from the Mac by `chain-remote.sh` and `robot_operator.py` with
   `OM_VM_HOST=openmedia`; e2e 20 passed (Instagram video on a rerun). Server cleanup done
   2026-12-06 (Lima, QEMU/OVMF and `kvm` group membership removed). Next: decide on stable
   promotion.
2. Done 2026-11-27: PR #1 merged to `main` by fast-forward.
3. Host cleanup done 2026-11-27 (vault erased, `~/openmedia`, recovery pin,
   `openmedia:local` and S1 diagnostics removed). Left on purpose: the preview.7
   (`8c27c75f…`) image as a rollback target (preview.8 `f0bae20f…` too since 2026-11-29);
   preview.6 removed 2026-11-29.
4. Done 2026-11-28: `download_url` retries 3 times (5 s, 15 s) on transient errors only;
   HTTP 4xx, an insecure redirect and a checksum mismatch still fail at once.
5. Done 2026-11-28: `codec_family()` maps `vp09.*`→vp9, `vp08.*`→vp8 and
   `hev1`/`hvc1`/`h265`→hevc (T066 S0 Instagram DASH VP9 refusal). Recheck I001-SOURCES
   with the live suite after preview.8 is deployed: `instagram-video` delivers on
   production; the Instagram image passes with the preview.9 candidate route.
6. Done 2026-11-27 13:13: the plain Instaloader request still got 401 three hours later,
   so the Instagram image is source-blocked (T066 S2).
7. Product findings from the T066 automated client. Done 2026-11-28 except the Telegram
   limitation (7c): the race waits up to 5 s for the card record (003 callbacks contract),
   the stage is named once (003 stage text), the notes use `publish.OPEN_GATES`, and CI
   decides the sources job in `scripts/release/ci_changes.py` (`changes` job):
   - Publish/tap race: a tap that arrives between the card being sent and the request
     moving to awaiting-selection is answered "stale" (`coordinator.py`: `_publish_preview`
     then the selection record; `CHECKING` → `STALE`). Seen 3 of 5 times with instant taps.
   - Duplicate failure sentence: a checking-stage `internal` failure reads "The checking
     stage failed. The checking stage failed. Retry the link later." (`__main__.py`
     `notify_failure` prefix plus `bot.py` `failure_message` fallback; same shape for
     `timeout` and `storage_exhausted`).
   - Telegram rewrites upload filenames on the hosted Bot API: stems over 60 characters get
     `_` for spaces and lose punctuation; emoji and Arabic punctuation become spaces; a
     trailing `…` is dropped (probed with the test bot). 006 allows a 240-byte stem, so long
     titles arrive underscored. Decided 2026-11-27: recorded as a Telegram limitation
     (006 SC-002 amended); capping the stem at 60 code points stays an option.
   - Stale accepted release notes: `scripts/release/publish.py` (`accepted-notes.txt`)
     hard-codes "Deployment acceptance and inherited source/live readiness gates remain
     open"; since 008 deployment acceptance passed, preview.8 would publish a wrong
     sentence. Make the text name only the gates still open.
   - CI time: the `sources` job (`.github/workflows/ci.yml`) takes about 20 minutes on every
     push, docs-only ones included. Run it only when release inputs change (`Dockerfile`,
     `uv.lock`, `pyproject.toml`, `release/`, `scripts/release/`, the workflows) and always
     on `workflow_call` and tags. Do it per job, not with a workflow-level `paths:` filter,
     which would also skip `controlled` and `native`. Use a `git diff` step, not a new
     third-party action, and check that `publish.py`'s `ci.yml` assertions still pass.
     Accepted gap: a new Debian security revision with no repository change shows up only
     at the pre-tag no-cache inventory (release lessons below).
8. T068: the T066 client is now the opt-in suite `tests/e2e/` (README there), driven by a
   dedicated test account against the dev bot by default. First run 2026-11-27 against the
   dev bot: 18 passed, 2 expected failures (publish/tap race reproduced; Instagram picture
   source-blocked), expiry case opt-in. Keychain account `openmedia-e2e`: `-tg-api-id`,
   `-tg-api-hash`, `-tg-session` (test account), `-dev-bot-username`, `-bot-username`
   (production). The second personal account used in T066 S2–S4 was logged out. The private
   manifest is `~/.config/openmedia/live-sources.json` (e2e-only cases under `e2e_cases`).
   Start `scripts/dev.sh` before the suite: its exact `uv sync` removes the e2e group,
   and `uv run --group e2e` adds it back.
9. Open, product: transient login-only refusals. A public link was twice refused with
   "can't be opened without logging in" and delivered on retry minutes later: LinkedIn on
   Ubuntu 26.04 and Instagram video on 24.04 amd64 (2026-12-05). This may be the cause of
   the 2026-10-10 LinkedIn report closed in `specs/release-backlog.md`. Before choosing a fix
   (one bounded retry, or wording that suggests trying again), capture one occurrence with
   `OPENMEDIA_DIAGNOSTIC_LOG=1` to get the upstream status and the stage. Task boxes for
   001/005/006 were reconciled against the 008 evidence on 2026-12-06; no box is open.

## Release state

| Version | Commit | State |
|---|---|---|
| preview.1 | `17c7d6d` | Immutable sources; empty image draft; stale-attempt receipt rejected |
| preview.2 | `4f693c5` | Images pushed, sources retained; INCOMPLETE draft (regctl template) |
| preview.3 | `083ea8f` | Signed; evidence verify failed on exclusive gh flags; INCOMPLETE draft |
| preview.4 | `b4d087d` | Rejected before publication: unreviewed SRT revision; tags kept |
| preview.5 | `c84a168` | **Accepted**, run 44149181265; index `sha256:2262f99c…6b81` |
| preview.6 | `d938409` | **Accepted**, run 45238239957; index `sha256:1a500b06…700f` |
| preview.7 | `80c72fa` | **Accepted**, run 45687934499; index `sha256:8c27c75f…8cc6`; T064 run 2 and T065 passed; rollback target |
| preview.8 | `3dde9fc` | **Accepted**, run 46175441630; index `sha256:f0bae20f…87b0`; production 2026-11-29; rollback target |
| preview.9 | `423339c` | **Accepted**, run 46295681790; index `sha256:c1d09d6e…fe4b`; production 2026-11-29 to 2026-12-07, production e2e 20 passed; rollback target |
| preview.10 | `1a1270f` | **Accepted**, run 47765507629; index `sha256:3974b842…fa72`; adds 009 SoundCloud; in production since 2026-12-07 16:11 UTC via the 010 updater |

Release lessons that cost a version before:

- **Inventory a no-cache image before tagging.** `docker build --no-cache --pull`, then
  resolve every component against `release/source-policy.json`. Cached APT layers hide
  new Debian security revisions; SRT (preview.4) and librsvg (preview.7 pre-tag) each
  needed a reviewed exact policy entry.
- **A push that changes no release input skips `sources`;** before tagging such a commit,
  dispatch `ci.yml` on it (`gh workflow run ci.yml --ref main`) so amd64/arm64 resolution is
  proven before a version is spent (done for preview.9).
- **Push the branch and wait for CI before tagging.** Branch CI builds both native
  architectures and runs `collect_sources collect` on both inventories, so it proves
  amd64 resolution before a version is spent.
- **Source downloads retry since preview.8** (3 attempts, transient errors only). Before,
  one `RemoteDisconnected` failed the 2026-11-25 branch run.
- **`sources` runs only when release inputs change** (`changes` job), and always on tags.
  A new Debian revision without a repository change shows up only at the no-cache inventory.
- Actions artifacts last one day. Already-published materials can force a new version.

## Server

- SSH alias `openmedia`. Ubuntu 26.04.1 amd64, rootful Docker Engine 29.10.0,
  Compose v5.8.0, sudo-rs. **Sudo is operator-only**: hand privileged steps to the
  operator; never ask for a password.
- Deployment: root-owned `/opt/openmedia` (`compose.yaml`, `deploy.env` 0600 holding the
  selected digest, `secrets/` with the token file). preview.10 running and selected
  since 2026-12-07, set by the 010 updater (`journalctl -u openmedia-updater`; `status`,
  `pause` and `resume` need sudo). The updater keeps only the running and previous
  images. Last manual runner was `p9-update.sh` (staging `checkout.p9`, `blocks.p9`,
  `p9-assets`).
- `/opt/openmedia/migration` was deleted after T065's restore; the old recovery image is gone.
- Acceptance staging: `~/openmedia-008-acceptance` (runner, guide blocks, release
  assets, logs). Run 1's runner is kept as `t064.run1.sh`.
- Guide functions: never call `start_checked` (or other guide functions) inside
  `&&`, `||`, `if` or `!`. Bash disables errexit there, the running guard is skipped,
  and Compose force-recreates a healthy bot (`deploy/README.md`, before the function
  definitions).
- The operator runs the real Telegram requests. Bot username, source URLs and Telegram
  IDs stay in private notes outside Git, never in validation or release notes.
- After any interrupt test, run `docker ps` before leaving: on 2026-11-25 an
  interrupted start without a recovery start left the bot down for 13.5 h unnoticed.
- The server's default editor is vim (`EDITOR`/`VISUAL`/`SUDO_EDITOR` in `~/.bashrc`).
  A runner that tees its output must run the editor on `/dev/tty`: an editor screen
  echoes pasted secrets into the log (T065 session R, token revoked).
- Read runner logs through a token-redacting filter, and scan them before printing.

## Suggested first prompt

"Continue feature 008 from `specs/008-public-docker-deployment/follow-up.md`: preview.10 is in production through the 010 updater; every supported host has passed; decide on stable promotion."
