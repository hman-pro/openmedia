# OpenMedia

Telegram bot that takes one public media link, shows the native formats available, and
delivers the selected file unchanged. Python 3.13, one container, no database.

## Where truth lives

Spec-kit drives this repo. Read before writing code:

| Document | Read it when |
|---|---|
| `tasks.md` in the directory named by `.specify/feature.json` | Working on a Spec Kit feature — it is the ordered work list and the progress record |
| `specs/001-media-download/plan.md` | Choosing a module, layout, or dependency |
| `specs/001-media-download/contracts/` | Implementing the Telegram, adapter, or runtime boundary |
| `specs/001-media-download/data-model.md` | Defining or changing an entity field |
| `specs/002-file-logging/tasks.md` | Working on the diagnostic log file |
| `specs/002-file-logging/contracts/diagnostic-log.md` | Touching logging, env variables, or what may be written to disk |
| `specs/003-streamlined-bot-ux/tasks.md` | Working on the card, choices, or status |
| `specs/003-streamlined-bot-ux/contracts/` | Touching what users see or which version is picked |
| `specs/004-linkedin-share-links/tasks.md` | Working on LinkedIn short links or post recognition |
| `specs/004-linkedin-share-links/contracts/` | Touching LinkedIn address recognition, short-link resolution, or refusal diagnostics |
| `specs/011-local-bot-api-server/tasks.md` | Working on local mode, the server child, by-path delivery or the 512 MiB cap |
| `specs/011-local-bot-api-server/contracts/` | Touching local-mode config, the server build and pin, or the updater's local mode |
| `.specify/memory/constitution.md` | A change adds a service, dependency, or platform |

`.specify/feature.json` holds one repo-global `feature_directory`. Switching features
rewrites it for every session in this checkout.

## YouTube Music (005)

Read `specs/005-youtube-music-download/tasks.md` and its contracts when changing music
recognition, audio ranking, card status, failures or refresh. Music watch routes retain
`music.youtube.com` identity and AUDIO through workers/refresh; only native audio options
are ranked and one is sent automatically: M4A/MP3 or AAC MP4 with `send_audio` (artist-first
performer, ≤ 320 px JPEG `cover.jpg` from `cover_url`), anything else as a document
(see `docs/superpowers/specs/2026-12-08-youtube-music-player-design.md`). Music prefers eligible native
AAC in M4A/MP4, then falls back to all native audio; every `Audio only` choice
does the same, and any M4A/MP3 (or AAC audio-only MP4) choice on any route is sent with
`send_audio` (title = first caption line ≤ 128 chars, cut between whole graphemes), every YouTube page carrying the small JPEG `cover_url`
(`docs/superpowers/specs/2026-12-10-audio-only-music-player-design.md`).
Context never expands or truncates a track. Collection-only links are `music_collection`; missing native audio is
`no_native_audio`. Music uses `Audio only — downloading…`, including when multiple
upstream audio versions exist. All inherited anonymous-access, byte-preservation,
deadline, limit, state and diagnostic constraints remain in force. Live/manual/container
release checks are recorded separately in feature 005 validation.md.

## SoundCloud (009)

Read `specs/009-soundcloud-tracks/tasks.md` and its contracts when changing SoundCloud
recognition, `on.soundcloud.com` short links, HLS segment downloads, preview refusal or audio
delivery. A track's identity is its lower-cased `artist/track` path plus any `s-<token>`
(token case kept), never yt-dlp's numeric id. Tracks run the 005 automatic audio flow and are
sent with `send_audio` (title, performer, duration, optional ≤ 200 kB ≤ 320 px JPEG cover),
like YouTube Music M4A/MP3. Preview-only tracks are `preview_only`; the original-file
download needs a login and is never used. Other platforms keep `{"https"}` protocols and
their extension set.

## Automatic updates (010)

Read `specs/010-automatic-updates/tasks.md` and its contracts when changing
`deploy/updater/` or `validate_release.py verify-image`. The updater is host-side Python
stdlib (3.11+), not part of the container package, run by a systemd oneshot and timer. It
follows the 008 update order with the same `env -i` Compose wrapper and digest grammar,
saves `OPENMEDIA_IMAGE` only after a 10-minute watch of Telegram-reachable time, and rolls
back to the previous digest without stopping an unhealthy previous version. It trusts only
the verifier, policy and `gh` installed beside it, never a release's own copy. It never
edits other settings or the credential, never starts a bot the operator stopped, and never
logs the token or the operator chat ID. Controlled tests use the fakes in
`tests/fixtures/updater/`.

