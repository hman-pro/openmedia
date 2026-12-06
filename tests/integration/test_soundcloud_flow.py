"""Feature 009: a SoundCloud link through the workflow with fakes (spec US1/US3)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from openmedia.bot import build_card
from openmedia.coordinator import MediaWorkflow, RequestRegistry
from openmedia.delivery import deliver_media
from openmedia.models import RequestState
from openmedia.sources import DownloadInput, ErrorCategory, SourceAdapterError, TransportResponse, recognize_source_url
from openmedia.sources.ytdlp import YtDlpAdapter, normalize_info

from tests.integration.test_soundcloud_download import BASE, build_hls

LIMIT = 50_000_000
FIXTURES = Path(__file__).parents[1] / "fixtures/ytdlp"
URL = "https://soundcloud.com/example-artist/example-track?si=share&utm_source=clipboard"


def fixture(name: str) -> dict:
    info = json.loads((FIXTURES / name).read_text())
    # The fixture's playlist URLs point at the synthetic track served below.
    for item in info["formats"]:
        if item["format_id"] == "hls_aac_160k":
            item["url"] = BASE + "playlist.m3u8"
    return info


def workflow_for(tmp_path, info, *, pieces=None, playlist=None):
    seen = SimpleNamespace(cards=[], statuses=[], audio=[], documents=[], downloads=[], failures=[])
    registry = RequestRegistry(monotonic=lambda: 10)

    async def inspect(request):
        assert request.platform == "soundcloud"
        return normalize_info(info, max_file_bytes=LIMIT, source_route=recognize_source_url(request.source_url))

    async def preview(request, result, choices):
        rendered = build_card(request.request_id, result.metadata, choices)
        assert rendered.keyboard is None and choices.automatic
        seen.cards.append(result.metadata)
        return 55

    class Transport:
        def fetch_metadata(self, url, **kwargs):
            assert url == BASE + "playlist.m3u8"
            return TransportResponse(url, 200, {}, playlist.encode())

        def download_pieces(self, urls, destination, **kwargs):
            table = dict(pieces)
            body = b"".join(table[url] for url in urls)
            Path(destination).write_bytes(body)
            return len(body)

    rate = SimpleNamespace(acquire=lambda platform, *args, **kwargs: seen.downloads.append(platform))

    async def download(request, option):
        return YtDlpAdapter().download(DownloadInput(request_id=request.request_id, metadata=request.metadata,
            option=option, work_directory=tmp_path, deadline=1e12, output_limit=LIMIT,
            workspace_limit=128 * 1024 * 1024), transport=Transport(), rate_control=rate)

    async def send_audio(**kwargs):
        seen.audio.append((kwargs.pop("audio").read(), kwargs))
        return SimpleNamespace(message_id=99)

    async def send_document(**kwargs):
        seen.documents.append(kwargs)
        return SimpleNamespace(message_id=98)

    async def deliver(request, result):
        bot = SimpleNamespace(send_audio=send_audio, send_document=send_document)
        return await deliver_media(bot, request=request, downloaded=result, owned_directory=tmp_path,
            max_file_bytes=LIMIT, deadline=1e12, monotonic=lambda: 10)

    async def status(request, stage):
        seen.statuses.append(stage)

    async def notify_failure(request, result):
        seen.failures.append((request, result))
        return result

    workflow = MediaWorkflow(registry, inspect=inspect, publish_preview=preview, download=download,
        deliver=deliver, status=status, max_file_bytes=LIMIT, notify_failure=notify_failure)
    return workflow, seen


async def test_a_soundcloud_track_is_delivered_automatically_as_playable_audio(tmp_path, monkeypatch):
    source = tmp_path / "source"; source.mkdir()
    work = tmp_path / "work"; work.mkdir()
    playlist, pieces = build_hls(source)
    workflow, seen = workflow_for(work, fixture("soundcloud-hls-aac.json"), pieces=pieces, playlist=playlist)

    async def forbidden_selection(**kwargs):
        raise AssertionError("SoundCloud must finish automatically without a tap")

    monkeypatch.setattr(workflow, "select", forbidden_selection)
    request = await workflow.submit(user_id=7, chat_id=77, text=URL, chat_type="private")
    assert request.state is RequestState.COMPLETED
    assert request.media_id == "example-artist/example-track"
    assert seen.statuses == ["checking", "downloading", "sending", "completed"]
    assert len(seen.cards) == 1 and seen.cards[0].platform == "soundcloud"
    assert seen.documents == [] and len(seen.audio) == 1
    body, call = seen.audio[0]
    assert body == b"".join(piece for _, piece in pieces)
    assert call["title"] == "Example Track" and call["performer"] == "Example Artist"
    assert call["filename"] == "Example Track.m4a"
    assert seen.downloads == ["soundcloud"]


async def test_a_preview_only_track_is_refused_with_its_own_text_and_no_file(tmp_path):
    workflow, seen = workflow_for(tmp_path, fixture("soundcloud-preview-only.json"))
    with pytest.raises(SourceAdapterError) as caught:
        await workflow.submit(user_id=7, chat_id=77,
            text="https://soundcloud.com/label-artist/hit-single", chat_type="private")
    assert caught.value.category is ErrorCategory.PREVIEW_ONLY
    [(request, result)] = seen.failures
    assert request.state is RequestState.FAILED
    assert result.error_category == "preview_only"
    assert result.next_step == ("SoundCloud only offers a preview of this track without logging in. "
        "Send another public track link.")
    assert seen.audio == [] and seen.documents == [] and seen.cards == []
