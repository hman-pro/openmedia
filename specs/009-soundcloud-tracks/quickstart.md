# Quickstart: validating SoundCloud tracks

Links stay out of Git. Live and e2e cases read the private manifest
`~/.config/openmedia/live-sources.json`.

## 1. Controlled

```bash
uv sync --locked --group dev
uv run pytest                                  # full controlled suite; network disabled
uv run pytest -k "soundcloud or hls or audio_delivery or short_link"
```

Expected:
- Recognition covers every route in [data-model.md](data-model.md).
- The playlist parser refuses each forbidden tag.
- The segmented download writes the exact concatenation and enforces cumulative limits.
- Expiry refresh restarts from piece one.
- `preview_only` is raised for preview-only fixtures.
- Delivery calls `send_audio` with metadata for SoundCloud, and since 2026-12-08 for YouTube Music
  M4A/MP3 too ([design](../../docs/superpowers/specs/2026-12-08-youtube-music-player-design.md)); other music formats use `send_document`.
- Every pre-existing test passes unchanged.

## 2. Live source matrix (opt-in)

Add these cases to the private manifest:
- `soundcloud-track`: a public HLS AAC track under 40 minutes;
- `soundcloud-short-link`: an `on.soundcloud.com` link;
- `soundcloud-preview`: a preview-only track, expected refusal `preview_only`.

```bash
uv run --locked pytest -m live tests/live/test_sources.py
```

Expected:
- Every required case passes.
- The track downloads through the product transport, its bytes equal the joined pieces, and
  ffprobe shows one AAC stream.
- The short link resolves with one `HEAD`.
- The preview is refused.

## 3. Dev bot (e2e)

```bash
scripts/dev.sh                                  # dev bot, token from Keychain
uv run --group e2e pytest -m e2e                # includes the SoundCloud audio case
```

Expected:
- The SoundCloud case arrives as an **audio** message (not a document) with title, performer
  and duration.
- The received bytes equal the native joined pieces.
- The bot log has no traceback and no token-shaped string.

Manual check on an iPhone (SC-006): the audio plays in the music player, shows its length and
seeks.

## 4. Release gates

The no-cache inventory and source-policy resolution (no dependency change expected), branch CI
on both architectures, then the release and host acceptance of feature 008.
