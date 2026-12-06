"""SoundCloud: one automatic native audio message, playable in Telegram, with its metadata."""

from __future__ import annotations

from openmedia.bot import failure_message
from openmedia.sources import ErrorCategory
from tests.e2e import E2E

pytestmark = E2E


async def test_track_arrives_as_audio_with_title_performer_and_duration(chat, case):
    result = await chat.exchange(case("soundcloud-track"))
    assert not result.buttons, "SoundCloud must not show a picker"
    assert any(e["text"].endswith("Audio only — downloading…") for e in result.events)
    assert result.final_status == "Audio only — sent.", result.final_status
    assert len(result.files) == 1
    received = result.files[0]
    assert received.kind == "audio", received.kind
    assert received.mime.startswith("audio/"), received.mime
    assert received.title and received.performer, (received.title, received.performer)
    assert received.duration and received.duration > 0
    assert received.size == len(received.data) <= 50_000_000


async def test_short_link_delivers_the_same_audio_as_its_full_address(chat, case):
    result = await chat.exchange(case("soundcloud-short-link"))
    assert result.final_status == "Audio only — sent.", result.final_status
    assert len(result.files) == 1 and result.files[0].kind == "audio"


async def test_preview_only_track_is_refused_without_a_file(chat, case):
    result = await chat.exchange(case("soundcloud-preview"))
    assert not result.files
    assert result.final_status.endswith(
        failure_message(ErrorCategory.PREVIEW_ONLY, stage="checking", platform="soundcloud"))
