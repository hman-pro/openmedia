# Local Bot API server (up to 512 MiB) — design

Spec Kit feature, proposed number **011**. This document is the input for `/speckit-specify`
(sections Intent to Success) and carries notes for `/speckit-plan` (sections Plan notes and
Left to the builder). Brainstormed with the operator 2026-12-08/09; read cold by a fresh
reviewer 2026-12-09 (findings folded in, see "Review outcome").

## Intent

Telegram's hosted Bot API refuses uploads over 50 MB, so OpenMedia caps every file at
50,000,000 bytes. Long videos lose their sound: on a 3-hour YouTube video
(`js6zXgxk0cQ`, 10,784 s) every audio stream is 66–184 MB, so the person can get only a
silent 240p video (since PR #7, held for a tap instead of sent unasked). Telegram's own
**local Bot API server** (`tdlib/telegram-bot-api`, `--local` mode) accepts uploads up to
2000 MB. Running one beside the bot lets OpenMedia send files up to **512 MiB**.

## Goals

1. With the feature on, any choice up to **536,870,912 bytes** (512 MiB) is offered and
   delivered: audio, video with sound, silent video, pictures, documents, every platform
   (including LinkedIn images, whose own 50,000,000-byte check follows the effective cap).
2. Texts that state the limit (`/help`, the profile/description texts) state the effective
   cap.
3. The feature is **off unless the operator turns it on** by providing the new credential
   (`api_id` + `api_hash` from my.telegram.org). Off means exactly today's behavior: hosted
   Bot API, 50,000,000-byte cap.
4. Still one image, one signed release, one digest for the updater.
5. Automatic updates keep working on a host with the feature on (Design 9).

## Non-goals

- Files over 512 MiB, or raising the 2000 MB server ceiling.
- Splitting files into parts.
- Changing ranking, the choice policy, the card layout, or any deadline. (Only the stated
  limit in texts follows the effective cap.)
- Using the local server for anything besides being the bot's Bot API endpoint (no
  `getFile` downloads, no webhooks).

## Anti-goals (failure even if it works)

- An automatic update, or a rollback, that breaks a deployment: one without the credential,
  or one with it.
- The bot token, `api_id` or `api_hash` in any log, `repr`, error text, console line or
  process argv, including the server's own output.
- The bot logged in to both the hosted API and the local server at once (updates split).
- A release whose new native component has no matching published source or fails the
  008 source policy.
- Any re-encoding: delivered bytes stay identical to the downloaded file.

## Decided with the operator

| Decision | Choice |
|---|---|
| Size ceiling | 512 MiB (536,870,912 bytes) |
| Packaging | **A**: the server binary ships in the existing image; the bot starts and stops it as a child process |
| Turning it on | Opt-in: on only when the credential is present; otherwise hosted mode as today |
| Workspace | Moves from the 512 MiB RAM tmpfs to a disk-backed volume |
| Rollback / switching off | Accept the gap before the hosted API works again, up to 10 minutes; document it |
| Updater on a local-mode host | **A**: the updater learns local mode in this feature (see Design 9) |

## Evidence (spike, 2026-12-09, operator's Mac, home network = prod's network)

Throwaway: community image `aiogram/telegram-bot-api` (arm64, pinned by digest), the **dev**
bot (a different bot from production), e2e test account. Not shipped.

| Check | Result |
|---|---|
| YouTube download, format 251 of `js6zXgxk0cQ` (184 MB) | 7 s (~26 MB/s) |
| Cloud `logOut`, then `getMe` on the cloud | `400 Logged out`, as documented |
| `sendDocument` of 536,870,000 random bytes by local path (`file:///…`) | 30.7 s (17.5 MB/s); test account received 536,870,000 bytes |
| Local server removed **without** local `logOut` (simulates a rollback); cloud `getMe` | OK again ~35 s after removal (removal itself came minutes after the `logOut`) |
| Cloud `getUpdates` receives a new message and cloud `sendMessage` works | both OK when first tried, +432 s after `logOut` |

So a full 512 MiB job uses about a minute of the fixed 600 s download-and-send deadline.
The return-to-hosted gap is **not** proven short: messages were shown flowing only at
+432 s, and a rollback inside the updater's 10-minute watch falls inside Telegram's
documented 10-minute lockout. Plan for up to 10 minutes.

## Constraints that bind (from the constitution and CLAUDE.md)

- One container. The server is a child process inside it, listening on `127.0.0.1` only.
  This is still "an additional service" in the constitution's sense: the plan records the
  justification (plan revision).
- Deadlines stay fixed in code: 60 s inspect, 900 s selection expiry, 600 s
  download-and-send, 900 s cleanup.
