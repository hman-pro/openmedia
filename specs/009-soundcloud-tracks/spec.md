# Feature Specification: SoundCloud Tracks

**Feature Branch**: `009-soundcloud-tracks`

**Created**: 2026-12-06

**Status**: Draft

**Input**: User description: "Support public SoundCloud tracks: user puts a link, the bot downloads it, done. One improvement over YouTube Music: send the file as audio that plays inside Telegram, not as an audio document." Agreed design input: [proposal.md](proposal.md).

**Extends**: Feature 001 source support to public single SoundCloud tracks. For these links,
the audio-only automatic flow of feature 005 applies, except that the track is delivered as
playable audio instead of a document. Every other platform, including YouTube Music, keeps its
current behavior. All access, resource, delivery, privacy and failure rules from features
001–008 remain in force.

## Clarifications

### Session 2026-12-06

Answered by the maintainer under the operator's working agreement; none changes the agreed scope.

- Q: How is a preview recognized: by the source's own marking, or by a short duration? → A: By the source's marking only. A genuinely short complete track (for example 25 seconds) is delivered normally.
- Q: What exact refusal text does a preview-only track get? → A: "SoundCloud only offers a preview of this track without logging in." It does not mention a length, since previews are not always 30 seconds.
- Q: When SoundCloud rate-limits or times out, what does the user see? → A: The existing `rate_limited` and `timeout` refusals, unchanged.
- Q: Does the card show the cover art? → A: Yes, as the card picture, the same as every other source with a thumbnail. The same cover is reused for the audio message only if it already meets Telegram's audio-thumbnail limits (JPEG, at most 200 kB and 320 px on each side).
- Q: What if the uploader name or title is missing? → A: The artist is omitted from the audio metadata and the title falls back to the feature 006 rule. Delivery is never blocked by missing metadata.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Get a SoundCloud track as playable audio (Priority: P1)

A user copies a public SoundCloud track link in a browser and sends it to the bot in a private
chat. The bot shows the track card with `Audio only — downloading…`, then sends one audio
message that opens in Telegram's music player. The player shows the track title, the artist
and the length, and plays and seeks. No choice is offered.

**Why this priority**: This is the whole feature: a link in, a playable track out. It is also
the one way SoundCloud improves on YouTube Music, whose tracks arrive as documents.

**Independent Test**: Send a public track link; confirm one audio message arrives with the
right title, artist and length, that it plays and seeks in Telegram, and that its audio equals
SoundCloud's own encoded audio.

**Acceptance Scenarios**:

1. **Given** a public SoundCloud track that fits the delivery limit, **When** the user sends its
   address, **Then** the bot shows `Checking link…`, then the card with
   `Audio only — downloading…`, and then sends exactly one audio message without any tap.
2. **Given** that delivered audio message, **When** the user opens it in Telegram, **Then** it
   plays in the music player and shows the track title, the uploader as artist, and the
   track's length.
3. **Given** a track that offers several native audio qualities, **When** it is delivered,
   **Then** the bot has picked the best quality that fits the delivery limit.
4. **Given** a track offered only as MP3, **When** the user sends its address, **Then** that MP3
   is delivered as playable audio.
5. **Given** the artist's secret link to a track, **When** the user sends it, **Then** the track
   is delivered as for a public address.
6. **Given** SoundCloud provides cover art that already meets Telegram's limits for audio
   thumbnails, **When** the track is delivered, **Then** the audio message shows that cover;
   otherwise the audio is sent without one.

---

### User Story 2 - Send a link shared from the SoundCloud phone app (Priority: P2)

A user taps Share → Copy link in the SoundCloud phone app, which copies a short
`on.soundcloud.com` link, and pastes it to the bot. The bot treats it exactly as the track's
full address.

**Why this priority**: The phone app's share button is how phone users get a link. Without it
the feature does not work for them, which is what happened to LinkedIn before feature 004.

**Independent Test**: Send a short share link of a public track; confirm the result equals
sending the track's full address.

**Acceptance Scenarios**:

1. **Given** a short share link of a public track, **When** the user sends it, **Then** the bot
   continues exactly as for the track's full address, ending with the audio delivered.
2. **Given** a short link that does not exist or does not redirect, **When** the user sends it,
   **Then** the bot explains that the link could not be opened and suggests sending the track's
   full address.
3. **Given** a short link whose destination is not a SoundCloud track (another site or a
   non-track page), **When** the user sends it, **Then** the bot explains that the link does not lead to
   a supported track and offers no choices.
