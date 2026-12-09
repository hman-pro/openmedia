# Quickstart: validating feature 011

## Controlled (no network)

```bash
uv sync --locked --group dev
uv run pytest            # includes the fake local server, child supervision, updater local mode
```

Expected: all pass; hosted-mode tests unchanged in meaning (SC-003).

## Image

```bash
docker build -t openmedia:011 .
scripts/smoke-container.sh openmedia:011     # --version, volume layout, tmpfs, read-only
```

Expected: `telegram-bot-api --version` prints `Bot API 10.5`; smoke passes.

## Live, operator-run (dev bot; reads the Keychain, logs the dev bot out of the hosted API)

Credential in the Keychain as `openmedia-api-id` / `openmedia-api-hash`; dev token as
`openmedia-bot-test-token`.

1. `scripts/dev.sh` with a local `telegram-bot-api` binary (or the image) → console shows
   `delivery=local (max 536870912 bytes)`.
2. Send `https://www.youtube.com/watch?v=js6zXgxk0cQ` → card offers `Audio only`; tap → the file
   arrives byte-identical (SC-001), under 3 minutes.
3. e2e suite against the dev bot in local mode: unchanged cases pass.
4. Block outbound traffic to Telegram for 3 minutes → `--healthcheck` reports stale within
   ~2 minutes; restore → healthy again (FR-013).
5. Stop, remove the credential, start in hosted mode → reaches Telegram within 10 minutes
   (SC-005).

## Updater (Lima VM or prod, operator-run)

1. Local-mode host, updater installed → `openmedia-updater status` shows `telegram: local`.
2. Publish/accept a newer release → updated, one message arrives (through `--send-notice`).
3. Capture the host's outbound connections during a run → no `api.telegram.org` request carries
   the token (SC-004).

Record results in [validation.md](validation.md).
