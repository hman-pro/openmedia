# Tasks: SoundCloud Tracks

**Input**: design documents in `specs/009-soundcloud-tracks/`: spec, plan, research,
data-model, contracts and quickstart.

**Tests**: required. Write each story's controlled tests first and see them fail, then
implement. Network stays disabled in controlled tests.

**Organization**: by user story. One commit per phase:
`feat(009): phase N <name>`.

## Phase 1: Setup

- [X] T001 Record the native-bytes amendment and a feature 009 section:
  - In `CLAUDE.md`, under "Deliver source-encoded streams", record that one native audio
    stream may be delivered as the source's own HLS pieces joined in order, for unencrypted
    VOD fMP4 or MP3 playlists, with no FFmpeg; and add a short "SoundCloud (009)" section
    like the 005 one.
  - In `specs/001-media-download/contracts/source-adapters.md`, amend "Source routing" to
    point at `specs/009-soundcloud-tracks/contracts/soundcloud-source.md`.
- [X] T002 [P] Build sanitized controlled fixtures from the 2026-12-06 probe shapes in
  `tests/fixtures/ytdlp/soundcloud_*.json`, with a `PROVENANCE.md` note. The fixtures:
  - an HLS AAC track (two formats plus the thumbnails list);
  - an MP3-only track (progressive plus HLS);
  - a preview-only track.

  Use no real signed URLs and no client ID.

## Phase 2: Foundational (blocks all stories)

- [X] T003 Add `ErrorCategory.PREVIEW_ONLY`; add `outside_soundcloud` and `not_a_track` to
  `RESOLUTION_FAILURES`; add the four SoundCloud hosts to `SUPPORTED_HOSTS` and
  `_BARE_SUPPORTED_HOST`. All in `src/openmedia/sources/__init__.py`.
- [X] T004 Add SoundCloud recognition to `recognize_source_url`, per data-model "SourceRoute",
  in `src/openmedia/sources/__init__.py`: track, secret track, short link, collections and
  reserved paths. Tests go in `tests/unit/test_links.py`:
  - each route form and case-folding;
  - the token's case kept;
  - the query dropped, including `?in=`;
  - profile, sets, albums, likes, reposts and stations refused as `unsupported_collection`;
  - reserved paths refused as `unsupported_url`;
  - one SoundCloud plus one YouTube link get the existing one-link guidance;
  - every existing route unchanged.
- [X] T005 Add `download_pieces(urls, destination, *, output_limit, workspace_limit, headers,
  deadline) -> int` to the `GuardedTransport` protocol in `src/openmedia/sources/__init__.py`
  and to `GuardedHTTPTransport` in `src/openmedia/network.py`. It must:
  - write pieces in order into one `O_EXCL` file;
  - apply one cumulative limit;
  - map piece statuses exactly as `_download_piece` does;
  - delete the partial file on any failure;
  - fsync, then run `validate_owned_file`.

  Tests in `tests/contract/test_network.py`: exact concatenation, cumulative overflow, a
  `403` on piece 3 giving `expired_url` with the file removed, an existing destination
  refused, and the workspace limit.

**Checkpoint**: recognition and transport ready; no user-visible change yet.

## Phase 3: User Story 1 - Get a SoundCloud track as playable audio (P1) 🎯 MVP

**Independent test**: a full track link gives exactly one `send_audio` call carrying the
joined native bytes and metadata.

- [X] T006 [P] [US1] Write a playlist parser `parse_hls_media_playlist(text, base_url)` in
  `src/openmedia/sources/ytdlp.py`, following the data-model "HlsMediaPlaylist" rules. Tests
  in `tests/unit/test_hls_playlist.py`:
  - a valid fMP4 playlist and an MP3 playlist with no map;
  - relative URIs resolved;
  - refusals: missing `#EXTM3U` or `#EXT-X-ENDLIST`, a master playlist, `EXT-X-KEY`
    (`METHOD=NONE` is allowed), a discontinuity, a byte range, two maps, a map after the
    first segment, an http URI, an over-long URI, zero segments, more than 2,000 segments.
