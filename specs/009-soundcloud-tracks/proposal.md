# Feature 009 input: SoundCloud tracks

**Recorded**: 2026-12-06

**Branch**: `009-soundcloud-tracks`

**Status**: Agreed design-conversation input for `$speckit-specify` and notes for `$speckit-plan`; not a generated specification.

Two parts:
1. The text to pass to `/speckit-specify`: what is built and why, written for the user.
2. Notes for `/speckit-plan`: how to build it, using the step-0 evidence.

---

## Part 1: `/speckit-specify` text

Support public SoundCloud tracks. A user sends one public SoundCloud track link in a private
chat with the bot and receives the whole track as audio that plays inside Telegram's music
player. No choices are offered: as with YouTube Music (feature 005), the card shows
`Audio only — downloading…` and the bot then sends exactly one file. The file is SoundCloud's
own encoded audio, never re-encoded.

**Unlike YouTube Music, the track arrives as playable audio, not as a document.** It is sent
with Telegram's audio method, so it opens in the in-app music player with the title and artist
shown, its length, play and seek controls. YouTube Music keeps sending documents; switching it
over is a separate follow-up.

**Links accepted.** Each of these names one track:
- `soundcloud.com/<artist>/<track>`
- `m.soundcloud.com/<artist>/<track>`
- `www.soundcloud.com/<artist>/<track>`
- a secret track link `soundcloud.com/<artist>/<track>/s-<token>`, which the artist shares
  with people who have the link; it opens without logging in.
- the phone app's share link `on.soundcloud.com/<code>`. It is followed safely to the track
  address, the same way feature 004 follows LinkedIn's `lnkd.in` links: anonymous, no cookies
  kept, at most one redirect, the destination must be a SoundCloud track address, all within
  the existing inspect deadline. Tracking parameters are dropped.

Without short links, phone users can't use the feature, which is what happened to LinkedIn
before feature 004.

**Quality.** The bot picks the best native audio that fits the 50 MB delivery cap:
1. AAC 160 kbps first;
2. AAC 96 kbps when 160 kbps would exceed the cap;
3. for tracks offered only as MP3, that MP3.

This is the same preference rule as YouTube Music: eligible AAC in M4A first, then all other
native audio. In practice 160 kbps fits up to about 41 minutes and 96 kbps up to about 69.

**Refusals.** Each is shown in the card, with no file sent:
- **Preview only.** Some tracks, typically major-label releases, give a logged-out visitor
  only a 30-second preview. The bot refuses these with its own message, for example
  "SoundCloud only offers a 30-second preview of this track without logging in." A preview
  is never sent as if it were the track.
- **Too long.** A track over the cap at every quality (most DJ mixes and long podcasts) gets
  the existing too-large refusal.
- **Not one track.** Sets, albums, playlists, profiles, likes, reposts and stations get the
  existing "send one item" refusal, as YouTube Music's collection links do.
- **Not available.** Deleted, private, geo-blocked or login-only tracks get the existing
  unavailable refusal.
- **Bad short link.** A short link that doesn't resolve, or leads somewhere other than a
  track, gets the same kind of explanation as an unresolved LinkedIn short link.

**Title and filename.** Caption and filename follow feature 006: the track title, with the
selected suffix rule. The audio carries the uploader as artist, the track title and the
duration as Telegram metadata. Where SoundCloud provides cover art, it is attached as the audio
thumbnail; if that fails, the audio is sent without it.

**Out of scope:**
- anything that needs a SoundCloud login: Go+ tracks, and the artist's original-file download,
  which SoundCloud gives only to logged-in users;
- playlists and sets;
- other short-link hosts;
- TikTok;
- changing YouTube Music's delivery.

**Constraints:**
- All rules from features 001–008 remain in force: anonymous access, the 50 MB cap, fixed
  deadlines, in-memory state, privacy and diagnostics, one container.
- No new service or new dependency.
- yt-dlp 2026.8.19, as already pinned, supports SoundCloud.

**Success:**
- A public track link from a phone (short link) or a browser (full link) produces one
  playable audio message in Telegram, with the right title, artist and length.
- The audio stream bytes are exactly SoundCloud's.
- A preview-only track is refused rather than sent.
- Existing sources behave exactly as before.

---

## Part 2: notes for `/speckit-plan`

### Step-0 evidence (2026-12-06)

Probed with yt-dlp 2026.8.19 without `curl_cffi`, which matches the product, from both the
Mac and the production network. Scratch output:
`/private/tmp/claude-501/s/974384260903/scratchpad/step0/`.

- Full tracks come as HLS only: `hls_aac_160k` and `hls_aac_96k`, `m3u8_native`.
  - The playlist is VOD with no `EXT-X-KEY`, using fragmented MP4: one `EXT-X-MAP` init.mp4
    plus about 19 `.m4s` pieces, each up to 10 s.
  - Segment URLs are signed and expire (`expires=`).
