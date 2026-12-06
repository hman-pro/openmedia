# Research: SoundCloud Tracks

Evidence was gathered on 2026-12-06 with yt-dlp 2026.8.19 without `curl_cffi`, matching the
product, from the maintainer workstation and the production network (a throwaway read-only
preview.9 container). Raw output lives in scratch, outside Git; the summary is in
[proposal.md](proposal.md). Example URLs are public yt-dlp test tracks and stay out of
version control.

## R1. Which formats does SoundCloud offer a logged-out visitor?

- **Decision**: SoundCloud is accepted as offering three kinds of format:
  - HLS AAC (`hls_aac_160k`, `hls_aac_96k`) for current uploads;
  - progressive plus HLS MP3 (`http_mp3_0_0`, `hls_mp3_0_0`) for some older uploads;
  - `*_preview` formats only, for preview-restricted tracks.
- **Evidence**:
  - Three full tracks returned only the two AAC HLS formats.
  - A secret-link mix returned only the MP3 pair.
  - A major-label track returned only `hls_mp3_0_1_preview` and `http_mp3_0_1_preview`, both
    at duration 30.0 and preference −10.
  - The production network gave the same results.
- **Alternatives**: the artist's original-file download was rejected because it needs a
  login (HTTP 401, "only available for registered users").

## R2. How is a preview recognized?

- **Decision**: a format is a preview when its `format_id` ends with `_preview` or its
  `preference` is −10. This is the extractor's own marking, derived from `snipped`,
  `/preview/` in the URL, or a `/0/30/` stream path. Previews are never options. If every
  audio-capable format is a preview, inspection raises `preview_only`.
- **Rationale**: FR-008 forbids judging by duration; a complete 25-second track must pass.
- **Alternatives**:
  - Duration ≤ 30 s: rejected, because it misjudges short complete tracks.
  - Comparing the API's `full_duration`: not exposed in the normalized info.

## R3. How is an HLS track downloaded?

- **Decision**: a segmented download inside the guarded transport:
  1. Fetch the media playlist with `fetch_metadata` (8 MiB limit).
  2. Parse it strictly:
     - `#EXTM3U` first;
     - no `#EXT-X-STREAM-INF` (it must be a media playlist);
     - `#EXT-X-ENDLIST` present;
     - no `#EXT-X-KEY` other than `METHOD=NONE`;
     - no `#EXT-X-DISCONTINUITY` and no `#EXT-X-BYTERANGE`;
     - at most one `#EXT-X-MAP` with a URI, which must come before the first segment;
     - 1 to 2,000 segments;
     - every URI resolved against the playlist URL, `https` only, at most 4,096 characters.
  3. Call a new `GuardedHTTPTransport.download_pieces(urls, destination, …)`. It writes the
     pieces in order into one owned file, sharing a single cumulative output, workspace and
     deadline budget, and deletes the partial file on any failure.
- **Rationale**:
  - The file is exactly the source's bytes in playlist order (FR-004).
  - Every request keeps the transport's public-address pinning, redirect policy and byte
    limits.
  - The spike's joined file (3,638,122 bytes) played, showed its length and seeked on iPhone.
    Its audio payload SHA-256 matched an FFmpeg `-c copy` rewrap, so joining loses nothing.
- **Alternatives**:
  - yt-dlp's HLS downloader (`hlsnative`): rejected. It opens its own connections outside the
    guarded transport and cannot enforce the cumulative output limit before writing.
  - FFmpeg reading the playlist: rejected. It breaks "FFmpeg only reads local files" and
    bypasses the transport.
  - Joining and then rewrapping with FFmpeg: unnecessary, since the iPhone check passed
    without it, and it would rewrite container bytes.

## R4. How do short links resolve?

- **Decision**: `on.soundcloud.com/<code>` resolves with one anonymous `HEAD` and no
  following, the same as `lnkd.in`. The `Location` must be https on `soundcloud.com`,
  `www.soundcloud.com` or `m.soundcloud.com`, port 443 or default, with no credentials. The
  query (`utm_*`, `si`) is dropped and the path re-recognized.
  - A track route resolves.
  - A collection route raises `unsupported_collection`.
  - Any other SoundCloud path is `not_a_track`.
  - A host outside SoundCloud is `outside_soundcloud`.
  - A second `on.soundcloud.com` hop is `too_many_redirects`.
