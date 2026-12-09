# Contract: Local-mode runtime (bot)

Amends 001 (cap), 003 (limit text), 008 (configuration). Hosted mode is unchanged in every
respect below.

## Configuration

| Variable | Mode | Default | Validation |
|---|---|---|---|
| `OPENMEDIA_TELEGRAM_API_DIR` | both | `/run/openmedia/telegram-api` | absolute path |
| `OPENMEDIA_LOCAL_MAX_FILE_BYTES` | local | 536870912 | positive, ≤ 536870912 |
| `OPENMEDIA_LOCAL_WORKSPACE_BYTES` | local | 2 × cap × `OPENMEDIA_MAX_WORKERS` | ≥ 2 × cap |
| `OPENMEDIA_LOCAL_WORK_DIR` | local | `/var/lib/openmedia/work` | absolute; creatable and writable (else `OPENMEDIA_LOCAL_WORK_DIR is not writable`, exit 2); outside `OPENMEDIA_WORK_DIR`; not equal to or inside `OPENMEDIA_DIAGNOSTIC_LOG_DIR` |

Credential files inside `OPENMEDIA_TELEGRAM_API_DIR`: `api_id`, `api_hash` (data-model).
Errors (exit 2, stderr, never a value):

- `TELEGRAM_API: api_id is present but api_hash is missing` (and the reverse)
- `TELEGRAM_API: api_id: invalid value` / `api_hash: invalid value` / `…: unreadable file` /
  `…: nonregular file` / `…: oversized file`

`--check-config` in local mode additionally requires `telegram-bot-api` on `PATH`, prints
`delivery=local (max 536870912 bytes)` (or `delivery=hosted (max 50000000 bytes)`), never starts
the server and never calls Telegram.

## Server child (local mode)

- Argv exactly: `telegram-bot-api --local --http-ip-address=127.0.0.1 --http-port=8081
  --http-stat-port=0 --dir=<tmp>/openmedia-bot-api/data --temp-dir=<tmp>/openmedia-bot-api/temp
  --verbosity=0 --memory-verbosity=0` (`<tmp>` = the parent of `OPENMEDIA_WORK_DIR`'s tmpfs,
  `/tmp` in the image).
- Environment: only `PATH`, `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`. stdin/stdout/stderr
  `/dev/null`. Never the bot token.
- Startup order: validate → sweep local work dir → start child → wait for TCP accept (30 s) →
  hosted `logOut` (R6) → build the application with `base_url=http://127.0.0.1:8081/bot`,
  `base_file_url=http://127.0.0.1:8081/file/bot`, `local_mode=True` → poll.
- Exit: console line `openmedia: bot api server exited (code N)` (no other server text), wait
  until ≥ 60 s since the child started, exit status 1.
- Shutdown: after PTB stops, SIGTERM, 1 s, SIGKILL (at most 2 s in all; PTB's 19 s plus this stays
  inside Compose's 30 s stop grace).
- If the child is already gone when `logOut` returns (it died during a long retry), the same fixed
  exit line is logged, the 60 s floor is held and the exit status is 1, before any application
  is built.

## Hosted logOut (local mode, once per start)

`POST https://api.telegram.org/bot<token>/logOut`. Success: `ok:true`, or HTTP 400 with
description `Logged out`. HTTP 401 or 404 (the hosted answer to a malformed token) → fatal (`openmedia: telegram rejected the bot token`, exit 1).
Network error, 429, 5xx → retry 5, 10, 20, 40, 60, 60… s, health not ready meanwhile. No other
hosted call is made by a local-mode process.

## Health

Unchanged file and `--healthcheck`. Local mode: a successful `getUpdates` refreshes
`last_successful_poll` only if the token-less reachability check (`HEAD https://api.telegram.org/`,
no redirects, 10 s timeout, every 30 s, any HTTP status = reachable) succeeded within 90 s; the
recorded time is the earlier of now and that check's success, so staleness counts from the last
reachability success.

## Delivery (local mode)

After the existing validation, `os.link(downloaded.path, <request dir>/send/<labels.filename>)`
and the `Path` is passed to `send_video`/`send_audio`/`send_document`/`send_photo`; PTB sends
`file://…`. Covers/thumbnails stay multipart bytes. Link failure → `local_file` failure as today.
Hosted mode: unchanged open-handle multipart.

## Effective cap

Every size decision (choices, adapters, workers, LinkedIn image probe, download guard, delivery
validation) uses `Settings.max_file_bytes`; no literal 50,000,000 remains outside `config.py`.
LinkedIn's reason text: `File exceeds the <cap>-byte delivery limit`.

## Texts (amends 003 "Help text")

- Help bullet: hosted `• Files over 50 MB can't be sent (Telegram's limit).`; local
  `• Files over 512 MB can't be sent.`
- Description: `… Files up to 50 MB. …` / `… Files up to 512 MB. …`
- MB figure = cap ÷ 1,048,576 rounded down in local mode (536,870,912 → 512), cap ÷ 1,000,000 in
  hosted mode (50,000,000 → 50); an operator-lowered cap shows its own figure.

## `--send-notice <chat_id>` (for the updater)

Reads ≤ 4096 bytes of UTF-8 text from stdin, sends one `sendMessage` (no preview) to `chat_id`
through the mode's endpoint, prints nothing on success, exit 0; exit 1 with
`openmedia: notice not sent (<error type>)` on failure; exit 2 on configuration error. In local
mode it first requires a healthy health file (written only once polling has started, hence after
the hosted `logOut`); otherwise it exits 1 with `openmedia: notice not sent (BotNotReady)` and
contacts nothing. It then talks to the already-running child on 127.0.0.1:8081 and never starts a server or calls
`logOut`. Never prints the chat id, token or text.
