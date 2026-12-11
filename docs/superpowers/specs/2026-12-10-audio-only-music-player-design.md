# Audio only plays in Telegram's music player — design

Small change, not a Spec Kit feature (operator's choice, 2026-12-10, option 1). It amends
the 003, 005 and 009 contracts directly, the same way the YouTube Music player change did
(`2026-12-08-youtube-music-player-design.md`).

## Intent

On prod in local mode (011), `Audio only` for a 3-hour ordinary YouTube video arrived as a
WebM/Opus document: the operator had to save it and open it in VLC. They want it to play in
Telegram's music player (stream, seek, background play, title and channel shown).

Two rules cause today's behavior:

1. Ranking: for ordinary videos, `Audio only` takes the highest-bitrate native audio, which
   on YouTube is Opus in WebM (itag 251). Only YouTube Music prefers AAC in M4A
   (`choices.py`, 003 `choice-policy.md` "YouTube Music extension").
2. Delivery: `send_audio` is used only on the music route (`metadata.media_kind == audio`).
   Every other audio choice is a document, even M4A (`delivery._send`, 009
   `audio-delivery.md`).

## Goals

- The `Audio only` choice on any source prefers eligible native AAC in M4A/MP4 and falls
  back to all native audio, exactly as the music route already does.
- Any selected audio option delivered as `.m4a` or `.mp3` is sent with `send_audio`
  (`title`, `performer`, `duration`, optional cover), on every source.
- Ordinary YouTube gets a small JPEG cover, chosen the same way as for YouTube Music.

## Non-goals

- No change to the video or silent-video choices, the card text, buttons, status, failures,
  refresh, or picture delivery.
- No change to the music route's ranking or delivery (it already behaves this way).
- No re-encoding, remuxing or resizing of audio or cover.

## Anti-goals

- Something that arrives today must not stop arriving. Opus/WebM or any other non-player
  format still goes as a document, and a missing or invalid cover is simply left out.
- The preference must not cost a choice: if no AAC option fits the cap (e.g. a long video
  in hosted mode, where Opus 249 fits under 50 MB but AAC 140 does not), the best fitting
  other audio is kept, as now.

## Constraints (inherited)

Byte-for-byte delivery, anonymous access, guarded transport for every fetch, the 60 s
inspect deadline, the effective cap (50,000,000 hosted, 536,870,912 local), and token/link
logging rules.

## Approaches (chosen in conversation)

1. **Prefer M4A for `Audio only` everywhere and send MP3/M4A via `send_audio`** — chosen.
   Plays in the music player; the native file is unchanged. Cost: YouTube AAC is 128 kbps
   versus Opus at roughly 130–160 kbps, inaudible for speech; files about 10% smaller.
2. Keep Opus and add an `Audio (M4A)` button. Rejected: changes the card's layout contract
   (003) for a choice rarely wanted.
3. Remux Opus to OGG and send as a voice message. Rejected: breaks the no-conversion rule,
   and a 3-hour voice note has no title and poor seeking.

## Design

1. **Ranking** (`choices.choose`): the ordinary-video loop's `AUDIO` kind uses the same
   two-step pick as the music route: `_pick_audio(mobile) or _pick_audio(all audio)`, with
   `_mobile_audio` unchanged. The `missing` reason for audio is unchanged.
2. **Delivery** (`delivery._send`): `send_audio` when the selected option is `audio` and the
   delivered file is `.m4a` or `.mp3`, whatever the route. Hints as today: `title`,
   `performer`, `duration`, cover `thumbnail`.
3. **Title hint** (my call): the first line of `title_or_caption`, at most 128 characters
   (cut with `…`). Instagram captions are long multi-line text with hashtags; a whole caption
   as a player title is unreadable and its acceptance by Telegram is undocumented. Real
   track titles are unaffected. The caption itself is unchanged.
4. **Cover** (`sources/ytdlp.py`): set `cover_url` with `_small_jpeg_cover(info)` for every
   YouTube page, not only the music route. One extra fetch of about 20 kB during inspection,
   through the existing optional cover path; failure never fails inspection. Other
   platforms: none (the card thumbnail still serves when it passes the cover check).
5. **Performer**: unchanged (`uploader`/`channel`/`creator`; music route keeps `artists`).

## Tests (written first)

- `test_choices.py`: the YouTube-like row now expects `audio` = 140 (m4a); a case where AAC
  is over the cap but Opus fits keeps Opus; a source with only Opus keeps Opus.
- Delivery: ordinary-video M4A audio → `send_audio` with title, performer, duration;
  ordinary WebM audio → `send_document`; video and picture unchanged; a long multi-line
  caption gives a single-line title of at most 128 characters.
- `ytdlp` inspection: ordinary YouTube metadata carries the small JPEG `cover_url`.
- Existing music-route tests stay green unchanged.

## Records to update

- 003 `contracts/choice-policy.md`: the YouTube-like case row and a note that every
  `Audio only` choice prefers AAC M4A/MP4.
- 003 and 001 `contracts/telegram-bot.md`: `Audio only` row → `send_audio` for M4A/MP3,
  document otherwise.
- 009 `contracts/audio-delivery.md`: the delivery table keys on the selected option, not
  the route.
- 005 `contracts/source-adapters.md`: `cover_url` for all YouTube.
- `CLAUDE.md`: "ordinary YouTube ranking is unchanged" and the 009 send rule.

## Left to the builder

Test names and fixtures; where the title shortening helper lives.

## Review outcome (2026-12-10)

A fresh reviewer found no arrival regression. Applied:
- A `BadRequest` from `send_audio` (a definite rejection, nothing posted) retries once with
  `send_document` and the same bytes inside the same deadline, so a file Telegram refuses as
  audio still arrives the way it did before. Timeouts and blocks are not retried.
- Ordinary `Audio only` filters sizes over all audio before preferring AAC, so an unknown-size
  AAC never beats a known-size option that fits. The music route keeps its 005 rule.
- Stale statements in 003 `spec.md`/`research.md` and the 006 contract amended.

Deferred minors (both resolved 2026-12-11): AAC in an audio-only `.mp4` file is preferred but
went as a document (no current source emits one); it now goes with `send_audio`, and a
`BadRequest` still falls back to one `send_document`. `_player_title` cut by code point; it now
cuts between whole graphemes, with the same helper as the 006 labels. It also applies to the music
route (titles over 128 characters or several lines).
