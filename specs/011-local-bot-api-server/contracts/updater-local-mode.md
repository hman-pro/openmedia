# Contract: Updater in local mode (amends 010)

Amends 010 `spec.md` (Clarification "server can reach Telegram", FR-008, FR-010),
`contracts/updater-cli.md` (status, install-check, reasons). Without the credential files the
updater is unchanged.

## Detection

`local_mode()` is true when `<deploy_dir>/telegram-api/api_id` **or**
`<deploy_dir>/telegram-api/api_hash` exists (`os.path.lexists`; never opened, never read). The
directory name is fixed in code. Evaluated at the start of every Telegram operation (probe,
send), not once per run.

## Reachability (local mode)

`probe()` = a token-less `HEAD https://api.telegram.org/` (no redirects, 10 s timeout, proxies
ignored) returns any HTTP status. It replaces hosted `getMe` at every call site
(`engine.py` pre-swap gate, start wait, watch, rollback stability). Container health judges the
release exactly as in 010.

## Notices (local mode)

`send(text)` runs, through the existing `env -i` Compose wrapper,
`docker compose … exec -T openmedia python -m openmedia --send-notice <chat_id>` with `text` on
stdin and a 30 s timeout. Exit 0 = sent. Anything else = not sent; the notice stays in the outbox
(20 most recent) and is retried at the next flush. The token file is not read in local mode.

## install-check (local mode)

Sends its test message through `--send-notice`. If the bot is not running or is pre-011, exit 2
with `install-check: local mode needs the running bot (011 or later) to send messages`.

## status

Adds `telegram: local` or `telegram: hosted`.

## Never

- A request to `api.telegram.org` that carries the token while `local_mode()` is true.
- Reading the credential files.
- Editing compose, `deploy.env`, the token or the credential.
