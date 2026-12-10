# Audio Only in the Music Player Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `Audio only` on any source prefers native AAC M4A and any M4A/MP3 audio choice is sent with `send_audio`.

**Architecture:** Three local rule changes: the ordinary-video audio pick in `choices.choose`, the `send_audio` condition in `delivery._send` (plus a title shortener), and `cover_url` for every YouTube page in `sources/ytdlp.normalize_info`. Records amended in place.

**Tech Stack:** Python 3.13, python-telegram-bot, yt-dlp, pytest.

**Spec:** `docs/superpowers/specs/2026-12-10-audio-only-music-player-design.md`

## Global Constraints

- Byte-for-byte delivery; no re-encoding or remuxing of audio or cover.
- `PLAYER_EXTENSIONS = {"m4a", "mp3"}` (unchanged); anything else stays `send_document`.
- Title hint: first line of `title_or_caption`, at most 128 characters, cut with `…`.
- No literal cap outside `config.py`; the effective cap comes in as `max_file_bytes`.
- Commit messages: one line, no attribution.

## Review Focus

1. AAC over the cap while Opus fits (hosted mode, long video) → Opus kept, `audio` not missing.
2. Request with `metadata is None` and an M4A audio file → `send_audio` without title/performer hints, no crash.
3. Caption that is empty, whitespace-only, or starts with a blank line → no empty `title` hint.
4. Music-route behavior (YouTube Music, SoundCloud) byte-identical to before: existing tests unchanged.
5. Ordinary YouTube cover fetch failing → inspection still succeeds (existing optional-cover path).

---

### Task 1: Ranking

**Files:** Modify `src/openmedia/choices.py` (`choose`, ordinary loop). Test `tests/unit/test_choices.py`.

- [ ] Step 1: Change `test_youtube_like_picks_720p_merge_720p_avc1_and_best_audio` to expect `audio` = `"140"`; rename `test_audio_picks_highest_bitrate_any_extension_that_fits` to `test_audio_prefers_aac_m4a_that_fits` expecting `["140"]`; add `test_audio_keeps_opus_when_aac_is_too_large` (140 at 60 MB, 251 at 4 MB, cap 50 MB → `["251"]`, no `audio` missing) and `test_audio_without_aac_keeps_best_bitrate` (only webm options → highest bitrate).
- [ ] Step 2: Run `uv run pytest tests/unit/test_choices.py -q`. Expected: the first two FAIL (got 251).
- [ ] Step 3: In the loop, for `ChoiceKind.AUDIO` use `_pick_audio([o for o in of_kind if _mobile_audio(o)], cap) or _pick_audio(of_kind, cap)`.
- [ ] Step 4: Rerun. Expected: PASS.

### Task 2: Delivery

**Files:** Modify `src/openmedia/delivery.py` (`_send`, new `_player_title(text: str | None) -> str | None`). Test `tests/contract/test_audio_delivery.py`.

- [ ] Step 1: Replace `test_non_music_audio_stays_a_document` with `test_ordinary_video_m4a_audio_uses_send_audio` (VIDEO media_kind, m4a → `send_audio`, title/performer/duration set); add `test_ordinary_video_webm_audio_stays_a_document`, `test_audio_without_metadata_uses_send_audio_without_hints`, and parametrized `test_player_title_is_one_short_line` (`"a\nb"`→`"a"`; 200×`"x"`→127×`"x"`+`"…"`; `"\n\nx"`→`"x"`; `"  "`→no title; `None`→no title).
- [ ] Step 2: Run the file. Expected: the new cases FAIL.
- [ ] Step 3: Condition becomes `selected.media_type == MediaType.AUDIO and downloaded.extension.lower() in PLAYER_EXTENSIONS`; hints from `metadata` only when it is not None; `title` via `_player_title` (first non-blank line, stripped, ≤ 128 chars).
- [ ] Step 4: Rerun. Expected: PASS; the music tests unchanged and green.

### Task 3: Cover for ordinary YouTube

**Files:** Modify `src/openmedia/sources/ytdlp.py` (`normalize_info`). Test `tests/contract/test_ytdlp.py`.

- [ ] Step 1: Replace `test_ordinary_youtube_and_soundcloud_have_no_cover_url` with `test_ordinary_youtube_has_the_small_jpeg_cover_url` (expects the mqdefault URL with no route) and `test_soundcloud_has_no_cover_url`.
- [ ] Step 2: Run. Expected: the YouTube case FAILS (None).
- [ ] Step 3: `cover_url=_small_jpeg_cover(info) if platform == "youtube" else None`.
- [ ] Step 4: Rerun. Expected: PASS.

### Task 4: Records, full suite, PR

- [ ] Amend 003 `contracts/choice-policy.md` (case row, AAC preference for every `Audio only`), 003 and 001 `contracts/telegram-bot.md` (`Audio only` row), 009 `contracts/audio-delivery.md` (table), 005 `contracts/source-adapters.md` (`cover_url`), `CLAUDE.md` (005 and 009 paragraphs).
- [ ] `uv run pytest -q` → all pass; fix any integration test that encoded the old 251/document behavior only where the design changes it.
- [ ] Commit, push, open PR, watch CI.
