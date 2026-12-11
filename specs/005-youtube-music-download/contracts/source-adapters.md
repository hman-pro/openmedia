# Source Adapter and Choice Contract

Extends [001 source adapters](../../001-media-download/contracts/source-adapters.md) and
[003 choice policy](../../003-streamlined-bot-ux/contracts/choice-policy.md).

## Inspection

Keep SourceRouter's YouTube → yt_dlp dispatch. YtDlpAdapter recognizes the trusted input
route, extracts the canonical single-item music URL with the current YTDLP_OPTIONS, and
checks platform and media identity. Feed optional trusted source-route context into
`normalize_info`; callers without it retain existing behavior.

Reject collections, entries, live/upcoming/post-live, malformed extraction output, and wrong
identity before applying AUDIO metadata. For music, override only metadata.canonical_url
and media_kind from the recognized route; source title, duration, and artwork keep existing
normalization. Ignore source title/category as an intent signal.

Emit only native audio candidates using current safe protocol, URL, extension, codec and
size rules. Do not construct merge pairs for music. No formats or video-only output becomes
`no_native_audio`; preserve source unavailability and invalid-response categories. Audio
candidates excluded by output size remain available for policy diagnosis.

## Selection

`choose(options, *, media_kind, max_file_bytes)` keeps its signature and accepts AUDIO.
Prefer native AAC in M4A/MP4 when that group has an eligible option; otherwise fall back
to all native audio formats. Use existing size/bitrate/tie ranking within each group.
Return one automatic ID-0 choice or the audio-only missing
map described in data-model.md. Missing video choices must never appear on a music card.
Map empty audio `too_large` to TOO_LARGE, and audio `not_offered` to NO_NATIVE_AUDIO.
Other media kinds and their failure classification remain unchanged.

## Download, refresh, and delivery

Reuse native YtDlpAdapter.download, guarded resource reads, signature/stream verification,
size enforcement, and existing owned scratch directories. Audio-only download never calls
FFmpeg merge or a metadata-writing postprocessor. Source access remains anonymous.

An expired signed URL may use the existing single metadata refresh only for the established
refreshable category. Re-inspect the retained music canonical URL. The refreshed item must
match identity and exact selected native format by current `_same_option` rules; do not
silently upgrade, downgrade, or choose video. Existing deadlines include refresh work.

Test the worker metadata/error envelope round trip for AUDIO and new errors. Audio files
keep their original native extensions and bytes. (Amended 2026-12-08, [design](../../../docs/superpowers/specs/2026-12-08-youtube-music-player-design.md):
M4A/MP3 (and, since 2026-12-11, AAC MP4) music audio is sent with `send_audio`, other music audio with `send_document`.
On the YouTube music route, normalization also sets `MediaMetadata.cover_url` to the largest
listed `.jpg` thumbnail whose sides are both 1..320 px, and `creator` prefers yt-dlp's
`artists`, then `artist`, then the uploader chain. Since 2026-12-10 every YouTube page, music
route or not, sets the same `cover_url`, so ordinary `Audio only` also gets a player cover.) No new host
allowlist exemption, cookie jar, upload service, or worker protocol version is needed.

## Required controlled evidence

Music/plain and music/context normalization; ordinary YouTube regression; source returning
www.youtube.com webpage URL without losing intent; mixed video/audio input; no audio;
all audio oversized; unknown sizes; deterministic ties; malformed/collection/live results;
wrong identity; expired URL refresh retaining music canonical URL and selected audio;
native byte equality; worker serialization; no conversion or merge invocation.
