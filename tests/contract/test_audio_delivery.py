"""Audio in M4A/MP3 is sent with sendAudio on every route (009 contracts/audio-delivery.md, 2026-12-10 design)."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest
from telegram.error import BadRequest, Forbidden, TimedOut

from openmedia.delivery import COVER_MAX_BYTES, COVER_MAX_SIDE, _player_title, cover_thumbnail, deliver_media
from openmedia.models import DownloadRequest, FormatOption, MediaKind, MediaMetadata
from openmedia.sources import DownloadResult


def jpeg(width: int = 300, height: int = 300, *, padding: int = 0, sof: int = 0xC0) -> bytes:
    """A structurally valid JPEG header: SOI, APP0, a DHT before the frame, then SOFn."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    dht = b"\xff\xc4" + struct.pack(">H", 4) + b"\x00\x00"
    frame = bytes([0xFF, sof]) + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + dht + frame + b"\x00" * padding + b"\xff\xd9"


class AudioBot:
    def __init__(self, *outcomes) -> None:
        self.outcomes = list(outcomes) or [91]
        self.calls: list[tuple[str, dict]] = []
        self.bytes: list[bytes] = []
        self.thumbnails: list[bytes | None] = []

    async def _send(self, method: str, file_arg: str, kwargs: dict):
        recorded = dict(kwargs)
        self.bytes.append(recorded.pop(file_arg).read())
        thumb = recorded.pop("thumbnail", None)
        self.thumbnails.append(thumb.read() if thumb is not None else None)
        self.calls.append((method, recorded))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return type("Message", (), {"message_id": outcome})()

    async def send_audio(self, **kwargs):
        return await self._send("send_audio", "audio", kwargs)

    async def send_document(self, **kwargs):
        return await self._send("send_document", "document", kwargs)

    async def send_video(self, **kwargs):
        return await self._send("send_video", "video", kwargs)


def audio_request(tmp_path: Path, *, platform: str = "soundcloud", title: str | None = "Mezzo Valzer",
        creator: str | None = "Example Artist", measured: float | None = 180.13, format_id: str = "hls_aac_160k",
        extension: str = "m4a", mime_type: str = "audio/mp4",
        acodec: str | None = None) -> tuple[DownloadRequest, DownloadResult]:
    canonical = ("https://soundcloud.com/example-artist/example-track" if platform == "soundcloud"
        else "https://music.youtube.com/watch?v=abcDEF12345")
    media_id = "example-artist/example-track" if platform == "soundcloud" else "abcDEF12345"
    option = FormatOption(0, "yt_dlp", format_id, "audio", extension, mime_type, bitrate=160,
        transport_ref={"acodec": acodec} if acodec else None)
    request = DownloadRequest(request_id="0123456789abcdef0123456789abcdef", user_id=1, chat_id=2,
        source_url=canonical, platform=platform, media_id=media_id, state="sending", options=(option,),
        selected_option_id=0, work_directory=tmp_path)
    request.metadata = MediaMetadata(platform, canonical, media_id, title_or_caption=title, creator=creator,
        duration_seconds=181.0, media_kind=MediaKind.AUDIO)
    path = tmp_path / f"selected.{extension}"
    path.write_bytes(b"\x00\x00\x00\x18ftypM4A joined-native-pieces")
    result = DownloadResult(path, path.stat().st_size, media_id, format_id, "audio", extension, mime_type,
        duration_seconds=measured)
    return request, result


async def deliver(bot, request, result, tmp_path):
    return await deliver_media(bot, request=request, downloaded=result, owned_directory=tmp_path,
        max_file_bytes=50_000_000, deadline=100, duration_seconds=181.0, monotonic=lambda: 0)


async def test_soundcloud_uses_send_audio_with_metadata_and_cover(tmp_path):
    request, result = audio_request(tmp_path)
    cover = jpeg()
    (tmp_path / "thumbnail.jpg").write_bytes(cover)
    bot = AudioBot()
    delivery = await deliver(bot, request, result, tmp_path)
    assert delivery.status == "confirmed" and delivery.message_id == 91
    method, kwargs = bot.calls[0]
    assert method == "send_audio"
    assert kwargs["title"] == "Mezzo Valzer" and kwargs["performer"] == "Example Artist"
    assert kwargs["duration"] == 180
    assert kwargs["caption"] == "Mezzo Valzer" and kwargs["filename"] == "Mezzo Valzer.m4a"
    assert kwargs["parse_mode"] is None and kwargs["chat_id"] == 2
    assert bot.bytes == [result.path.read_bytes()] and bot.thumbnails == [cover]


