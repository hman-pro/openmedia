# Implementation Plan: SoundCloud Tracks

**Branch**: `009-soundcloud-tracks` | **Date**: 2026-12-06 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/009-soundcloud-tracks/spec.md`. Design input and
step-0 evidence: [proposal.md](proposal.md).

## Summary

Public SoundCloud tracks become a fifth source. Sending a track link works like a YouTube Music
link: the automatic audio-only flow runs and one file is delivered. The difference is delivery:
the file goes out through Telegram's `sendAudio`, so it plays in the in-app music player.

Most tracks are served only as HLS. The yt-dlp adapter gains a segmented download that stays
inside the guarded transport. It fetches the media playlist and validates it strictly, then
writes the init piece and media pieces in order into one owned file under the existing output,
workspace and deadline limits. No FFmpeg step is involved.

The existing pieces are extended rather than duplicated:
- LinkedIn's short-link resolver is generalized for `on.soundcloud.com`.
- Recognition, identity binding and refusal text gain a `soundcloud` platform.
- Every other platform's behaviour is pinned by regression tests.

## Technical Context

**Language/Version**: Python 3.13 (unchanged)

**Primary Dependencies**: no change. `python-telegram-bot` (already provides `send_audio`),
`yt-dlp==2026.8.19` (SoundCloud extractor `Soundcloud`), the FFmpeg/ffprobe already in the
image (ffprobe only, local files).

**Storage**: per-request work directory, the existing bounded tmpfs workspace. One additional
file at most: the downloaded track. The cover reuses the inspect thumbnail file.

**Testing**: pytest controlled suites with fake transports, `tests/live` opt-in cases, and
`tests/e2e` against the dev bot.

**Target Platform**: the existing single Linux container on amd64 and arm64.

**Project Type**: single project, the existing bot.

**Performance Goals**:
- SC-004: a 3–5 minute track is delivered within 30 s.
- About 20 sequential piece requests per track; the 600 s download deadline is unchanged.

**Constraints**:
- 50,000,000-byte delivery cap. Fixed deadlines: inspect 60 s, download-and-send 600 s.
- Anonymous only; in-memory state.
- Links and Telegram IDs appear only in `openmedia.diagnostic`.

**Scale/Scope**: one platform, one route kind (single track), and one short-link host.

## Constitution Check

*GATE: Evaluated before research and re-evaluated after design.*

| Gate | Before research | After design | Evidence |
| --- | --- | --- | --- |
| I: downloading purpose and explicit scope | Pass | Pass | Spec names the platform (SoundCloud), the media type (single native audio track) and the access mode (anonymous, including secret links) |
| II: Telegram workflow and failures | Pass | Pass | Card, automatic delivery and distinct refusals: preview-only, collection, unavailable, too large, short link |
| III: Python and simplest architecture | Pass | Pass | Existing adapter, worker and transport; no service, no queue |
| IV: reuse and dependency review | Pass | Pass | The pinned yt-dlp extractor is reused for metadata. yt-dlp's own HLS downloader is not used because it bypasses the guarded transport (address pinning, byte limits, deadline); a small segment joiner is justified in research R3. No dependency change |
| V: container deployment | Pass | Pass | Same image; host acceptance through the existing release gates |
| Access, limits, storage, security | Pass | Pass | No credentials or cookies; cumulative byte limit across pieces; partial files removed; no new on-disk data |
| Specification and validation gates | Pass | Pass | Spec confirmed by the operator 2026-12-06; controlled, live and e2e matrix in quickstart |

**Rule amendment, recorded and operator-approved 2026-12-06.** In `CLAUDE.md` "Deliver
source-encoded streams" and the 001 source-adapter contract: one native audio stream may be
delivered as the source's own HLS pieces joined in playlist order, byte for byte. This applies
only to unencrypted VOD media playlists of fragmented MP4 or MP3 pieces (research R3). Video
sources are unaffected.

## Project Structure

### Documentation (this feature)

```text
specs/009-soundcloud-tracks/
├── proposal.md          # design input and step-0 evidence
├── spec.md
├── plan.md              # this file
├── research.md          # R1–R9 decisions
├── data-model.md
├── quickstart.md        # validation guide
├── contracts/
│   ├── soundcloud-source.md   # recognition, short links, normalization, segmented download
│   └── audio-delivery.md      # sendAudio surface, cover, refusal text
└── tasks.md             # produced by $speckit-tasks
```

### Source Code (repository root)

```text
src/openmedia/
├── sources/
│   ├── __init__.py      # hosts, SoundCloud recognition, ErrorCategory.PREVIEW_ONLY,
│   │                    # RESOLUTION_FAILURES additions, generic short-link resolver,
│   │                    # router dispatch, GuardedTransport.download_pieces protocol
│   ├── linkedin.py      # resolve_short_link becomes a thin LinkedIn wrapper
│   └── ytdlp.py         # allowed extractor, platform map, SoundCloud normalization,
│                        # HLS playlist parser, segmented download, MP3 signature
├── network.py           # GuardedHTTPTransport.download_pieces
├── coordinator.py       # _bind_identity for SoundCloud short links; platform to refusal text
├── bot.py               # preview-only and SoundCloud short-link texts
└── delivery.py          # send_audio branch with metadata and optional cover

tests/
├── unit/                # recognition, playlist parser, choices, refusal text, JPEG cover check
├── contract/            # normalization fixtures, segmented download, resolver, delivery
├── integration/         # end-to-end flow with fakes: automatic audio delivery
├── live/                # soundcloud-track, soundcloud-short-link, soundcloud-preview
└── e2e/                 # SoundCloud audio message against the dev bot
```

**Structure Decision**: extend the existing single project. SoundCloud runs through the
existing `yt_dlp` adapter; no new adapter class or module is needed beyond the generic
resolver and playlist helpers.

## Complexity Tracking

No constitutional violations. One deliberate custom component, the HLS segment joiner, is
justified in research R3: reusing yt-dlp's downloader would break the guarded-transport
invariants that every other download keeps.
