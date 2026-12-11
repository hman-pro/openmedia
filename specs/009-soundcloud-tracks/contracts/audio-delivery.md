# Contract: SoundCloud audio delivery and text

This contract extends the 001/003 Telegram contracts and feature 006 titles.

## Card and status

- The YouTube Music automatic audio flow applies: `Checking link…`, then the card with the
  cover as its picture when one was fetched.
- The status line reads `Audio only — downloading…`, then the existing sending and completed
  lines.
- There are no buttons.

## Delivery (`delivery._send`)

Amended 2026-12-08 ([design](../../../docs/superpowers/specs/2026-12-08-youtube-music-player-design.md)): YouTube Music M4A/MP3 joined this path.

Amended again 2026-12-10 ([design](../../../docs/superpowers/specs/2026-12-10-audio-only-music-player-design.md)): the rule keys on the selected option, not the route. Amended 2026-12-11: AAC in an audio-only
`.mp4` (the M4A container under another name) joins it; the player title is cut between whole
graphemes.

| Condition | Telegram method |
|---|---|
| the selected option is `audio` and the file is `.m4a`, `.mp3`, or `.mp4` with AAC audio (any route: SoundCloud, YouTube Music, ordinary YouTube, Instagram, …) | `send_audio` |
| other audio (e.g. WebM/Opus, non-AAC `.mp4`) | `send_document` |
| `send_audio` rejected with `BadRequest` (definite, nothing posted) | one `send_document` retry with the same bytes, inside the same deadline |
| video or silent video (unchanged) | `send_video` |
| everything else (unchanged) | `send_document` |

`send_audio` parameters:
- `audio`: the downloaded file, unchanged.
- `caption`, `filename`, `parse_mode=None`, timeouts: the same as other methods.
- `title`: the first non-blank line of the source title or caption, at most 128 characters
  (cut with `…`), when present.
- `performer`: `metadata.creator`, when present (YouTube Music: credited artists first).
- `duration`: whole seconds, the measured duration first.
- `thumbnail`: the request's `cover.jpg` if it passes the cover check, else its
  `thumbnail.jpg` if that passes. No thumbnail otherwise. `cover.jpg` is fetched during
  inspection from `MediaMetadata.cover_url` (every YouTube page since 2026-12-10; JPEG responses only).

Cover check, pure Python, read-only:
- the file is a regular file inside the owned request directory;
- its size is ≤ 200,000 bytes;
- it starts `FF D8 FF`;
- the first SOF0–SOF15 marker (excluding DHT C4, JPG C8, DAC CC) gives height and width, both
  in 1..320.

Any read or parse failure means no thumbnail; it never fails delivery.

Delivery outcomes, uncertainty (`unknown` on timeout) and retry rules are those of
`deliver_media`, unchanged.

## Refusal text

| Category | Platform | Text |
|---|---|---|
| `preview_only` | soundcloud | "SoundCloud only offers a preview of this track without logging in. Send another public track link." |
| `short_link_unresolved` | soundcloud | "That SoundCloud link could not be opened. Send the track's full soundcloud.com address." |
| `short_link_not_post` | soundcloud | "That SoundCloud link does not lead to a supported track. Send a public SoundCloud track link." |
| `short_link_unresolved`, `short_link_not_post` | linkedin | unchanged, byte-identical |
| `unsupported_collection`, `unavailable`, `too_large`, `rate_limited`, `timeout`, `no_native_audio` | soundcloud | existing text |

`preview_only` is a terminal checking-stage failure: the card is closed and no file is sent.
