from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut

from openmedia.delivery import deliver_media
from openmedia.models import DownloadRequest, FormatOption, MediaMetadata
from openmedia.sources import DownloadResult

# Each kind maps to the Telegram method that must carry it (contracts/telegram-bot.md
# "Delivery method"): both video choices play inline, M4A/MP3 audio plays in the music player.
KINDS = {
    "video": dict(media_type="video", extension="mp4", mime_type="video/mp4", includes_audio=True),
    "silent": dict(media_type="video", extension="mp4", mime_type="video/mp4", includes_audio=False),
    "audio": dict(media_type="audio", extension="m4a", mime_type="audio/mp4", includes_audio=None),
}
METHOD = {"video": "send_video", "silent": "send_video", "audio": "send_audio"}
FILE_ARG = {"send_video": "video", "send_document": "document", "send_audio": "audio"}


def selected_request(
    tmp_path: Path,
    kind: str = "video",
    *,
    width: int | None = 640,
    height: int | None = 360,
    measured: dict | None = None,
    title: str | None = None,
    include_metadata: bool = False,
) -> tuple[DownloadRequest, DownloadResult]:
    shape = KINDS[kind]
    dims = {"width": width, "height": height} if shape["media_type"] == "video" else {}
    option = FormatOption(
        option_id=0,
        adapter="fixture",
        source_format_id="native",
        **shape,
        **dims,
    )
    request = DownloadRequest(
        request_id="0123456789abcdef0123456789abcdef",
        user_id=1,
        chat_id=2,
        source_url="https://www.youtube.com/watch?v=abcDEF12345",
        platform="youtube",
        media_id="abcDEF12345",
        state="sending",
        options=(option,),
        selected_option_id=0,
        work_directory=tmp_path,
    )
    if include_metadata or title is not None:
        request.metadata = MediaMetadata(
            platform=request.platform,
            canonical_url=request.source_url,
            media_id=request.media_id,
            title_or_caption=title,
        )
    path = tmp_path / f"selected.{shape['extension']}"
    path.write_bytes(b"fixture-native-bytes")
    result = DownloadResult(
        path,
        path.stat().st_size,
        request.media_id,
        "native",
        shape["media_type"],
        shape["extension"],
        shape["mime_type"],
        **(measured or {}),
    )
    return request, result


class Bot:
    """Fake Telegram bot recording which send method ran and with what arguments."""

    def __init__(self, *outcomes, carrier: str = "video") -> None:
        self.outcomes = list(outcomes)
        self.carrier = carrier
        self.calls: list[tuple[str, dict]] = []
        self.bytes: list[bytes] = []

    async def _send(self, method: str, kwargs: dict):
        recorded = dict(kwargs)
        self.bytes.append(recorded.pop(FILE_ARG[method]).read())
        self.calls.append((method, recorded))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        attributes = {"message_id": outcome, "video": None, "animation": None, "document": None, "audio": None}
        attributes[self.carrier] = object()
        return type("Message", (), attributes)()

    async def send_video(self, **kwargs):
        return await self._send("send_video", kwargs)

    async def send_document(self, **kwargs):
        return await self._send("send_document", kwargs)

    async def send_audio(self, **kwargs):
        return await self._send("send_audio", kwargs)


async def deliver(bot: Bot, tmp_path: Path, kind: str = "video", **kwargs):
    request, result = selected_request(
        tmp_path,
        kind,
        width=kwargs.get("width", 640),
        height=kwargs.get("height", 360),
        measured=kwargs.get("measured"),
        title=kwargs.get("title"),
        include_metadata=kwargs.get("include_metadata", False),
    )
    return await deliver_media(
        bot,
        request=request,
        downloaded=result,
        owned_directory=tmp_path,
        max_file_bytes=50_000_000,
        deadline=100,
        duration_seconds=kwargs.get("duration_seconds"),
        monotonic=kwargs.get("monotonic", lambda: 0),
        sleep=kwargs.get("sleep", asyncio.sleep),
    )