- [X] T007 [US1] Add SoundCloud normalization in `src/openmedia/sources/ytdlp.py`, per
  contracts/soundcloud-source "Normalization":
  - `allowed_extractors` gains `Soundcloud`, and the platform map gains it;
  - the route identity and canonical URL are kept;
  - the per-platform protocol and extension sets are applied;
  - previews are removed and `preview_only` raised;
  - the original-file `download` format is always dropped (FR-013);
  - an HLS format is dropped when a progressive one has the same codec and bitrate;
  - the 1.03 estimate margin;
  - `transport_ref["protocol"]="hls"`;
  - the `t300x300` thumbnail selected;
  - `media_kind=AUDIO`.

  The adapter's platform guard accepts `soundcloud`. Tests in `tests/contract/test_ytdlp.py`
  use the T002 fixtures, plus regressions that YouTube, LinkedIn and Instagram option sets are
  identical to before (their HLS formats stay excluded, and `mp3` is not accepted for them).
- [X] T008 [US1] Add the segmented download path in `YtDlpAdapter.download`
  (`src/openmedia/sources/ytdlp.py`):
  - fetch the playlist, mapping `403`/`410` to `expired_url`, `429` to `rate_limited` and
    anything else to `unavailable`;
  - parse it and call `download_pieces`;
  - the MP3 signature check;
  - ffprobe validation ignoring attached-picture streams.

  Tests in `tests/contract/test_adapter_transports.py`:
  - bytes equal the concatenation;
  - the size limit;
  - a playlist `403` triggers refresh through `SourceRouter.download`, and a refreshed
    download restarts from piece one;
  - an encrypted playlist is refused;
  - a progressive MP3 uses the single-file path.
- [X] T009 [US1] Add the `send_audio` branch in `src/openmedia/delivery.py`, per
  contracts/audio-delivery: title, performer, duration, and an optional thumbnail through a
  pure-Python JPEG cover check `cover_thumbnail(path, owned_directory)`. Tests in
  `tests/contract/test_delivery_errors.py` and `tests/unit/test_cover_thumbnail.py`:
  - SoundCloud uses `send_audio` with metadata;
  - YouTube Music still uses `send_document`;
  - missing title or uploader is omitted;
  - an oversized, PNG, 500 px or truncated cover gives no thumbnail;
  - a timeout still gives `unknown`.
- [X] T010 [US1] Add an integration test in `tests/integration/test_soundcloud_flow.py`: a
  SoundCloud link through the workflow with fakes gives `Checking link…`, the card with
  `Audio only — downloading…`, no buttons, and one audio delivery. A preview-only fixture gives
  the `preview_only` card text and no delivery.
- [X] T011 [US1] Add the `preview_only` refusal text to `_guidance` in `src/openmedia/bot.py`,
  with its stage outcome. Tests in `tests/contract/test_bot_errors.py`.

**Checkpoint**: full SoundCloud links deliver playable audio; preview-only tracks are refused.

## Phase 4: User Story 2 - Phone app short links (P2)

**Independent test**: an `on.soundcloud.com` link behaves exactly like the track's full
address.

- [X] T012 [US2] Generalize the short-link resolver into `resolve_short_link(url, *, platform,
  …)` in `src/openmedia/sources/__init__.py`, with per-platform rules for LinkedIn and
  SoundCloud. `linkedin.resolve_short_link` becomes a wrapper with identical behaviour. A
  SoundCloud destination that is a collection raises `unsupported_collection`. `SourceRouter`
  dispatches on the short link's platform. Tests in
  `tests/contract/test_adapter_transports.py` (`ShortLinkTransport`):
  - a `302` to a track resolves with the query dropped;
  - `404` gives `not_found`;
  - a `200` gives `no_redirect`;
  - an `on.soundcloud.com` destination gives `too_many_redirects`;
  - another host gives `outside_soundcloud`;
  - a SoundCloud non-track gives `not_a_track`;
  - a set gives `unsupported_collection`;
  - all existing LinkedIn resolver tests pass unchanged.