4. **Given** a short link whose destination is a SoundCloud profile, set or playlist, **When** the user
   sends it, **Then** the bot gives the same one-item refusal as for the set's full address.

---

### User Story 3 - Clear refusals for tracks that can't be delivered whole (Priority: P3)

Some SoundCloud links can't produce the whole track. The bot says why in the card and sends no
file, rather than sending something that looks like success but isn't.

**Why this priority**: A wrong file is worse than a clear refusal. A 30-second clip sent as the
track would mislead the user.

**Independent Test**: Send a preview-only track, an over-long track, a set and an unavailable
track; confirm each gets its refusal and no file is sent.

**Acceptance Scenarios**:

1. **Given** a track that SoundCloud offers a logged-out visitor only as a 30-second preview,
   **When** the user sends it, **Then** the card says "SoundCloud only offers a preview of this
   track without logging in." and no file is sent.
2. **Given** a track larger than the delivery limit at every available quality, **When** the
   user sends it, **Then** the bot gives the existing too-large refusal.
3. **Given** a set, album, playlist, profile, likes, reposts or station link, **When** the user
   sends it, **Then** the bot gives the existing one-item refusal.
4. **Given** a deleted, private, region-blocked or login-only track, **When** the user sends it,
   **Then** the bot gives the existing unavailable refusal.

---

### Edge Cases

- A track whose best quality is just over the delivery limit while a lower quality fits: the
  lower quality is delivered. Source size listings for SoundCloud are estimates, so selection
  leaves a margin. A download that still exceeds the limit ends in the too-large refusal, with
  no second attempt.
- SoundCloud's download addresses expire. An expired address during download is refreshed
  once through the existing refresh rule; the download restarts from the beginning.
- A track whose audio arrives in pieces: the pieces are joined in the source's order, exactly
  as received. If the source marks the stream as live, encrypted or discontinuous, the track is
  refused as unavailable in this format; it is never repaired or re-encoded.
- A link carrying tracking parameters, or the mobile or `www` host form, names the same track
  as its plain address.
- A message with two SoundCloud links, or a SoundCloud link plus another supported link, gets
  the existing one-link guidance.
- The same track is sent twice, or the card is tapped after delivery: existing duplicate and
  stale-tap handling applies unchanged.
- Cover art missing, too large, the wrong format or failing to load: the audio is still
  delivered, without a cover.
- A complete track that happens to be very short (under 30 seconds) is delivered normally; only
  the source's preview marking makes a track preview-only.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The bot MUST accept public single-track SoundCloud addresses on `soundcloud.com`,
  `www.soundcloud.com` and `m.soundcloud.com`, including a track's secret link
  (`/<artist>/<track>/s-<token>`). Tracking parameters MUST be dropped, and every accepted form
  of a track MUST name the same track.
- **FR-002**: The bot MUST accept `on.soundcloud.com` short share links. It MUST follow them
  anonymously, keep no cookies, follow a bounded number of redirects, and accept the result only
  if it is a SoundCloud address, all within the existing inspect deadline. The resolved address
  MUST then be handled exactly as if it had been sent directly.
- **FR-003**: For an accepted track, the bot MUST run the automatic audio-only flow: no choices,
  the card status `Audio only — downloading…`, and exactly one delivered file.
- **FR-004**: The delivered file MUST be SoundCloud's own encoded audio, never re-encoded. When
  the source serves the audio in pieces, the delivered file MUST be those pieces joined in the
  source's order, byte for byte, with nothing added, removed or rewritten.
- **FR-005**: The track MUST be delivered as a Telegram audio message that opens in the in-app
  music player. It MUST carry the track title, the uploader as artist, and the track's measured
  length as metadata, with the feature 006 caption and filename. Missing metadata MUST never
  block delivery: a missing artist is omitted, and a missing title follows the feature 006
  fallback.
- **FR-006**: Cover art MUST appear as the card picture like any source thumbnail. Where it
  already meets Telegram's audio-thumbnail limits (JPEG, at most 200 kB and 320 px on each side),
  the audio message MUST carry it as its cover, unchanged. Any failure or mismatch MUST
  only drop the cover, never the delivery.
- **FR-007**: Quality MUST follow the YouTube Music audio preference: eligible AAC in an M4A
  container first, highest quality that fits the delivery limit; then any other native audio,
  including MP3. Because SoundCloud's listed sizes are estimates, selection MUST leave a margin
  so that a lower quality is chosen where the higher one would likely exceed the limit.