- Byte-for-byte delivery; FFmpeg stream copy only; anonymous source access unchanged.
- Secrets: never plaintext in the repo or env files; on the host as files like the bot token
  (`/opt/openmedia/secrets/…`), in the developer's OS keyring for `scripts/dev.sh`. Passed
  only to the server child process, through its environment (`TELEGRAM_API_ID`,
  `TELEGRAM_API_HASH`), never argv. (Same-user processes can read a child's environment;
  that is the exposure the token file already has. Record it.)
- Token stays out of logs: the server's request logs include the token in the URL path, so
  server output never reaches the console or the diagnostic log.
- 008 release guarantees: the native component is inventoried in
  `release/source-policy.json`, its exact sources ship in the `sources-v…` release, both
  architectures build natively, release jobs stay green, the pre-tag source-policy check
  passes.
- 010 updater: uses the **host's** `/opt/openmedia/compose.yaml` and `deploy.env` and never
  edits them or the credential. So: a new image must run on the old compose/env, and an old
  (pre-011) image must run on the compose/env of a host that turned local mode on (a
  rollback target). Today it probes and notifies through the hosted API with the token
  (`deploy/updater/openmedia_updater/telegram.py:18`, `engine.py:228,315,343`).

## Design

1. **Mode selection** (`config.py`). The bot looks for two optional credential files in a
   read-only bind-mounted directory (not Compose `secrets:`, which fails `up` when a file is
   missing). Both present → **local mode**. Neither → **hosted mode**. Exactly one, or a
   malformed value → config error at startup (an operator mistake, never caused by an
   update).
2. **Size cap and workspace, rollback-safe.** Hosted mode: `MAX_HOSTED_FILE_BYTES =
   50_000_000` and the existing `OPENMEDIA_MAX_FILE_BYTES` / `OPENMEDIA_WORKSPACE_BYTES`
   unchanged. Local mode: new `MAX_LOCAL_FILE_BYTES = 536_870_912`; the cap and workspace
   come from code defaults or **new** variable names (e.g. `OPENMEDIA_LOCAL_MAX_FILE_BYTES`,
   `OPENMEDIA_LOCAL_WORKSPACE_BYTES`) that pre-011 images ignore. Local values never go in
   the shared variables, because a pre-011 image rejects a cap over 50,000,000
   (`config.py:152`) and a rollback would crash-loop. Workspace default in local mode: 2 ×
   cap × `max_workers` (2 GiB with the default 2 workers); the deploy docs size the volume to
   match.
3. **Child process.** In local mode the bot starts `telegram-bot-api --local` on
   `127.0.0.1`, with its working and temp dirs on tmpfs, lowest verbosity, credentials only
   in the child's environment, and its stdout/stderr discarded (at most a fixed, token-free
   "server exited with code N" line from the bot). The bot waits for it to answer before
   polling, stops it on shutdown, and exits non-zero if it dies, after a short delay so a
   crash loop does not hammer Telegram's login (Compose `restart: unless-stopped` restarts
   the container). The server's session stays on tmpfs: no auth key on disk.
4. **Switch-over.** At each local-mode start the bot calls `logOut` on the hosted API once
   and treats an already-logged-out answer as done (the exact answer to a repeated
   `logOut` is verified live), then points python-telegram-bot at the local server
   (`base_url`, `local_mode=True`). `--check-config` checks that the binary exists, and never
   starts the server or calls `logOut`.
5. **Delivery by path.** In local mode the media file is passed as a `Path`, so the request
   carries a `file://` URI and the server reads the workspace directly. Today
   `delivery.py:210` passes an open file handle, which python-telegram-bot reads fully into
   memory and uploads as multipart even with `local_mode`: up to 512 MiB of RAM per worker
   inside `mem_limit: 2g`. A test asserts the `file://` form. Small covers/thumbnails may stay
   multipart. Bytes unchanged.
6. **Workspace volume.** `OPENMEDIA_WORK_DIR` moves to a disk-backed named volume (mount
   point created in the image, owned by uid 10001). Anything that must not survive a restart
   (the health file `.openmedia-health.json`, read by `--healthcheck` from `work_dir` today,
   `__main__.py:709`; stale request dirs) moves to tmpfs or is cleared at startup, so a new
   container never reads an old container's health.
7. **Health keeps its meaning.** In local mode a successful `getUpdates` only proves the
   local server answered; it may answer from its own queue while Telegram is unreachable.
   The plan proves with a live test (block outbound traffic, health must go stale) that
   health still means "Telegram reachable", or adds a check that makes it so.
