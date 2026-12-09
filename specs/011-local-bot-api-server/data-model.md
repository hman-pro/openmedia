# Data Model: Files up to 512 MiB through a Local Bot API Server

No persistent data. All entities live in process memory or are files the operator owns.

## DeliveryMode

| Value | Chosen when | Effective cap | Bot API endpoint |
|---|---|---|---|
| `hosted` | no credential file present (or the credential directory is absent) | `OPENMEDIA_MAX_FILE_BYTES` (≤ 50,000,000) | `https://api.telegram.org/bot` |
| `local` | both credential files present and valid | `OPENMEDIA_LOCAL_MAX_FILE_BYTES` (≤ 536,870,912, default 536,870,912) | `http://127.0.0.1:8081/bot`, `local_mode=True` |

Exactly one file present, or an invalid value → `ConfigError` naming the file. Fixed for the life
of the process.

## TelegramApiCredential

- `api_id`: 1–10 ASCII digits, value > 0.
- `api_hash`: exactly 32 lowercase hex characters.
- Files: regular, ≤ 128 bytes, ASCII, one optional trailing `\n`/`\r\n`.
- Never in `repr`, logs, errors or argv; held by `Settings` with `repr=False` and passed only to
  the child's environment as `TELEGRAM_API_ID` / `TELEGRAM_API_HASH`.

## Settings (additions)

| Field | Source | Default | Rule |
|---|---|---|---|
| `delivery_mode` | credential files | `hosted` | above |
| `telegram_api` | credential files | `None` | `repr=False` |
| `telegram_api_dir` | `OPENMEDIA_TELEGRAM_API_DIR` | `/run/openmedia/telegram-api` | absolute |
| `max_file_bytes` | hosted: `OPENMEDIA_MAX_FILE_BYTES`; local: `OPENMEDIA_LOCAL_MAX_FILE_BYTES` | 50,000,000 / 536,870,912 | ≤ mode ceiling |
| `work_dir` | hosted: `OPENMEDIA_WORK_DIR`; local: `OPENMEDIA_LOCAL_WORK_DIR` | `/tmp/openmedia` / `/var/lib/openmedia/work` | absolute |
| `workspace_bytes` | hosted: `OPENMEDIA_WORKSPACE_BYTES`; local: `OPENMEDIA_LOCAL_WORKSPACE_BYTES` | 128 MiB / 2 × cap × `max_workers` | ≥ 2 × cap |
| `health_path` | `OPENMEDIA_WORK_DIR` / `.openmedia-health.json` | — | always the hosted work dir (tmpfs) |

Hosted-mode values and validation are unchanged. Local-only variables are ignored in hosted mode
and by pre-011 images.

## BotApiServer (runtime, local mode only)

States: `starting` → `ready` (TCP accept on 127.0.0.1:8081 within 30 s) → `stopping` → `exited`.
`starting` timeout or any exit while `ready` → bot exits non-zero no sooner than 60 s after the
server started. Output discarded.

## Reachability (local mode only)

`last_reachable`: wall time of the last token-less HTTPS response from `https://api.telegram.org/`
(checked every 30 s, 10 s timeout). A successful local `getUpdates` refreshes health only while
`now - last_reachable < 90 s`.

## Updater additions (host)

- `local_mode()`: `<deploy_dir>/telegram-api/api_id` or `…/api_hash` exists (never opened).
- Outbox unchanged (20 most recent).
