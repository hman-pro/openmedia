# YouTube Music in Telegram's music player — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Send YouTube Music M4A/MP3 tracks with `send_audio` (title, performer, duration, small JPEG cover) instead of `send_document`.

**Architecture:** yt-dlp normalization gains a `cover_url` (largest ≤ 320 px JPEG thumbnail) and an artist-first `creator` on the music route. The worker fetches the cover beside the card thumbnail as `cover.jpg`. Delivery picks `send_audio` for every music-route audio file in M4A/MP3, reading `cover.jpg` before `thumbnail.jpg`.

**Tech Stack:** Python 3.13, python-telegram-bot, yt-dlp, pytest (`uv run pytest`).

**Spec:** `docs/superpowers/specs/2026-12-08-youtube-music-player-design.md`

## Global Constraints

- Audio bytes are uploaded unchanged; the cover is never re-encoded, resized or cropped.
- The cover limits are the existing ones: JPEG, ≤ 200,000 bytes, both SOF sides 1..320 (`delivery.cover_thumbnail`).
- Every fetch goes through the guarded transport with `request.thumbnail_limit` and `request.deadline`.
- A missing or invalid cover never fails inspection or delivery.
- Player formats: exactly `{"m4a", "mp3"}`; any other music-route audio stays `send_document`.
- Controlled tests only; network stays disabled. Live checks go through `tests/e2e`/`tests/live`.
- Commit messages: one line, no body, no trailer.

## Review Focus

1. WebM/Opus fallback on YouTube Music → must still arrive as a document (Task 3 test `test_music_webm_fallback_stays_a_document`).
2. Cover fetch returns WebP, HTML, or 404 → no `cover.jpg`, inspection succeeds (Task 2 test `test_cover_rejects_non_jpeg_and_errors`).
3. `cover.jpg` present but oversized and a valid `thumbnail.jpg` also present (SoundCloud-like) → falls back to `thumbnail.jpg` (Task 3 test `test_cover_check_falls_back_to_thumbnail`).
4. yt-dlp `thumbnails` entries missing width/height, or `.webp` at 320×180 → skipped, never chosen (Task 1 test `test_youtube_music_cover_url_choice`).
5. `artists` empty list or non-string items → falls back to `artist`, then uploader (Task 1 test `test_music_creator_prefers_artists`).

---

### Task 1: Metadata — `cover_url` and artist-first creator

**Files:**
- Modify: `src/openmedia/models.py:80-108` (`MediaMetadata`)
- Modify: `src/openmedia/sources/ytdlp.py:225-282` (cover choice, creator)
- Modify: `tests/fixtures/ytdlp/youtube-music.json`, `tests/fixtures/ytdlp/PROVENANCE.md`
- Test: `tests/unit/test_models.py`, `tests/contract/test_ytdlp.py`

**Interfaces:**
- Produces: `MediaMetadata.cover_url: str | None = None`, added as the **last** field (positional construction exists in tests), validated with `_source_url(self.cover_url, "cover_url")` like `thumbnail_url`.
- Produces: `_small_jpeg_cover(info: Mapping[str, Any]) -> str | None` and `_music_artist(info: Mapping[str, Any]) -> str | None` in `ytdlp.py`.

- [ ] **Step 1: Update the fixture.** Add to `youtube-music.json`: `"artists": ["Example Artist"]`, `"artist": "Example Artist"`, and a `thumbnails` list mirroring the live shape: `default.webp` 120×90, `mqdefault.jpg` 320×180, `mqdefault.webp` 320×180, `hqdefault.jpg` 246×138, `hqdefault.jpg` 336×188, `sddefault.webp` 640×480, all under `https://i.ytimg.example.invalid/vi/...`. Keep `uploader` as is. Add one PROVENANCE line: thumbnail shape and artist fields mirror a 2026-12-08 live inspection; values invented.

- [ ] **Step 2: Write failing tests** in `tests/contract/test_ytdlp.py`:

```python
def test_youtube_music_cover_url_choice():
    metadata = normalize_info(load("youtube-music.json"), max_file_bytes=50_000_000, source_route=music_route()).metadata
    assert metadata.cover_url.endswith("/mqdefault.jpg")          # largest .jpg with both sides <= 320
    assert metadata.thumbnail_url == load("youtube-music.json")["thumbnail"]  # card unchanged

@pytest.mark.parametrize("thumbnails", [[], [{"url": "https://i.ytimg.example.invalid/a.jpg"}],
    [{"url": "https://i.ytimg.example.invalid/a.webp", "width": 320, "height": 180}],
    [{"url": "https://i.ytimg.example.invalid/a.jpg", "width": 336, "height": 188}]])
def test_youtube_music_without_small_jpeg_has_no_cover(thumbnails):
    info = load("youtube-music.json"); info["thumbnails"] = thumbnails
    assert normalize_info(info, max_file_bytes=50_000_000, source_route=music_route()).metadata.cover_url is None

def test_ordinary_youtube_and_soundcloud_have_no_cover_url():
    assert normalize_info(load("youtube-music.json"), max_file_bytes=50_000_000).metadata.cover_url is None
    # SoundCloud: reuse the existing SoundCloud fixture/route helper used near line 450 → cover_url is None

@pytest.mark.parametrize("change, expected", [
    ({}, "Example Artist"),
    ({"artists": ["A", "B"]}, "A, B"),
    ({"artists": [], "artist": "Solo"}, "Solo"),
    ({"artists": [None, 3], "artist": None}, "<uploader from fixture>"),
])
def test_music_creator_prefers_artists(change, expected): ...
```

Plus in `tests/unit/test_models.py`: `cover_url="not a url"` raises `ValueError`; omitted defaults to `None`.

- [ ] **Step 3: Run:** `uv run pytest tests/contract/test_ytdlp.py tests/unit/test_models.py -q` → the new tests FAIL.

- [ ] **Step 4: Implement.** `cover_url` is set only when `music and platform == "youtube"`. `_small_jpeg_cover`: among `thumbnails` items that are mappings with an `https` URL whose `urlsplit(url).path` ends `.jpg`, and integer `width`/`height` both in 1..320, return the URL with the largest `width * height` (first wins ties). `creator` on the music route = `_music_artist(info)` or today's chain. `_music_artist`: string items of `artists` (stripped, non-empty) joined `", "`, else `_text(info.get("artist"))`, else `None`.

- [ ] **Step 5: Run:** `uv run pytest tests/contract/test_ytdlp.py tests/unit/test_models.py -q` → PASS.

- [ ] **Step 6: Commit:** `git commit -am "feat(music): cover_url and artist-first creator for YouTube Music"` (add the fixture explicitly if untracked).

### Task 2: Worker fetches the cover as `cover.jpg`

**Files:**
- Modify: `src/openmedia/sources/__init__.py:694-720` (`fetch_optional_thumbnail`)
- Test: `tests/contract/test_adapter_transports.py` (beside `test_ytdlp_exact_download_and_thumbnail_use_guard_limits`)

**Interfaces:**
- Consumes: `MediaMetadata.cover_url` (Task 1).
- Produces: file `request.work_directory / "cover.jpg"` when the fetch succeeds; `InspectResult` is otherwise unchanged (no new field). Name it `COVER_FILE = "cover.jpg"` in `openmedia.sources` and export it.

- [ ] **Step 1: Write failing tests:**
  - `test_cover_is_fetched_beside_the_card_thumbnail`: metadata with `thumbnail_url` (WebP body) and `cover_url` (JPEG body) → both `thumbnail.webp` and `cover.jpg` exist with the exact bytes; the transport saw both URLs, each with `limit=request.thumbnail_limit` and `deadline=request.deadline`.
  - `test_cover_rejects_non_jpeg_and_errors` (parametrized): cover response is `image/webp` with WebP bytes / `text/html` / status 404 / `image/jpeg` without `FF D8 FF` / transport raises → no `cover.jpg`, the card thumbnail is still saved, and the result is returned.
  - `test_cover_without_card_thumbnail`: `thumbnail_url=None`, `cover_url` set → `cover.jpg` is still fetched.

- [ ] **Step 2: Run:** `uv run pytest tests/contract/test_adapter_transports.py -q` → the new tests FAIL.

- [ ] **Step 3: Implement.** Restructure `fetch_optional_thumbnail` so the card fetch no longer returns early when `thumbnail_url` is empty; then fetch the cover in its own `try/except Exception`, accepting only `image/jpeg` + `FF D8 FF`. Leave the docstring true.

- [ ] **Step 4: Run:** `uv run pytest tests/contract/test_adapter_transports.py tests/integration -q` → PASS.

- [ ] **Step 5: Commit:** `git commit -am "feat(music): fetch the small cover during inspection"`

### Task 3: Delivery uses the music player for M4A/MP3

**Files:**
- Modify: `src/openmedia/delivery.py:60-75` (`cover_thumbnail`), `:87-148` (`_send`)
- Test: `tests/contract/test_audio_delivery.py`, `tests/integration/test_youtube_music_flow.py`

