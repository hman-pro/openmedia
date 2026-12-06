# Data Model: SoundCloud Tracks

Additions to existing entities. Nothing is persisted; every value lives in memory for one
request, as in features 001–006.

## SourceRoute (extended)

| Field | SoundCloud track | SoundCloud short link |
|---|---|---|
| `platform` | `"soundcloud"` | `"soundcloud"` |
| `media_id` | `<artist>/<track>` lower-cased, plus `/s-<token>` with the token's case kept | the short code (placeholder until resolved) |
| `canonical_url` | `https://soundcloud.com/<media_id>` (query dropped; a fragment is refused, as on every route) | `https://on.soundcloud.com/<code>` |
| `route_kind` | `"audio"` | `"short_link"` |
| `urn_kind` | `None` | `None` |

Validation:
- An artist or track segment matches `[A-Za-z0-9_-]{1,255}`.
- A secret token matches `s-[A-Za-z0-9]{1,64}`.
- A short code matches `[A-Za-z0-9]{1,32}`.

Reserved first segments, which are never artists, give `unsupported_url`:
`discover`, `stream`, `search`, `you`, `upload`, `charts`, `pages`, `terms-of-use`, `settings`,
`messages`, `notifications`, `people`, `popular`, `tags`, `jobs`, `imprint`, `mobile`, `apps`,
`pro`, `premium`, `connect`, `signin`, `logout`.

Collection routes give `unsupported_collection`:
- a profile `/<artist>`;
- `/<artist>/<word>…` where `<word>` is one of `sets`, `albums`, `tracks`, `popular-tracks`,
  `reposts`, `likes`, `spotlight`, `toptracks`;
- the first segment `stations`.

Everything else, including `/<artist>/<track>/<x>` where `<x>` is not a secret token (for
example `comments`), gives `unsupported_url`, as do the profile pages
`/<artist>/comments`, `/followers` and `/following`.

## ErrorCategory (extended)

| Value | Stage | Meaning |
|---|---|---|
| `preview_only` | inspection | Every audio format SoundCloud offers a logged-out visitor is a preview |

## ResolutionOutcome / `RESOLUTION_FAILURES` (extended, additive to 004)

| Outcome | Category | Meaning |
|---|---|---|
| `outside_soundcloud` | `short_link_not_post` | The redirect leaves `soundcloud.com`, `www.` or `m.` |
| `not_a_track` | `short_link_not_post` | The redirect is on SoundCloud but is not a track or collection route |

LinkedIn outcomes are unchanged. `not_found`, `no_redirect`, `too_many_redirects`, `timed_out`
and `unreachable` apply to both platforms.

## MediaMetadata (SoundCloud values)

| Field | Value |
|---|---|
| `platform` | `"soundcloud"` |
| `media_id`, `canonical_url` | from the route (R5) |
| `title_or_caption` | the yt-dlp `title` |
| `creator` | the yt-dlp `uploader`; used as the audio `performer` |
| `duration_seconds` | the yt-dlp `duration` |
| `thumbnail_url` | the `t300x300` thumbnail when listed, otherwise the yt-dlp `thumbnail` |
| `media_kind` | `AUDIO` |

## FormatOption (SoundCloud values)

| Field | HLS AAC | Progressive MP3 | HLS MP3 |
|---|---|---|---|
| `adapter` | `yt_dlp` | `yt_dlp` | `yt_dlp` |
| `media_type` | `audio` | `audio` | `audio` |
| `extension` | `m4a` | `mp3` | `mp3` |
| `mime_type` | `audio/mp4` | `audio/mpeg` | `audio/mpeg` |
| `size_kind` | `estimated` (×1.03) | from yt-dlp | `estimated` (×1.03) |
| `transport_ref.protocol` | `"hls"` | absent | `"hls"` |
| `transport_ref.url` | the media playlist URL | the file URL | the media playlist URL |

Rules:
- Previews never become options.
- An HLS format is dropped when a progressive format has the same `acodec` and bitrate.

## HlsMediaPlaylist (transient, download only)

| Field | Rule |
|---|---|
| `init_url` | `None`, or one absolute https URL from `EXT-X-MAP` |
| `segment_urls` | 1–2,000 absolute https URLs in playlist order |

Refused as `format_unavailable`:
- a missing `#EXTM3U` or `#EXT-X-ENDLIST`;
- a master playlist;
- encryption;
- a discontinuity;
- byte ranges;
- more than one map;
- a map after the first segment;
- a non-https or over-long URI.

## Audio delivery (Telegram call, not stored)

| Parameter | Source |
|---|---|
| `audio` | the downloaded file, unchanged |
| `caption`, `filename` | the feature 006 `DeliveryLabels` |
| `title` | `MediaMetadata.title_or_caption`, omitted if missing |
| `performer` | `MediaMetadata.creator`, omitted if missing |
| `duration` | the measured duration, else the source duration, rounded to whole seconds |
| `thumbnail` | the work-directory `thumbnail.jpg`, only if it is a JPEG ≤ 200,000 bytes and ≤ 320×320 |
