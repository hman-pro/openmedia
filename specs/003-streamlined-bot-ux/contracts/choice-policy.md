# Choice Policy Contract

The pure function between source inspection and the Telegram card. It has no I/O, no
Telegram types, and no clock, so it is tested with plain `FormatOption` fixtures.

## Signature

```text
choose(options: Sequence[FormatOption], *, media_kind: MediaKind, max_file_bytes: int) -> ChoiceSet
```

- Input `options` is the full adapter result after `SourceRouter.inspect` size exclusion.
- Output fields are defined in `../data-model.md` (ChoiceSet).

## Guarantees

1. Output options are a subset of input options with only `option_id` changed.
2. At most one option per kind; order `video`, `silent`, `audio`; ids 0..n-1.
3. `video`/`silent` are MP4 with H.264 video (and AAC audio for `video`). Codec families are
   read from `transport_ref["vcodec"|"acodec"]` using the same family mapping as the merge
   step. An `mp4` option with no codec information is a last-resort candidate: used only
   when no known-codec candidate of that kind exists, and verified by the worker after
   download (research R1).
4. Selection order follows research R2 (size filter, shorter-side tier, tie-breaks) and R3.
5. `media_kind=image` returns the single image option with `automatic=true`, or an empty set.
6. Deterministic: the same input gives the same output.
7. Never raises for an empty or all-excluded input; it returns an empty set with `missing`
   filled.
8. `automatic` is true exactly when one option is kept, except a lone `silent` option while
   `missing` names `video` or `audio` as `too_large`: the person then taps for it
   (see `docs/superpowers/specs/2026-12-08-no-automatic-silent-video-design.md`).

## Required test cases (unit, `tests/unit/test_choices.py`)

| Case | Expect |
|---|---|
| YouTube-like: avc1 144–1080p video-only, 18 muxed, m4a 140, opus 251, merges | `video` = 720p merge; `silent` = 720p avc1; `audio` = 140 (AAC M4A preferred, amended 2026-12-10) |
| Vertical 720×1280 avc1 | Tier 1 (shorter side 720) |
| Only `height` known (width absent), heights 360 and 1080 | Height used as shorter side: `video` = 360 |
| LinkedIn-like: two MP4s with no codecs, dimensions, or size | `video` = lower `option_id`, `automatic=true` |
| Unknown-codec MP4 beside a known H.264 MP4 | known H.264 wins even at lower resolution |
| Only 1080p avc1 and 1440p avc1 | `video` = 1080p (smallest in tier 2) |
| 720p merge estimated 60 MB, 480p fits | `video` = 480p |
| Only VP9/AV1 video | no `video`/`silent`; `missing` = `not_offered` |
| All video candidates over the limit | `missing` = `too_large` |
| LinkedIn-like: one muxed H.264/AAC MP4 | only `video`, `automatic=true` |
| Silent source (video-only avc1, no audio) | only `silent`, `automatic=true` |
| Only `silent` fits; video with sound or audio is `too_large` | only `silent`, `automatic=false` |
| Image | one image option, `automatic=true` |
| Unknown sizes only | unknown-size candidates used; known-size candidates preferred when present |

## Audio only prefers AAC M4A (amended 2026-12-10, [design](../../../docs/superpowers/specs/2026-12-10-audio-only-music-player-design.md))

Every `Audio only` choice, not only music, prefers eligible native AAC in M4A/MP4 (Telegram's
music player plays it) and falls back to all native audio when none fits the cap. The existing
size/bitrate/tie policy applies within each group, and the `audio` missing reason is unchanged.
So a long video in hosted mode whose AAC exceeds the cap still keeps a fitting Opus choice.

## YouTube Music extension (amended by 005)

For `media_kind=audio`, prefer eligible native AAC in M4A/MP4, falling back to all native
audio if no preferred option is eligible. Apply the existing audio size/bitrate/tie policy
within each group. Return automatic option ID 0 and no missing entries, or no options with only
`audio: not_offered/too_large`; ignored video never determines the audio failure. Ordinary
video/image policy remains unchanged. See [005 data model](../../005-youtube-music-download/data-model.md).