@pytest.mark.parametrize("kind", ["video", "silent"])
async def test_video_kinds_use_send_video_with_streaming_and_known_metadata(kind, tmp_path: Path) -> None:
    bot = Bot(77)
    result = await deliver(bot, tmp_path, kind, duration_seconds=12)
    assert result.status == "confirmed"
    assert result.message_id == 77
    assert [method for method, _ in bot.calls] == ["send_video"]
    _, kwargs = bot.calls[0]
    assert kwargs["chat_id"] == 2
    assert kwargs["supports_streaming"] is True
    assert kwargs["width"] == 640
    assert kwargs["height"] == 360
    assert kwargs["duration"] == 12
    assert bot.bytes == [b"fixture-native-bytes"]


@pytest.mark.parametrize("kind", ["video", "silent"])
async def test_video_metadata_is_omitted_when_unknown(kind, tmp_path: Path) -> None:
    bot = Bot(77)
    result = await deliver(bot, tmp_path, kind, width=None, height=None, duration_seconds=None)
    assert result.status == "confirmed"
    method, kwargs = bot.calls[0]
    assert method == "send_video"
    assert kwargs["supports_streaming"] is True
    for key in ("width", "height", "duration"):
        assert kwargs.get(key) is None, key


@pytest.mark.parametrize("kind", ["video", "silent"])
async def test_video_metadata_comes_from_the_measured_file_when_the_source_omits_it(kind, tmp_path: Path) -> None:
    # An Instagram progressive MP4 lists no dimensions or duration; without these hints
    # Telegram's player guesses the frame shape and shows 0:00.
    measured = {"width": 720, "height": 1280, "duration_seconds": 209.789}
    bot = Bot(77)
    await deliver(bot, tmp_path, kind, width=None, height=None, duration_seconds=None, measured=measured)
    _, kwargs = bot.calls[0]
    assert (kwargs["width"], kwargs["height"], kwargs["duration"]) == (720, 1280, 210)
    assert bot.bytes == [b"fixture-native-bytes"]


async def test_measured_video_metadata_wins_over_source_listing(tmp_path: Path) -> None:
    measured = {"width": 720, "height": 1280, "duration_seconds": 30.4}
    bot = Bot(77)
    await deliver(bot, tmp_path, width=640, height=360, duration_seconds=12, measured=measured)
    _, kwargs = bot.calls[0]
    assert (kwargs["width"], kwargs["height"], kwargs["duration"]) == (720, 1280, 30)


async def test_m4a_audio_uses_send_audio(tmp_path: Path) -> None:
    bot = Bot(55, carrier="audio")
    result = await deliver(bot, tmp_path, "audio", duration_seconds=12)
    assert result.status == "confirmed"
    assert result.message_id == 55
    assert [method for method, _ in bot.calls] == ["send_audio"]
    assert "supports_streaming" not in bot.calls[0][1]
    assert bot.bytes == [b"fixture-native-bytes"]


@pytest.mark.parametrize("carrier", ["video", "animation", "document"])
async def test_send_video_confirmed_whatever_message_type_telegram_returns(carrier, tmp_path: Path) -> None:
    bot = Bot(88, carrier=carrier)
    result = await deliver(bot, tmp_path, "silent", duration_seconds=5)
    assert [method for method, _ in bot.calls] == ["send_video"]
    assert result.status == "confirmed"
    assert result.message_id == 88
    assert result.actual_bytes == len(b"fixture-native-bytes")