- [X] T013 [US2] Generalize `_bind_identity` in `src/openmedia/coordinator.py` for SoundCloud
  short links (a resolved `soundcloud` route of kind `audio`), and pass the request's platform
  to `failure_next_step`. Tests in `tests/unit/test_coordinator.py`.
- [X] T014 [US2] Add SoundCloud short-link texts to `src/openmedia/bot.py` (`failure_next_step`
  and `_guidance` gain an optional `platform`). LinkedIn's texts stay byte-identical. Tests in
  `tests/contract/test_bot_errors.py`.

**Checkpoint**: short links deliver like full addresses, and bad short links get
SoundCloud-specific guidance.

## Phase 5: User Story 3 - Clear refusals (P3)

**Independent test**: preview-only, too-large, collection and unavailable cases each give
their refusal and no file.

- [X] T015 [US3] Add refusal coverage in `tests/integration/test_soundcloud_flow.py`:
  - a too-large track (both formats over the cap after the margin) gives `too_large` at
    checking;
  - a 160k format over the cap after the margin while 96k fits delivers 96k;
  - an extractor failure gives `unavailable`;
  - a `429` gives `rate_limited`;
  - a collection link gives `unsupported_collection`, both directly and through a short link;
  - each refused link leaves a diagnostic event with its reason and nothing on the console
    (FR-012).

**Checkpoint**: every spec refusal is covered.

## Phase 6: Polish and cross-cutting

- [X] T016 [P] Add the live cases `soundcloud-track`, `soundcloud-short-link` and
  `soundcloud-preview` to `REQUIRED_CASES`, with an expected-refusal handling for the
  preview, in `tests/live/test_sources.py`. Update the `tests/unit/test_harness.py` count.
  Add the cases to the private manifest outside Git.
- [X] T017 [P] Add a SoundCloud audio case to `tests/e2e/`: it asserts the reply is an audio
  message with title, performer and duration. The link comes from the private manifest's
  `e2e_cases`.
- [X] T018 [P] Update the docs:
  - `README.md` supported sources and behaviour;
  - `deploy/README.md` if it lists sources;
  - the bot `/help` text if it names platforms (`src/openmedia/bot.py`, with its tests).
- [X] T019 Run the full controlled suite, `uv build`, the live matrix and the e2e suite
  against the dev bot. Record the results in `specs/009-soundcloud-tracks/validation.md`,
  including the received audio type, bytes compared with the native joined pieces, and the
  iPhone check.
- [ ] T020 Code review: a fresh reviewer reads the diff. Fix the findings, re-run the suites,
  push, open the PR and watch CI.

## Dependencies

- Setup (T001–T002) comes first, then Foundational (T003–T005).
- US1 (T006–T011) depends on Foundational. T006 runs in parallel with T007; T008 needs T005,
  T006 and T007; T009 is independent of T006–T008; T010 needs T007–T009 and T011.
- US2 (T012–T014) depends on T003–T004 and on US1 for the end-to-end path.
- US3 (T015) depends on US1 and US2.
- Polish (T016–T020) comes after the stories.

## Analysis (2026-12-06)

Coverage of requirements by tasks:

| Requirement | Tasks |
|---|---|
| FR-001 | T004 |
| FR-002 | T012, T013 |
| FR-003 | T007, T010 |
| FR-004 | T005, T008 |
| FR-005 | T009 |
| FR-006 | T007, T009 |
| FR-007 | T007, T015 |
| FR-008 | T007, T011 |
| FR-009 | T004, T012, T015 |
| FR-010 | T015 |
| FR-011 | T014 |
| FR-012 | T015 |
| FR-013 | T007 (original format always dropped) |
| FR-014 | regressions in T004, T007, T009, T012, T014 |
| SC-004, SC-006 | T019 |

Findings:
- Fixed: FR-013 had no task and the contract lacked the `download`-format rule; both were
  added.
- Constitution: no conflicts.
- No unmapped tasks, no terminology drift. The spec's "pieces" corresponds to HLS segments in
  the plan.