async def test_missing_metadata_is_omitted_and_source_duration_is_the_fallback(tmp_path):
    request, result = audio_request(tmp_path, title=None, creator=None, measured=None)
    bot = AudioBot()
    await deliver(bot, request, result, tmp_path)
    method, kwargs = bot.calls[0]
    assert method == "send_audio"
    assert "title" not in kwargs and "performer" not in kwargs
    assert kwargs["duration"] == 181 and bot.thumbnails == [None]


async def test_youtube_music_uses_send_audio_with_cover(tmp_path):
    request, result = audio_request(tmp_path, platform="youtube")
    cover = jpeg(320, 180)
    (tmp_path / "cover.jpg").write_bytes(cover)
    bot = AudioBot()
    await deliver(bot, request, result, tmp_path)
    method, kwargs = bot.calls[0]
    assert method == "send_audio"
    assert kwargs["title"] == "Mezzo Valzer" and kwargs["performer"] == "Example Artist"
    assert kwargs["duration"] == 180
    assert bot.bytes == [result.path.read_bytes()] and bot.thumbnails == [cover]


async def test_music_webm_fallback_stays_a_document(tmp_path):
    request, result = audio_request(tmp_path, platform="youtube", format_id="251", extension="webm",
        mime_type="audio/webm")
    (tmp_path / "cover.jpg").write_bytes(jpeg(320, 180))
    bot = AudioBot()
    await deliver(bot, request, result, tmp_path)
    assert [method for method, _ in bot.calls] == ["send_document"]
    assert "title" not in bot.calls[0][1] and bot.thumbnails == [None]


async def test_soundcloud_mp3_uses_send_audio(tmp_path):
    request, result = audio_request(tmp_path, format_id="hls_mp3_128k", extension="mp3", mime_type="audio/mpeg")
    bot = AudioBot()
    await deliver(bot, request, result, tmp_path)
    assert [method for method, _ in bot.calls] == ["send_audio"]


def ordinary_video(request: DownloadRequest, *, title: str | None = "Mezzo Valzer") -> None:
    metadata = request.metadata
    request.metadata = MediaMetadata(metadata.platform, "https://www.youtube.com/watch?v=abcDEF12345",
        metadata.media_id, title_or_caption=title, creator=metadata.creator,
        duration_seconds=181.0, media_kind=MediaKind.VIDEO)


async def test_ordinary_video_m4a_audio_uses_send_audio(tmp_path):
    request, result = audio_request(tmp_path, platform="youtube", format_id="140")
    ordinary_video(request)
    cover = jpeg(320, 180)
    (tmp_path / "cover.jpg").write_bytes(cover)
    bot = AudioBot()
    await deliver(bot, request, result, tmp_path)
    method, kwargs = bot.calls[0]
    assert method == "send_audio"
    assert kwargs["title"] == "Mezzo Valzer" and kwargs["performer"] == "Example Artist"
    assert kwargs["duration"] == 180
    assert bot.bytes == [result.path.read_bytes()] and bot.thumbnails == [cover]


async def test_ordinary_video_webm_audio_stays_a_document(tmp_path):
    request, result = audio_request(tmp_path, platform="youtube", format_id="251", extension="webm",
        mime_type="audio/webm")
    ordinary_video(request)
    bot = AudioBot()
    await deliver(bot, request, result, tmp_path)
    assert [method for method, _ in bot.calls] == ["send_document"]


async def test_a_long_caption_gives_a_one_line_player_title(tmp_path):
    caption = "First line of a reel\n#tag #tag\n" + "x" * 300
    request, result = audio_request(tmp_path, platform="youtube", format_id="140")
    ordinary_video(request, title=caption)
    bot = AudioBot()
    await deliver(bot, request, result, tmp_path)
    method, kwargs = bot.calls[0]
    assert method == "send_audio" and kwargs["title"] == "First line of a reel"


async def test_audio_without_metadata_uses_send_audio_without_hints(tmp_path):
    request, result = audio_request(tmp_path, platform="youtube", format_id="140")
    request.metadata = None
    bot = AudioBot()
    await deliver(bot, request, result, tmp_path)
    method, kwargs = bot.calls[0]
    assert method == "send_audio" and "title" not in kwargs and "performer" not in kwargs
    assert bot.bytes == [result.path.read_bytes()]


async def test_a_rejected_audio_upload_falls_back_to_a_document_once(tmp_path):
    request, result = audio_request(tmp_path, platform="youtube", format_id="140")
    ordinary_video(request)
    bot = AudioBot(BadRequest("Wrong file type"), 92)
    delivery = await deliver(bot, request, result, tmp_path)
    assert delivery.status == "confirmed" and delivery.message_id == 92
    assert [method for method, _ in bot.calls] == ["send_audio", "send_document"]
    assert bot.bytes == [result.path.read_bytes()] * 2