- **Evidence**: a real app share link, published in yt-dlp issue #12751, answered `HEAD` and
  `GET` with one `302` to `https://soundcloud.com/<artist>/<track>?utm_source=mobi&utm_campaign=social_sharing&si=…`.
  An unknown code answered `404`.
- **Implementation choice**: one generic resolver, parameterized per platform (short host,
  allowed destination hosts, accepted route kinds, outcome names). `linkedin.resolve_short_link`
  stays as a wrapper so 004 behaviour and tests are unchanged.
  `RESOLUTION_FAILURES` gains `outside_soundcloud` and `not_a_track`, an additive change to the
  004 data model.

## R5. What is a SoundCloud track's identity?

- **Decision**: `media_id` is `<artist>/<track>`, lower-cased, plus `/s-<token>` with the token's
  case kept. The canonical address is `https://soundcloud.com/<media_id>`. Normalization keeps
  the route's identity and canonical address, as YouTube Music does, and never uses yt-dlp's
  numeric `id`.
- **Evidence**:
  - Slugs are case-insensitive: the mixed-case and lower-case addresses of one track both
    answered `200`.
  - yt-dlp's `id` is numeric (for example `340344461`) and never matches the route.
  - `webpage_url` keeps the secret token.
- **Consequence**: `_bind_identity` accepts a short link whose inspection returns a
  `soundcloud` audio route. Refresh compares route identity, so expiry refresh works
  unchanged.

## R6. How does the size margin work?

- **Decision**: for SoundCloud HLS formats, the size estimate (`filesize_approx`) is multiplied
  by 1.03 and kept `estimated`. The existing `_size_filter` then picks 96 kbps where 160 kbps
  would probably overflow. A download that still overflows ends in `too_large`; there is no
  second attempt.
- **Evidence**: the spike's real fMP4 file was 3,638,122 bytes against an estimate of 3,602,680,
  0.98% larger: per-piece `styp`/`sidx`/`moof` boxes plus the init piece.

## R7. Which progressive MP3 formats are accepted?

- **Decision**: for SoundCloud audio only, accept yt-dlp protocol `http` when the URL scheme is
  `https`. The transport refuses anything else anyway. Add `mp3` to the audio extension set for
  SoundCloud only. When a progressive and an HLS format share codec and bitrate, drop the HLS
  one, so the single file on the existing download path is preferred.
- **Evidence**: `http_mp3_0_0` has protocol `http` but a `https://cf-media.sndcdn.com/…` URL.
- **Validation**: an MP3 signature check, `ID3` or an MPEG frame sync (`0xFF`, top three bits
  of the next byte set). ffprobe stream checks ignore attached-picture streams, since an MP3
  `ID3` cover appears as a video stream with `disposition.attached_pic=1`.

## R8. How is the track delivered as playable audio?

- **Decision**: `send_audio` for `platform == "soundcloud"` with an audio option. It carries:
  - the caption and filename from feature 006;
  - `title` from the source title;
  - `performer` from the uploader, omitted when missing;
  - `duration` from the measured length, falling back to the source duration;
  - `thumbnail` from the inspect thumbnail file, only when it is a JPEG ≤ 200,000 bytes with
    both dimensions ≤ 320 (read from the JPEG SOF marker in pure Python, never re-encoded).
- **Cover source**: for SoundCloud, normalization picks the `t300x300` artwork variant as
  `thumbnail_url` when yt-dlp lists one, so one fetch serves both the card picture and the
  audio cover.
- **Evidence**: the spike's `sendAudio` calls returned `audio`, `audio/mp4`, duration 180 for
  both files.
- **Unchanged**: YouTube Music stays on `send_document`, and the uncertainty and retry
  semantics of `deliver_media` are untouched.

## R9. What does the user see for each refusal?

- **Decision**:
  - `preview_only`: "SoundCloud only offers a preview of this track without logging in. Send
    another public track link."
  - Short link, unresolved: "That SoundCloud link could not be opened. Send the track's full
    soundcloud.com address."
  - Short link, not a track: "That SoundCloud link does not lead to a supported track. Send a
    public SoundCloud track link."
  - Everything else reuses existing text: `unsupported_collection`, `unavailable`, `too_large`,
    `rate_limited`, `timeout`.
  - `failure_next_step` gains an optional `platform` argument so the short-link text names the
    right platform; LinkedIn's text stays byte-identical.