## Local Bot API server (011)

Read `specs/011-local-bot-api-server/tasks.md` and its contracts when changing local mode, the
server child, by-path delivery, the updater's local mode or the server build. Local mode turns on
when `api_id` and `api_hash` files exist in `OPENMEDIA_TELEGRAM_API_DIR`; otherwise nothing
changes. The effective cap (`Settings.max_file_bytes`) is 536,870,912 (512 MiB), hosted 50,000,000;
no literal cap lives outside `config.py`. The `telegram-bot-api` child runs `--local` on
127.0.0.1:8081 with only `PATH`, `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, stdin/stdout/stderr
`/dev/null`, never the token; startup runs a hosted `logOut` first, and a child exit ends the bot.
Delivery hard-links the file into the request's `send/` directory and passes the `Path`
(`file://`); covers stay multipart. Health only counts a poll while a token-less
`HEAD https://api.telegram.org/` succeeded within 90 s. The updater switches mode when either
credential file exists in the deploy directory, never reads it, probes with that HEAD instead of
`getMe`, and sends notices through `--send-notice`. The server binary comes from
`.github/workflows/telegram-bot-api.yml`, pinned as `TELEGRAM_BOT_API_IMAGE` in the Dockerfile
and `release/source-policy.json`; change all three together.

## Working rhythm

One branch per feature, one commit per phase.

1. Branch once per feature: `git checkout -b <NNN-feature-name>`
2. Follow `.agents/skills/speckit-implement/SKILL.md` scoped to a single phase, never the
   whole file (Claude Code does not register it as a slash command here)
3. Mark each finished task `[X]` in `tasks.md` as you go — it is the only state that
   survives a context reset, and a later run resumes from the unchecked boxes
4. Commit at the phase boundary: `feat(<NNN>): phase N <name>`

Phases are strictly sequential, in the order the feature's `tasks.md` lists them.

## Constraints that code review will not catch

- **Deliver source-encoded streams, never re-encoded.** A choice is one native upstream
  file byte-for-byte, or exactly one video plus one audio stream merged by FFmpeg stream
  copy (`-c copy`) into a compatible container and labeled combined. Transcoding, scaling,
  and format conversion stay out. FFmpeg only ever reads local files. (009) One native
  audio stream may also be the source's own HLS pieces (init, then segments in playlist
  order) joined byte-for-byte through the guarded transport, for unencrypted VOD fMP4 or
  MP3 playlists only. No FFmpeg on that path.
- **YouTube uses `player_client=default,android`.** `default` supplies fetchable adaptive
  streams; `android` pins muxed format 18. `ios` is SABR-only and unusable. Change the list
  only with fresh live evidence (research §6).
- **Delivery cap is 50,000,000 bytes in hosted mode because Telegram's hosted Bot API caps
  uploads at 50 MB.** Local mode (011) raises it to 536,870,912 through the child Bot API
  server inside the one container; any other raise still needs a plan revision.
- **Anonymous access only.** No stored cookies, logins, or source credentials. Cookies a
  source issues to a logged-out visitor may be held in memory for one worker operation and
  discarded; they are never persisted, shared across requests, or supplied by an operator
  (`MetadataHTTP` jar, Instagram hosts only). A category that needs authentication is a
  scope decision, not an implementation detail.
- **State lives in memory.** Bounded maps and tombstones. Introducing a database, queue,
  or second service needs a plan revision first.
- **Deadlines are fixed in code**, not configurable: 60s inspect, 900s selection expiry,
  600s download-and-send, 900s cleanup.
- **Callback data carries an integer `option_id`**, never a URL, extractor expression, or
  path. Map it server-side.
- Keep the bot token out of logs, `repr`, and error text.
- **Links and Telegram identifiers are logged only through `openmedia.diagnostic`**
  (`diagnostics.event`), never through a logger that reaches the console. That logger does
  not propagate and is disabled unless `OPENMEDIA_DIAGNOSTIC_LOG=1`.

## Commands

```bash
uv sync --locked --group dev     # install from the lock
uv run pytest                    # controlled tests; network is disabled in conftest
uv run pytest -m live            # opt-in, hits real sources, run deliberately
uv run python -m openmedia --check-config
scripts/dev.sh                   # dev run: preflight, sync, check, start; token from keyring
python3 scripts/release/cut.py   # cut the next preview from main: checks, signed tag pair, watch
```

Controlled tests use fixtures and a fake Telegram transport. When a test needs the
network, it belongs under `tests/live/` behind the `live` marker.