8. **Packaging.** A separate, pinned workflow compiles `tdlib/telegram-bot-api` at a pinned
   commit (with its `td` submodule) once per architecture on the same Debian base and
   publishes the binary with attestations. The Dockerfile fetches it by exact checksum,
   which fits the source policy's existing `unmanaged` kind (exact per-platform
   `binary_checksums`, `scripts/release/collect_sources.py:128-131`) and keeps the 20–40 min
   compile off every PR. Runtime libraries (`libssl3`, `zlib1g`, `libstdc++6`) come from the
   Debian base, not copied `.so` files. Licenses: BSL-1.0 for both repos **plus** the
   third-party code `td` vendors (at least SQLCipher under `sqlite/`); the license and notice
   closure is audited at the pinned commit.
9. **Updater (operator chose A).** When the credential files are present on the host, the
   updater makes **no** hosted-API call with the token (no `getMe`, no `sendMessage`), so it
   can never log the bot back in beside the local server. Reachability comes from the
   container's own health (Design 7 makes that mean "Telegram reachable"); before a swap,
   "the running bot is healthy" replaces the hosted `getMe`. Notices go through the local
   server, published on the host's `127.0.0.1` only; while no local server is up (during a
   swap, or after a rollback to a pre-011 image) a notice is kept and sent when one is, or
   dropped with a log line — never sent through the hosted API. Without the credential the
   updater behaves exactly as today. This amends the 010 contracts; the operator reinstalls
   the updater on prod once (sudo).
10. **Deploy docs.** Pause the updater; create the app on my.telegram.org; create the two
    credential files; add the volume and credential mount to the host compose file; restart;
    resume. Turning off: remove the files, restart, expect up to 10 minutes before the hosted
    API answers. Volume sizing.

## Approaches considered

1. **Same image, child process (chosen).** One image, one signature, one digest; delivery by
   local path. Costs a binary build pipeline, ~30 MB image, process supervision in Python.
2. **Separate image we build and sign.** Cleaner isolation, but every release becomes two
   images the updater must move and roll back together: a large 010 change.
3. **Community image pinned by digest.** Fastest, but an unsigned third-party build breaks
   the matching-sources guarantee, and still two images for the updater.

Splitting long files into < 50 MB parts was rejected earlier (it breaks "one choice = one
file").

## Success

- With the credential set, `js6zXgxk0cQ` shows an `Audio only` choice and, on tap, the file
  arrives unchanged within the 600 s deadline.
- A file between 50 MB and 512 MiB of each kind (audio, video, silent) is delivered in local
  mode; one over 512 MiB is reported as too large; `/help` states 512 MiB.
- With no credential, controlled tests and the card behave exactly as today, and the
  updater installs the release on a host without the credential and keeps it.
- A pre-011 image starts on a local-mode host's compose/env (rollback target).
- Removing the credential and restarting returns the bot to the hosted API.

## Plan notes (for `/speckit-plan`)

- `scripts/smoke-container.sh:70` asserts the tmpfs-only layout and runs `--network none`:
  extend it for the volume; local-mode smoke exercises only the binary (e.g. `--version`).
- CI's native job builds both architectures on every PR; the binary must come from the
  pinned build, not a per-PR compile.
- Stale 50,000,000 defaults in `ytdlp.py:662`, `sources/__init__.py:365`, `workers.py:552`,
  `sources/linkedin.py:283`, and the limit text in `bot.py:49,56` and 003
  `contracts/telegram-bot.md:96,114,127` follow the effective cap.
- `scripts/dev.sh`: local mode when the keyring holds `openmedia-api-id` and
  `openmedia-api-hash` and a `telegram-bot-api` binary is available; otherwise hosted mode.
  The dev token is the dev bot's, not production's.
- Controlled tests use a fake local server; the conftest network block must still allow
  loopback for it. A live/e2e check repeats the spike against the shipped binary.
- Memory: `mem_limit: 2g` covers the bot, workers and the server (~100–200 MB) once delivery
  is by path.

## Left to the builder

- Exact file and variable names, server flags, readiness probe, supervision code and delay.
- Whether request directories live on the volume or are cleared at start.
- Where the binary build workflow publishes, and its attestation form.

## Review outcome (2026-12-09)

Corrected from the cold review: the updater does use the hosted API; the release compose
never reaches a host; local values in shared variables break rollback; delivery passes a
handle, not a path; the compiled binary needs a pinned build to fit the source policy; the
limit text and LinkedIn's check follow the cap; `td`'s vendored code needs a license audit;
the return-to-hosted gap is up to 10 minutes, not ~35 s. Operator decision: the updater learns local mode in this feature (A). Settled by checking: the dev token
belongs to a different bot from production.