- Older tracks can offer `http_mp3_0_0`, plain progressive MP3, plus `hls_mp3_0_0`.
- Preview-only tracks expose only `*_preview` formats: preference −10, duration 30.0, MP3,
  HTTP and HLS. The extractor marks a preview by `snipped`, `/preview/` in the format URL, or
  `/0/30/` in the stream URL. The plan should derive "preview only" from the normalized
  formats, never from the duration alone.
- The original download needs a login (401, "only available for registered users"), so it
  is out.
- A secret `/s-<token>` link works anonymously.
- The extractor scrapes a public `client_id` from SoundCloud's web assets. This is not a
  credential; the product already sets `cachedir: False`, so nothing is persisted.
- The extractor has no handler for `on.soundcloud.com`. Its redirect shape still has to be
  confirmed against a real app share link before the recognizer is written.

**Delivery spike, operator-checked on iPhone.** One track was played both ways through the
dev bot with `sendAudio` (title, performer, duration):
- **A**: the pieces joined as received, 3,638,122 bytes.
- **B**: an FFmpeg `-c copy` rewrap to non-fragmented M4A.

Telegram stored both as `audio`, `audio/mp4`, 180 s, and both played, showed 3:00 and seeked
on iPhone. The audio payloads of A and B have the same SHA-256. **Decision: A.** No FFmpeg step
for SoundCloud: the delivered file is SoundCloud's own bytes in playlist order.

### Rulings to record (operator-approved in the 2026-12-06 design conversation)

1. **Native bytes.** Amend `CLAUDE.md` "Deliver source-encoded streams" and the 001
   source-adapter contract. A choice may also be one native upstream audio stream delivered as
   the source's own HLS segments (init segment, then media segments in playlist order),
   concatenated byte-for-byte.
   - Only for unencrypted VOD playlists whose pieces are fragmented MP4, or MP3 frames.
   - Live, encrypted (`EXT-X-KEY`) or discontinuous (`EXT-X-DISCONTINUITY`) playlists, and
     byte-range sub-segments unless they are explicitly handled, are refused as
     `format_unavailable`.
   - FFmpeg still only reads local files and is not used on this path.
2. **Audio delivery.** For SoundCloud only, delivery uses `sendAudio` with title, performer,
   duration and an optional thumbnail. These are metadata hints, as `sendVideo` already
   receives (`delivery.py:65`); the uploaded bytes are unchanged.

### Design points for the plan

**Recognition, in `sources/__init__.py`:**
- New platform `soundcloud`, with `route_kind` `audio`.
- Hosts: `soundcloud.com`, `www.`, `m.`, `on.soundcloud.com`.
- Track route: two path segments, plus an optional third `s-<token>`. Reserved first segments
  (`discover`, `stream`, `search`, `you`, `upload`, `charts`, `pages`, `terms-of-use`, …) and
  second segments `sets`, `albums`, `tracks`, `reposts`, `likes`, `popular-tracks`, `spotlight`,
  `comments`, `followers`, `following` are refused. `sets` and other collections become
  `unsupported_collection` or `music_collection` (the plan picks one); everything else becomes
  `unsupported_url`.
- The canonical URL keeps the secret token and drops the query.
- `allowed_extractors` gains `Soundcloud` only, not `SoundcloudSet` or `SoundcloudUser`.

**Short links:** reuse the feature 004 resolver pattern and its `RESOLUTION_FAILURES`
outcomes, generalized so it isn't LinkedIn-specific:
- one hop, anonymous;
- the destination must recognize as a SoundCloud track route;
- diagnostics only through `openmedia.diagnostic`.

**Normalization, in `sources/ytdlp.py`:**
- Today `ALLOWED_PROTOCOLS = {"https"}` drops every HLS format. Allow `m3u8_native` **only**
  for platform `soundcloud` with an audio-only format.
- YouTube, LinkedIn and Instagram HLS/DASH stay excluded, so their option sets and ranking
  are unchanged; regression tests must pin this.
- Preview formats are never options. If only preview formats exist, raise a new category
  `preview_only`, with its own presentation text.
- Size: HLS formats carry `filesize_approx` (bitrate × duration), so availability uses the
  approximate-size path already used for estimated sizes. The real cumulative size is enforced
  during download (below).

**Download: a new segmented path in the yt-dlp adapter, through the guarded transport only.**
1. Fetch the media playlist with `fetch_metadata`.
2. Parse it strictly: required `#EXTM3U`; VOD; no key or discontinuity; at most one
   `EXT-X-MAP`; segment count and URL length bounded; https only; relative URIs resolved against
   the playlist URL.
3. Download the init piece and the media pieces in order into one owned file. The output
   limit, workspace limit and deadline apply to the running total. One piece can't exceed what
   remains.
4. On exhaustion, delete the partial file; `ResponseTooLarge` maps to `too_large`.

Further points for this path:
- A 403 or 410 on any piece maps to `EXPIRED_URL`, so the existing refresh path
  (`_same_option`) reruns extraction once, and the download restarts from the beginning.
- Each piece uses the existing retry rules for transient errors.
- Validation: the result must pass the `.m4a` (ftyp) or `.mp3` signature check, and ffprobe
  must show exactly one audio stream of the expected codec family and no video.
