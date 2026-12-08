# yt-dlp fixture provenance

These are sanitized structural subsets derived from the credential-free T059 inspections
recorded in `specs/001-media-download/validation.md` on 2026-09-16 with yt-dlp 2026.8.19.
Titles and creators are invented, and signed CDN URLs were replaced by `.invalid` URLs.
They preserve extractor keys, native format fields, codec relationships, and size certainty.


`linkedin-video-progressive.json` is the format shape the pinned yt-dlp 2026.8.19 `LinkedIn`
extractor returned for a credential-free public `ugcPost` video during the 2026-09-21 T074
probe: two progressive MP4 renditions whose `vcodec`, `acodec`, dimensions, and sizes are all
null (unknown, not absent), distinguished only by `tbr`. The slug, title, and URLs are
invented; the null fields and bitrates are as observed.

## youtube-music.json

Synthetic mixed audio/video inspection sample derived from youtube-video.json,
with invented artwork and a second native audio format for ranking. All hosts and
metadata are sanitized placeholders. This is controlled test data, not a live capture
or evidence of anonymous YouTube Music availability.

## soundcloud-*.json (feature 009)

Structural subsets of the credential-free SoundCloud inspections from 2026-12-06 with yt-dlp
2026.8.19, recorded in `specs/009-soundcloud-tracks/research.md` (R1).
- `soundcloud-hls-aac.json`: a current upload offering only HLS AAC at 96 and 160 kbps. The
  size estimates are as observed for a 180 s track.
- `soundcloud-mp3-only.json`: an older upload offering a progressive MP3 (protocol `http` with
  an https URL) and an HLS MP3 of the same bitrate, reached through a secret link.
- `soundcloud-preview-only.json`: a preview-restricted track whose only formats are
  `*_preview` at preference −10.

IDs, slugs, titles, uploaders and every URL are invented. No signed URL or client ID is
included.

2026-12-08: `youtube-music.json` gained `artist`, `artists` and a `thumbnails` list whose
sizes, extensions and `.jpg`/`.webp` mix mirror a live YouTube Music inspection made that
day with the pinned yt-dlp. Names and hosts are invented.