async def test_a_rejected_fallback_document_is_a_failure(tmp_path):
    request, result = audio_request(tmp_path, platform="youtube", format_id="140")
    bot = AudioBot(BadRequest("Wrong file type"), BadRequest("Still wrong"))
    delivery = await deliver(bot, request, result, tmp_path)
    assert delivery.status == "failed"
    assert [method for method, _ in bot.calls] == ["send_audio", "send_document"]


@pytest.mark.parametrize("error", [Forbidden("blocked"), TimedOut()])
async def test_other_audio_errors_never_fall_back(tmp_path, error):
    request, result = audio_request(tmp_path, platform="youtube", format_id="140")
    bot = AudioBot(error)
    await deliver(bot, request, result, tmp_path)
    assert [method for method, _ in bot.calls] == ["send_audio"]


@pytest.mark.parametrize(("acodec", "method"), [
    ("mp4a.40.2", "send_audio"),
    ("opus", "send_document"),
    (None, "send_document"),
])
async def test_audio_only_mp4_plays_only_when_it_is_aac(tmp_path, acodec, method):
    request, result = audio_request(tmp_path, platform="youtube", format_id="dash-audio", extension="mp4",
        acodec=acodec)
    ordinary_video(request)
    bot = AudioBot()
    await deliver(bot, request, result, tmp_path)
    assert [name for name, _ in bot.calls] == [method]
    assert bot.bytes == [result.path.read_bytes()]


@pytest.mark.parametrize(("text", "expected"), [
    ("x" * 126 + "e\u0301e\u0301", "x" * 126 + "\u2026"),
    ("x" * 124 + "\U0001f469\u200d\U0001f469\u200d\U0001f467", "x" * 124 + "\u2026"),
    ("x" * 122 + "\U0001f469\u200d\U0001f469\u200d\U0001f467" + "yy", "x" * 122 + "\U0001f469\u200d\U0001f469\u200d\U0001f467" + "\u2026"),
])
def test_player_title_never_splits_a_character(text, expected):
    assert _player_title(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("Mezzo Valzer", "Mezzo Valzer"),
    ("a\nb", "a"),
    ("\n\n  x  \ny", "x"),
    ("x" * 128, "x" * 128),
    ("x" * 200, "x" * 127 + "\u2026"),
    ("   ", None),
    ("", None),
    (None, None),
])
def test_player_title_is_one_short_line(text, expected):
    assert _player_title(text) == expected


async def test_an_audio_timeout_is_still_an_unknown_outcome(tmp_path):
    request, result = audio_request(tmp_path)
    bot = AudioBot(TimedOut("slow"))
    delivery = await deliver(bot, request, result, tmp_path)
    assert delivery.status == "unknown" and delivery.error_category == "ambiguous_upload"


@pytest.mark.parametrize(("body", "accepted"), [
    (jpeg(300, 300), True),
    (jpeg(COVER_MAX_SIDE, 1), True),
    (jpeg(300, 300, sof=0xC2), True),
    (jpeg(500, 500), False),
    (jpeg(300, COVER_MAX_SIDE + 1), False),
    (jpeg(0, 300), False),
    (jpeg(300, 300, padding=COVER_MAX_BYTES), False),
    (b"\x89PNG\r\n\x1a\n" + bytes(64), False),
    (jpeg()[:12], False),
    (b"\xff\xd8\xff\xe0\xff\xff", False),
], ids=["300", "edge", "progressive", "500", "too-tall", "zero", "too-big", "png", "truncated", "garbage"])
def test_cover_check(tmp_path, body, accepted):
    (tmp_path / "thumbnail.jpg").write_bytes(body)
    assert (cover_thumbnail(tmp_path) == tmp_path / "thumbnail.jpg") is accepted


def test_cover_check_ignores_missing_and_linked_files(tmp_path):
    assert cover_thumbnail(tmp_path) is None
    outside = tmp_path.parent / f"{tmp_path.name}-outside.jpg"
    outside.write_bytes(jpeg())
    (tmp_path / "thumbnail.jpg").symlink_to(outside)
    assert cover_thumbnail(tmp_path) is None


def test_cover_check_prefers_cover_file(tmp_path):
    (tmp_path / "cover.jpg").write_bytes(jpeg(320, 180))
    (tmp_path / "thumbnail.jpg").write_bytes(jpeg())
    assert cover_thumbnail(tmp_path) == tmp_path / "cover.jpg"


def test_cover_check_falls_back_to_thumbnail(tmp_path):
    (tmp_path / "cover.jpg").write_bytes(jpeg(640, 360))
    (tmp_path / "thumbnail.jpg").write_bytes(jpeg())
    assert cover_thumbnail(tmp_path) == tmp_path / "thumbnail.jpg"
