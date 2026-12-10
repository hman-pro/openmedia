"""Feature 011 T008: local-mode delivery sends a hard link by file:// path (contracts "Delivery")."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
from telegram import Bot

from openmedia.delivery import deliver_media
from openmedia.media_titles import derive_media_titles
from openmedia.models import DownloadRequest, FormatOption, MediaKind, MediaMetadata
from openmedia.sources import DownloadResult
from tests.conftest import FAKE_BOT_TOKEN, FakeTelegramTransport

TITLE = "Zażółć: Mezzo Valzer #1"
KINDS = {
    "video": ("video", "mp4", "video/mp4", "sendVideo", "video"),
    "audio": ("audio", "m4a", "audio/mp4", "sendAudio", "audio"),
    "audio-webm": ("audio", "webm", "audio/webm", "sendDocument", "document"),
    "image": ("image", "jpg", "image/jpeg", "sendDocument", "document"),
    "music": ("audio", "m4a", "audio/mp4", "sendAudio", "audio"),
}


def build(tmp_path: Path, kind: str, *, content: bytes = b"native bytes" * 100):
    media_type, extension, mime, method, argument = KINDS[kind]
    option = FormatOption(0, "fixture", "native", media_type, extension, mime,
        includes_audio=True if media_type == "video" else None)
    request = DownloadRequest(
        request_id="0123456789abcdef0123456789abcdef", user_id=1, chat_id=2,
        source_url="https://music.youtube.com/watch?v=abcDEF12345" if kind == "music"
        else "https://www.youtube.com/watch?v=abcDEF12345",
        platform="youtube", media_id="abcDEF12345", state="sending", options=(option,),
        selected_option_id=0, work_directory=tmp_path)
    request.metadata = MediaMetadata(
        "youtube", request.source_url, "abcDEF12345", title_or_caption=TITLE, creator="Someone",
        media_kind=MediaKind.AUDIO if kind == "music" else MediaKind.VIDEO)
    path = tmp_path / f"selected.{extension}"
    path.write_bytes(content)
    result = DownloadResult(path, len(content), "abcDEF12345", "native", media_type, extension, mime)
    return request, result, method, argument


def make_bot(local_mode: bool) -> tuple[Bot, FakeTelegramTransport]:
    transport = FakeTelegramTransport()
    return Bot(FAKE_BOT_TOKEN, request=transport, get_updates_request=FakeTelegramTransport(),
        local_mode=local_mode), transport


async def run(bot, request, result, tmp_path, *, local_mode: bool):
    return await deliver_media(bot, request=request, downloaded=result, owned_directory=tmp_path,
        max_file_bytes=536_870_912 if local_mode else 50_000_000, deadline=100, monotonic=lambda: 0,
        local_mode=local_mode)


@pytest.mark.parametrize("kind", ["video", "audio", "audio-webm", "image", "music"])
async def test_local_mode_sends_a_file_uri_to_a_hard_link_named_after_the_title(tmp_path: Path, kind: str) -> None:
    request, result, method, argument = build(tmp_path, kind)
    bot, transport = make_bot(True)
    transport.queue_result(method, {"message_id": 77, "date": 0, "chat": {"id": 2, "type": "private"}})
    delivery = await run(bot, request, result, tmp_path, local_mode=True)
    assert delivery.status == "confirmed" and delivery.message_id == 77
    call = transport.calls_to(method)[0]
    value = call.parameters[argument]
    assert isinstance(value, str) and value.startswith("file://")
    assert argument not in call.multipart  # no multipart media part
    sent = Path(unquote(urlsplit(value).path))
    assert sent.parent == tmp_path / "send"
    assert sent.name == derive_media_titles(TITLE, result.extension).filename
    assert "Mezzo" in sent.name and "ż" in sent.name
    # Same inode: a link, not a copy; bytes unchanged.
    assert os.stat(sent).st_ino == os.stat(result.path).st_ino
    assert sent.read_bytes() == result.path.read_bytes()


async def test_percent_encoding_round_trips_the_name(tmp_path: Path) -> None:
    request, result, method, argument = build(tmp_path, "video")
    bot, transport = make_bot(True)
    await run(bot, request, result, tmp_path, local_mode=True)
    value = transport.calls_to(method)[0].parameters[argument]
    assert " " not in value and "ż" not in value and "%20" in value and "%C5%BC" in value
    assert (tmp_path / "send").is_dir()
    [link] = list((tmp_path / "send").iterdir())
    assert unquote(urlsplit(value).path) == str(link)


async def test_music_cover_is_still_multipart(tmp_path: Path) -> None:
    from tests.contract.test_audio_delivery import jpeg

    request, result, method, argument = build(tmp_path, "music")
    (tmp_path / "cover.jpg").write_bytes(jpeg())
    bot, transport = make_bot(True)
    await run(bot, request, result, tmp_path, local_mode=True)
    call = transport.calls_to("sendAudio")[0]
    assert call.parameters["audio"].startswith("file://") and "audio" not in call.multipart
    assert call.parameters["thumbnail"].startswith("attach://") and len(call.multipart) == 1


async def test_link_failure_is_local_file_and_nothing_is_sent(tmp_path: Path, monkeypatch) -> None:
    request, result, method, _argument = build(tmp_path, "video")
    bot, transport = make_bot(True)

    def refuse(*args, **kwargs):
        raise OSError("cross-device")

    monkeypatch.setattr(os, "link", refuse)
    delivery = await run(bot, request, result, tmp_path, local_mode=True)
    assert delivery.status == "failed" and delivery.error_category == "local_file"
    assert transport.calls == []


async def test_a_retry_after_reuses_the_same_link(tmp_path: Path) -> None:
    request, result, method, argument = build(tmp_path, "video")
    bot, transport = make_bot(True)
    transport.queue_error("sendVideo", "Too Many Requests", status_code=429, parameters={"retry_after": 1})
    transport.queue_result("sendVideo", {"message_id": 5, "date": 0, "chat": {"id": 2, "type": "private"}})
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    delivery = await deliver_media(bot, request=request, downloaded=result, owned_directory=tmp_path,
        max_file_bytes=536_870_912, deadline=100, monotonic=lambda: 0, sleep=sleep, local_mode=True)
    assert delivery.status == "confirmed"
    assert len(transport.calls_to("sendVideo")) == 2 and slept == [1.0]
    values = {call.parameters["video"] for call in transport.calls_to("sendVideo")}
    assert len(values) == 1


async def test_hosted_mode_still_uploads_multipart(tmp_path: Path) -> None:
    request, result, method, argument = build(tmp_path, "video")
    bot, transport = make_bot(False)
    await run(bot, request, result, tmp_path, local_mode=False)
    call = transport.calls_to(method)[0]
    assert argument in call.multipart
    assert call.multipart[argument][0] == derive_media_titles(TITLE, "mp4").filename
    assert not (tmp_path / "send").exists()


async def test_hosted_default_is_unchanged(tmp_path: Path) -> None:
    request, result, method, argument = build(tmp_path, "video")
    bot, transport = make_bot(False)
    delivery = await deliver_media(bot, request=request, downloaded=result, owned_directory=tmp_path,
        max_file_bytes=50_000_000, deadline=100, monotonic=lambda: 0)
    assert argument in transport.calls_to(method)[0].multipart
    assert delivery.error_category != "local_file"