@pytest.mark.parametrize("kind", ["video", "silent", "audio"])
@pytest.mark.parametrize(
    ("error", "category"),
    [(BadRequest("rejected"), "telegram_rejected"), (Forbidden("blocked"), "blocked")],
)
async def test_definite_rejections_are_failed(kind, error, category, tmp_path: Path) -> None:
    # A rejected sendAudio is retried once as a document (2026-12-10 design); a block is not.
    fallback = kind == "audio" and category == "telegram_rejected"
    bot = Bot(error, error) if fallback else Bot(error)
    result = await deliver(bot, tmp_path, kind, title="[Source] _title_")
    assert result.status == "failed"
    assert result.error_category == category
    expected = [METHOD[kind], "send_document"] if fallback else [METHOD[kind]]
    assert [method for method, _ in bot.calls] == expected
    assert all(sent["caption"] == "[Source] _title_" for _, sent in bot.calls)
    assert bot.bytes == [b"fixture-native-bytes"] * len(expected)


@pytest.mark.parametrize("kind", ["video", "silent", "audio"])
async def test_retry_after_retries_only_inside_same_deadline(kind, tmp_path: Path) -> None:
    now = [0.0]

    async def advance(seconds: float) -> None:
        now[0] += seconds

    bot = Bot(RetryAfter(2), 88)
    result = await deliver(bot, tmp_path, kind, monotonic=lambda: now[0], sleep=advance)
    assert result.status == "confirmed"
    assert result.message_id == 88
    assert [method for method, _ in bot.calls] == [METHOD[kind], METHOD[kind]]


@pytest.mark.parametrize("kind", ["video", "silent", "audio"])
async def test_retry_after_past_deadline_is_not_retried(kind, tmp_path: Path) -> None:
    now = [0.0]

    async def advance(seconds: float) -> None:
        now[0] += seconds

    bot = Bot(RetryAfter(500), 88)
    result = await deliver(bot, tmp_path, kind, monotonic=lambda: now[0], sleep=advance)
    assert result.status == "failed"
    assert result.error_category == "rate_limited"
    assert len(bot.calls) == 1


@pytest.mark.parametrize("kind", ["video", "silent", "audio"])
@pytest.mark.parametrize("error", [NetworkError("connection lost after upload"), TimedOut("timed out")])
async def test_ambiguous_network_outcome_is_unknown_and_never_retried(kind, error, tmp_path: Path) -> None:
    bot = Bot(error, 99)
    result = await deliver(bot, tmp_path, kind, title="[Source] _title_")
    assert result.status == "unknown"
    assert result.error_category == "ambiguous_upload"
    assert "check" in result.next_step.lower()
    assert len(bot.calls) == 1
    assert bot.calls[0][0] == METHOD[kind]
    assert bot.calls[0][1]["caption"] == "[Source] _title_"
    assert bot.bytes == [b"fixture-native-bytes"]


async def test_changed_format_or_size_is_rejected_before_send(tmp_path: Path) -> None:
    request, result = selected_request(tmp_path)
    changed = DownloadResult(result.path, result.actual_bytes, result.media_id, "different", "video", "mp4", "video/mp4")
    bot = Bot(99)
    delivery = await deliver_media(
        bot,
        request=request,
        downloaded=changed,
        owned_directory=tmp_path,
        max_file_bytes=50_000_000,
        deadline=100,
        monotonic=lambda: 0,
    )
    assert delivery.status == "failed"
    assert delivery.error_category == "format_changed"
    assert bot.calls == []


