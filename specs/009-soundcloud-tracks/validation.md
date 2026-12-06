# Validation: SoundCloud Tracks

Date: 2026-12-06. Branch `009-soundcloud-tracks`. Python 3.13.18, yt-dlp 2026.08.19.
`pyproject.toml` and `uv.lock` are unchanged: no new dependency.

## Controlled suite

- `uv run --locked pytest`: 1375 passed, 38 deselected (live and e2e). Before the review
  fixes it was 1363; the 12 new tests lock down the review findings below.
- `uv build`: the sdist and the wheel build.

## Live source matrix

`uv run --locked pytest -m live tests/live` against the private manifest: 12 passed,
2 skipped. The skips are the inline-video gate, which needs `OPENMEDIA_LIVE_CHAT_ID` and is
not part of this feature.

| Case | Outcome |
|---|---|
| `soundcloud-track` | `hls_aac_160k`, 3,638,122 bytes joined through the product transport |
| `soundcloud-short-link` | one `HEAD`, one `302` to the track; `hls_aac_160k`, 5,057,017 bytes |
| `soundcloud-preview` | refused as `preview_only` |

The SoundCloud cases were run again after the review fixes, with the same outcomes.

## Dev bot (e2e)

`uv run --group e2e pytest -m e2e` against the dev bot started by `scripts/dev.sh`:
23 passed, 1 skipped. The skip is the 15-minute expiry case, which runs only with
`OPENMEDIA_E2E_SLOW=1`. After the review fixes, the SoundCloud and YouTube Music modules
were run again on a restarted bot: 6 passed.

The `soundcloud-track` message received by the test account:
- type: an **audio** message (not a document), `audio/mp4`, `.m4a` file name;
- title and performer set; duration 180 s;
- 3,638,122 bytes, one AAC stream, no video stream (ffprobe);
- SHA-256 `119096f6…f57e027a`, identical to the joined pieces from the step 0 spike
  (`A-joined.m4a`), so Telegram delivered the native joined bytes unchanged.

The bot logs for both runs have no traceback and no token-shaped string.

## iPhone check (SC-006)

The spike's joined file played in the iPhone Telegram music player, showed its length and
seeked (2026-12-06, user check; desktop deliberately ignored). The bot now delivers a
byte-identical file, by SHA-256 above, through the same `sendAudio` method, so the check
carries over. A fresh manual check after deployment is still worthwhile because the bot also
attaches a cover thumbnail.

## Code review (T020)

A fresh reviewer read `git diff main` against the contracts and found no blocking defect.
Fixed:
1. Only fMP4 and MP3 playlists may be joined; an HLS Opus or WebM format is no longer an
   option (it could have been the fallback for a track over about 69 minutes).
2. Encrypted `hls-aes_*` formats are dropped, so a tie can never pick a stream the
   download would refuse.
3. `/<artist>/comments`, `/followers` and `/following` are refused at input instead of
   contacting SoundCloud.
4. The playlist parser refuses a repeated attribute (for example two `METHOD`s), a URI
   fragment and a port other than 443.
5. The short-link route kinds in the coordinator are derived from `shortlinks.RULES`.
6. Tests were added for a deadline passing between pieces, relative pieces after a playlist
   redirect, and the yt-dlp allowance loading only the `soundcloud` track extractor.

Docs corrected: the contract's HLS extensions, encrypted formats and per-request rate
hook; the data model's fragment wording; spec US2 scenario 3 (a profile short link gets the
collection refusal, as FR-009 says).

Ruled, not changed:
- A fragment such as `#t=0:42` stays refused, as on every other platform. The iPhone app
  shares `on.soundcloud.com` links, which carry no fragment.
- The audio title comes from `title_or_caption`, which falls back to the description. Every
  SoundCloud track has a title, so this is a follow-up only.

## Release gates still open

Branch CI on both architectures, then the release and host acceptance of feature 008.