**Interfaces:**
- Consumes: `COVER_FILE` (Task 2).
- Produces: `PLAYER_EXTENSIONS = frozenset({"m4a", "mp3"})` in `delivery.py`; `cover_thumbnail(owned_directory: Path) -> Path | None` checks `COVER_FILE` first, then `COVER_NAME` (`thumbnail.jpg`), returning the first that passes.

- [ ] **Step 1: Write failing tests** in `test_audio_delivery.py`:
  - Replace `test_youtube_music_still_sends_a_document` with `test_youtube_music_uses_send_audio_with_cover`: `audio_request(tmp_path, platform="youtube")`, write `jpeg(320, 180)` to `cover.jpg` → method `send_audio`, `title`/`performer`/`duration == 180`, `bot.thumbnails == [that jpeg]`.
  - `test_music_webm_fallback_stays_a_document`: the YouTube request, but the result path/extension is `selected.webm`/`"webm"`/`"audio/webm"` → `send_document`, no `title`, no thumbnail.
  - `test_cover_check_prefers_cover_file`: valid `cover.jpg` and valid `thumbnail.jpg` → returns the `cover.jpg` path.
  - `test_cover_check_falls_back_to_thumbnail`: `cover.jpg` = `jpeg(640, 360)`, `thumbnail.jpg` = `jpeg()` → returns the `thumbnail.jpg` path.
  - `test_non_music_audio_stays_a_document`: `media_kind=MediaKind.VIDEO` metadata with an audio option and `.m4a` → `send_document`.
  - In `tests/integration/test_youtube_music_flow.py`: flip the inverted assertion (`forbidden_audio_player` → record `send_audio` calls); the plain track test now expects exactly one `send_audio` with unchanged bytes. Rename the test `..._delivers_one_unchanged_audio` and update the module/test docstrings.

- [ ] **Step 2: Run:** `uv run pytest tests/contract/test_audio_delivery.py tests/integration/test_youtube_music_flow.py -q` → the new tests FAIL.

- [ ] **Step 3: Implement.** The `_send` condition becomes: `selected.media_type == AUDIO`, `metadata is not None and metadata.media_kind == MediaKind.AUDIO`, and `downloaded.extension.lower() in PLAYER_EXTENSIONS`. The body is otherwise unchanged. Update the `_send` docstring and the code comment that says "SoundCloud" to name the music route.

- [ ] **Step 4: Run:** `uv run pytest -q` (full controlled suite) → all pass. The SoundCloud tests must pass unchanged.

- [ ] **Step 5: Commit:** `git commit -am "feat(music): send YouTube Music M4A/MP3 as playable audio"`

### Task 4: Records, e2e expectations, live proof

**Files:**
- Modify: `specs/005-youtube-music-download/contracts/telegram-bot.md`, `.../source-adapters.md`
- Modify: `specs/009-soundcloud-tracks/contracts/audio-delivery.md` (delivery table + cover-check sentence: `cover.jpg` then `thumbnail.jpg`)
- Modify: `specs/001-media-download/data-model.md` (`cover_url` on MediaMetadata)
- Modify: `CLAUDE.md` (005 paragraph "sent as a document"; 009 paragraph "YouTube Music stays a document")
- Modify: `tests/e2e/test_delivery.py:24`, `tests/e2e/test_music.py` (docstring and kind assertion → audio)
- Modify: the 009 follow-up mention ("switch YouTube Music to sendAudio" → done, pointing at the design doc), wherever it lives under `specs/009-soundcloud-tracks/`

- [ ] **Step 1:** Edit each record. Each amendment cites `docs/superpowers/specs/2026-12-08-youtube-music-player-design.md`. `grep -rn "stays a document\|still sends a document\|remain a document\|as a document" CLAUDE.md specs/005-* specs/009-* tests/e2e` → no stale YouTube Music claim remains.
- [ ] **Step 2:** `uv run pytest -q` → pass. After committing, verify from a clean tree (fixture files changed): `git archive HEAD | tar -x -C <scratch>/clean`, then `uv run pytest -q` there → pass.
- [ ] **Step 3:** Live: `uv run pytest -m live tests/live -k music -q` (yt-dlp shape still yields `cover_url`), then the dev-bot e2e: `uv run --group e2e pytest tests/e2e/test_music.py tests/e2e/test_delivery.py -k music -q` (needs `scripts/dev.sh` running; Keychain account `openmedia-e2e`). Expected: the track arrives as audio with performer "Kevin MacLeod" and a cover.
- [ ] **Step 4: Commit:** `git commit -am "docs(music): record YouTube Music playable audio"`, then push the branch and open the PR; watch CI.