@pytest.mark.parametrize("kind", ["video", "audio"])
@pytest.mark.parametrize(
    ("title", "include_metadata", "caption", "stem"),
    [
        pytest.param(None, False, "Untitled media", "Untitled media", id="absent-metadata"),
        pytest.param(None, True, "Untitled media", "Untitled media", id="missing-title"),
        pytest.param("\x00\u200b\u202e", True, "Untitled media", "Untitled media", id="display-empty"),
        pytest.param("  A\tB\nC\x00  ", True, "A B C", "A B C", id="whitespace-controls"),
        pytest.param("A/B:*?C", True, "A/B:*?C", "A_B_C", id="unsafe-runs"),
        pytest.param(".. / ..", True, ".. / ..", "Untitled media", id="unusable-stem"),
        pytest.param("CON.txt", True, "CON.txt", "_CON.txt", id="reserved-basename"),
        pytest.param("[雪] _été_ <b>🌿</b>", True, "[雪] _été_ <b>🌿</b>", "[雪] _été_ _b_🌿_b_", id="literal-unicode-markup"),
    ],
)
async def test_imperfect_titles_are_upload_labels_only(
    kind, title, include_metadata, caption, stem, tmp_path: Path,
) -> None:
    bot = Bot(77, carrier="video" if kind == "video" else "audio")
    result = await deliver(bot, tmp_path, kind, title=title, include_metadata=include_metadata)
    assert result.status == "confirmed"
    assert result.actual_bytes == len(b"fixture-native-bytes")
    assert [method for method, _ in bot.calls] == [METHOD[kind]]
    assert bot.bytes == [b"fixture-native-bytes"]
    extension = KINDS[kind]["extension"]
    assert sorted(path.name for path in tmp_path.iterdir()) == [f"selected.{extension}"]
    assert (tmp_path / f"selected.{extension}").read_bytes() == b"fixture-native-bytes"
    kwargs = bot.calls[0][1]
    assert kwargs["caption"] == caption
    assert kwargs["filename"] == f"{stem}.{extension}"
    assert "parse_mode" in kwargs and kwargs["parse_mode"] is None
    assert not kwargs.get("caption_entities")


@pytest.mark.parametrize("kind", ["video", "audio"])
@pytest.mark.parametrize("title", [None, "Original title"])
async def test_retry_after_freezes_original_labels_even_if_metadata_changes(
    kind, title, tmp_path: Path,
) -> None:
    request, downloaded = selected_request(tmp_path, kind, title=title)
    now = [0.0]
    waits = []

    async def advance_and_replace_metadata(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds
        request.metadata = MediaMetadata(
            platform=request.platform,
            canonical_url=request.source_url,
            media_id=request.media_id,
            title_or_caption="Replacement title",
        )

    bot = Bot(RetryAfter(2), 88)
    result = await deliver_media(
        bot,
        request=request,
        downloaded=downloaded,
        owned_directory=tmp_path,
        max_file_bytes=50_000_000,
        deadline=100,
        monotonic=lambda: now[0],
        sleep=advance_and_replace_metadata,
    )
    assert result.status == "confirmed"
    assert result.message_id == 88
    assert result.actual_bytes == len(b"fixture-native-bytes")
    assert waits == [2]
    assert [method for method, _ in bot.calls] == [METHOD[kind], METHOD[kind]]
    assert bot.bytes == [b"fixture-native-bytes", b"fixture-native-bytes"]
    expected = title if title is not None else "Untitled media"
    for _, kwargs in bot.calls:
        assert kwargs["caption"] == expected
        assert kwargs["filename"] == f"{expected}.{KINDS[kind]['extension']}"
        assert "parse_mode" in kwargs and kwargs["parse_mode"] is None
        assert not kwargs.get("caption_entities")


@pytest.mark.parametrize("kind", ["video", "audio"])
@pytest.mark.parametrize("failure", ["timeout", "invalid_output"])
async def test_title_labels_do_not_change_pre_upload_failures(kind, failure, tmp_path: Path) -> None:
    request, downloaded = selected_request(tmp_path, kind, title="A/B\x00")
    if failure == "invalid_output":
        downloaded.path.unlink()
    bot = Bot(99)
    result = await deliver_media(
        bot,
        request=request,
        downloaded=downloaded,
        owned_directory=tmp_path,
        max_file_bytes=50_000_000,
        deadline=100,
        monotonic=lambda: 100 if failure == "timeout" else 0,
    )
    assert result.status == "failed"
    assert result.error_category == failure
    assert result.failed_stage == "sending"
    assert result.notification_sent is False
    assert bot.calls == []
    assert bot.bytes == []