- Report `actual_bytes` and the measured duration.
- Proportionality: about 20 sequential requests per track is well within 600 s. The rate
  controller's `media` acquisition happens once per download.

**Delivery, in `delivery.py`:**
- Branch on the source platform or route (`soundcloud` audio) to call `send_audio` with
  caption, filename, title (source title), performer (uploader), duration (measured), and an
  optional `thumbnail`.
- Thumbnail: cover art through `fetch_optional_thumbnail`, which is bounded. It must be a JPEG
  ≤ 200 kB and ≤ 320 px on each side, per the Bot API. Pick the SoundCloud `t300x300` artwork
  variant; skip it on any failure or mismatch, and never re-encode it.
- Other platforms' delivery is unchanged; YouTube Music stays `send_document`.
- The uncertainty and retry semantics of `deliver_media` apply unchanged.

**Card:** the YouTube Music audio-only automatic flow: one option is auto-selected, with the
status `Audio only — downloading…`.

**Tests:**
- Controlled fixtures from a sanitized SoundCloud `info` capture: full, preview-only and
  MP3-only cases.
- A synthetic fMP4 HLS playlist served by the fake transport. Cover ordering, limits, expiry,
  encrypted, live and discontinuity refusals, partial-file cleanup, and that the bytes equal
  the concatenation exactly.
- A delivery test asserting `send_audio` with metadata, and `send_document` still used for
  YouTube Music.
- Live: new `REQUIRED_CASES` `soundcloud-track`, `soundcloud-short-link` and
  `soundcloud-preview` (refused), in the private manifest.
- e2e: a SoundCloud delivery checked as an audio message.

**Release and docs:**
- README supported-sources list.
- A `CLAUDE.md` section for feature 009, like the 005 one.
- No dependency change, so no source-policy change is expected; confirm with the no-cache
  inventory before tagging.
- The SoundCloud segment CDN hosts must pass the existing public-address guard, with no
  allowlist change needed.

### Builder-check resolutions (2026-12-06, my calls unless marked)

A fresh reviewer read this input cold against the code. Resolutions:

1. **Short links.** The operator has no SoundCloud app, so no real share link is available
   (2026-12-06). The plan proceeds on the assumption below and confirms it live before the
   recognizer is written.
   - The assumed rule: anonymous, at most one redirect, destination must recognize as a track.
   - If a live short link needs more than one hop or an interstitial page, the plan records
     that and adapts the resolver within the same safety rules: anonymous, bounded hops,
     SoundCloud-only destinations.
   - A short link that leads to a set gets the collection refusal, not "bad short link". It
     resolved fine; it names more than one track.
   - The 004 resolver is LinkedIn-specific: the `outside_linkedin` outcome, the text at
     `bot.py:143`, and the rebind in `coordinator.py:624-636`. The plan generalizes it with a
     per-platform outcome such as `outside_platform`, and amends the 004 diagnostics contract;
     LinkedIn's user-facing text stays unchanged.
2. **MP3-only tracks exist and stay in scope.** Evidence: the secret-link mix offers only
   `hls_mp3_0_0` and `http_mp3_0_0`. The progressive one has yt-dlp protocol `http` but an
   `https://cf-media.sndcdn.com` URL.
   - Rule: for SoundCloud audio, accept protocol `http` when the URL scheme is https, and prefer
     the progressive MP3 over HLS MP3, since it is one file on the existing path.
   - Add `mp3` to the audio extension set **for SoundCloud only**, and an MP3 signature check
     (`ID3` tag or an MPEG frame sync `0xFFE`).
   - Other platforms' extension and protocol sets are unchanged.
3. **Identity.** A SoundCloud route's `media_id` is the path slug, `artist/track`, plus
   `/s-token` when present. Normalization keeps the route's identity and canonical URL, as
   YouTube Music already does (`sources/ytdlp.py:208`), instead of yt-dlp's numeric `id`.
   - Evidence: `webpage_url` keeps the secret token, but the numeric id never matches the route.
   - The numeric id may be recorded in diagnostics only.
   - The refresh path compares route identity, so it keeps working.
4. **Size estimate margin.** HLS sizes are bitrate × duration estimates. The spike's real file
   was 0.98% larger than the estimate.
   - Selection treats a SoundCloud HLS estimate as 3% larger when checking the cap, so 96 kbps
     is chosen where 160 kbps might overflow.
   - If the download still overflows, the existing `too_large` refusal applies; there is no
     second attempt.
5. **Cover art** is fetched at inspect, where `fetch_optional_thumbnail` already runs
   (`workers.py:557`). It becomes the card photo, as for every other source with a thumbnail.
   - At delivery, the same local file is passed as the audio `thumbnail` only if it is a JPEG
     ≤ 200 kB and ≤ 320 px on each side. Otherwise the audio is sent without a thumbnail;
     nothing is re-encoded.
   - Delivery makes no network fetch.
6. **Collection refusal for SoundCloud** is `unsupported_collection`. `music_collection`'s
   text names YouTube Music (`bot.py:106`).
