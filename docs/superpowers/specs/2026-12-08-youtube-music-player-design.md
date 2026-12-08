# YouTube Music tracks in Telegram's music player — design

Small change, not a Spec Kit feature (operator's choice, 2026-12-08). It amends the 005 and
009 contracts directly.

## Intent

A YouTube Music track should arrive the way a SoundCloud track does since 009: in
Telegram's music player with title, artist, length, seek controls and a cover, instead of
as a document that has to be opened. 009 named this as a separate follow-up.

## Goals

- YouTube Music audio in M4A or MP3 is sent with `send_audio`: `title`, `performer`,
  `duration`, and a cover `thumbnail` when one passes the existing cover check.
- The card keeps its full-size picture (today `maxresdefault.webp`, 1280 px).

## Non-goals

- No change to ranking, the card text, the status line, failures, or refresh.
- No change to ordinary YouTube, SoundCloud, or any video or picture delivery.
- No re-encoding, cropping or resizing of the audio or the cover. A cover that fails the
  check is dropped (009 R8 rule, unchanged).

## Anti-goals

- A track that used to arrive must never fail to arrive because of this change. If the
  format isn't a type Telegram's player accepts, or the cover is missing or invalid, it
  falls back to today's behavior (document, or no cover).

## Constraints (inherited)

Byte-for-byte delivery, anonymous access, the guarded transport for every fetch, the 60 s
inspect deadline, and the 50,000,000-byte cap all still apply. The cover fetch runs in the
worker during inspection, like the card thumbnail.

## Approaches considered for the cover

Live probe 2026-12-08 (`music.youtube.com/watch?v=PP8IDd0eO6M`): the card thumbnail is
1280 px WebP, so it can never pass Telegram's cover limits (JPEG, ≤ 200 kB, ≤ 320 px). A
320×180 `mqdefault.jpg` is listed.

1. **Second small cover fetch** — chosen. The card stays sharp and the player gets a cover.
   Costs one extra fetch of about 20 kB during inspection and one optional metadata field.
2. One 320 px JPEG for both, as SoundCloud does. Rejected: every YouTube Music card picture
   drops from 1280 px to 320 px.
3. No cover. Rejected: the cover is a big part of the player experience.

## Design

1. **Delivery rule** (`delivery._send`): use `send_audio` when the request is on the music
   route (`metadata.media_kind` is AUDIO), the selected option is audio, and the delivered
   file is `.m4a` or `.mp3`. This covers SoundCloud (as today) and YouTube Music. Anything
   else on the music route (e.g. WebM/Opus fallback) stays `send_document`. The rule keys
   on the music route, not on `media_type == AUDIO`, so an ordinary-YouTube audio choice,
   if one exists, keeps today's behavior.
2. **Cover URL** (`sources/ytdlp.py`): on the YouTube music route, pick the largest
   thumbnail from yt-dlp's `thumbnails` whose URL path ends `.jpg` and whose listed width
   and height are both 1..320. Entries without dimensions are skipped. Store it in a new
   optional `MediaMetadata.cover_url` (validated like `thumbnail_url`). SoundCloud leaves
   it empty because its card thumbnail already serves as the cover.
3. **Cover fetch** (`sources.fetch_optional_thumbnail` or a sibling): when `cover_url` is
   set, fetch it through the guarded transport with the thumbnail limit and deadline. Save
   it as `cover.jpg` in the request's work directory only if it is `image/jpeg` with a JPEG
   signature. Any failure means no cover and never fails inspection.
4. **Cover check** (`delivery.cover_thumbnail`): read `cover.jpg` first, then
   `thumbnail.jpg` (SoundCloud). Both go through the same check: regular file, ≤ 200,000
   bytes, JPEG, SOF dimensions 1..320.
5. **Performer** (`sources/ytdlp.py`): on the music route, `creator` prefers yt-dlp's
   `artists` (joined with ", "), then `artist`, then today's uploader/channel/creator chain.
   This avoids "Artist - Topic" from auto-generated channels.

## Records to update

- 005 contracts (`telegram-bot.md`, `source-adapters.md`): YouTube Music is now sent with
  `send_audio` for M4A/MP3 and as a document otherwise; the cover and performer rules.
- 009 `contracts/audio-delivery.md`: the delivery table row "YouTube Music audio
  (unchanged) → `send_document`" changes; it points to this design.
- 001 `data-model.md`: the `cover_url` field.
- `CLAUDE.md`, YouTube Music (005) and SoundCloud (009) paragraphs: "sent as a document" /
  "YouTube Music stays a document" become the new rule.
- e2e: `tests/e2e/test_delivery.py:24` expects `"document"` for youtube-music, and the
  `test_music.py` docstring says "native audio document". Both change to audio.
- `specs/009-soundcloud-tracks` follow-up list: this item is done.

## Calls I made (please check)

- Player only for `.m4a`/`.mp3`, based on Telegram's documented `sendAudio` formats; the rare
  WebM/Opus fallback stays a document.
- `creator` changes for the YouTube music route. Today `creator` is used only as the
  `sendAudio` performer, so the card and filenames are not affected.
- The cover is the 320×180 16:9 thumbnail as listed. Telegram crops it for display; we
  don't crop.

## Left to the builder

- Whether the cover fetch extends `fetch_optional_thumbnail` or is a sibling call in
  `workers.py`, and how `cover_url` crosses the worker JSON boundary.
- Fixture updates: `tests/fixtures/ytdlp/youtube-music.json` gains `artists` and a
  `thumbnails` list. Record its provenance in `PROVENANCE.md`.
- Verification: controlled tests first (TDD), full `uv run pytest`, then one live
  YouTube Music delivery through the dev bot (e2e `test_music.py` and
  `test_delivery.py` youtube-music case).