- **FR-008**: A track for which only a preview is available to a logged-out visitor MUST be
  refused with "SoundCloud only offers a preview of this track without logging in." A preview
  MUST never be delivered. A preview MUST be recognized by the source's own preview marking,
  never by duration alone.
- **FR-009**: Set, album, playlist, profile, likes, reposts and station links MUST get the
  existing one-item refusal, whether sent directly or reached through a short link.
- **FR-010**: Deleted, private, region-blocked and login-only tracks MUST get the existing
  unavailable refusal. Too-large tracks MUST get the existing too-large refusal. Source rate
  limits and timeouts MUST get the existing rate-limited and timeout refusals.
- **FR-011**: A short link that cannot be resolved, or that leads outside SoundCloud tracks and
  collections, MUST get an explanation equivalent to the LinkedIn short-link refusals of
  feature 004, naming SoundCloud instead of LinkedIn.
- **FR-012**: Every link refused before or during inspection MUST leave a diagnostic-log entry
  with its reason when the diagnostic log is on, and nothing on the console, as feature 004
  requires.
- **FR-013**: The bot MUST never use a SoundCloud login, account cookie, operator-supplied
  credential or the artist's original-file download, which SoundCloud gives only to logged-in
  users.
- **FR-014**: YouTube, YouTube Music, LinkedIn and Instagram behavior MUST stay unchanged: the
  same recognized links, choices, ranking, delivery method and refusals.

### Key Entities

- **SoundCloud track route**: one track, identified by its artist and track path, plus the
  secret token when there is one. Its canonical address keeps the secret token and drops
  tracking parameters.
- **Short share link**: an `on.soundcloud.com` code. It names no track until resolved, and
  resolves to at most one track route.
- **Track audio option**: one native audio version: codec, container, bitrate, an estimated or
  known size, and whether it is complete or a preview.
- **Audio delivery**: the delivered audio message: file, caption, filename, title, artist,
  length, and optional cover.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A public track that fits the delivery limit, sent as a full address or as a short
  share link, produces exactly one playable audio message with the correct title, artist and
  length (within one second), with no tap.
- **SC-002**: The delivered audio is identical to SoundCloud's own audio: for pieced tracks, the
  file equals the source's pieces joined in order; for single-file tracks, the file equals the
  source file.
- **SC-003**: 100% of preview-only tracks tested are refused and none is delivered as if whole.
- **SC-004**: A typical 3–5 minute track is delivered within 30 seconds of the link being sent
  on the deployment network, and well inside the existing download deadline.
- **SC-005**: The existing controlled, live and end-to-end suites for YouTube, YouTube Music,
  LinkedIn and Instagram pass unchanged.
- **SC-006**: On an iPhone Telegram client, a delivered track plays, shows its length, and
  seeks.

## Assumptions

- **Approved by the operator in the 2026-12-06 design conversation:**
  - The native-bytes rule widens to allow one native audio stream delivered as the source's own
    pieces joined in order (FR-004). FFmpeg is not used for SoundCloud.
  - Delivery as playable audio applies to SoundCloud only; YouTube Music keeps documents.
  - Preview-only tracks are refused.
  - Short links are in scope.
- **Short-link redirect shape:** no real app share link was available (the operator does not use
  the SoundCloud app). The design assumes one redirect to the track address, like LinkedIn's
  `lnkd.in`. Planning confirms this live before building; FR-002 allows a bounded number of hops
  so that a small difference does not change scope.
- **Evidence (2026-12-06, maintainer workstation and production network, with the pinned
  extractor and no login):**
  - Full tracks are offered as pieced AAC at 160 and 96 kbps.
  - Some older tracks are offered only as MP3.
  - Major-label tracks are offered only as 30-second previews.
  - Secret links work.
  - The original-file download needs a login.
- **iPhone check (2026-12-06):** both the joined pieces and a rewrapped copy played, showed 3:00
  and seeked on iPhone. Desktop is not a release criterion for this feature.
- **No new dependency or service.** The pinned extractor already supports SoundCloud.
- **Length limits:** about 41 minutes at 160 kbps and about 69 minutes at 96 kbps under the
  50 MB delivery limit. Longer tracks are refused as too large, an accepted limitation.
- **Out of scope:**
  - Go+ and other login-only content;
  - original-file downloads;
  - sets and playlists;
  - other short-link hosts;
  - TikTok;
  - changing YouTube Music delivery.
