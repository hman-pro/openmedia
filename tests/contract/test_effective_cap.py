"""Feature 011 T004: every size decision follows the request's effective cap."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from openmedia.models import Availability, MediaType
from openmedia.sources import InspectInput, TransportResponse

ROOT = Path(__file__).parents[2]
LOCAL_CAP = 536_870_912
HOSTED_CAP = 50_000_000


class SizedImageTransport:
    def __init__(self, length: int) -> None:
        self.length = length

    def fetch(self, url, *, limit, **kwargs):
        page = (ROOT / "tests/fixtures/linkedin/linkedin-image-single.html").read_text().encode()
        return TransportResponse(url, 200, {"content-type": "text/html"}, page)

    def head(self, url, **kwargs):
        return TransportResponse(url, 200, {"content-type": "image/jpeg", "content-length": str(self.length)}, b"")


class QuietRate:
    def acquire(self, platform, request_class, *, deadline):
        return 0

    def limited(self, *args, **kwargs):
        return None


def _linkedin_image(tmp_path: Path, size: int, limit: int):
    from openmedia.sources.linkedin import LinkedInImageAdapter

    request = InspectInput(
        source_url=f"https://www.linkedin.com/feed/update/urn:li:activity:{_identity()}",
        request_id="0123456789abcdef0123456789abcdef", work_directory=tmp_path, deadline=100,
        output_limit=limit)
    return LinkedInImageAdapter().inspect(request, transport=SizedImageTransport(size), rate_control=QuietRate())


def _identity() -> str:
    from tests.contract.test_linkedin import IDENTITY

    return IDENTITY


def test_linkedin_60_mb_image_is_selectable_at_the_local_cap(tmp_path: Path) -> None:
    option = _linkedin_image(tmp_path, 60_000_000, LOCAL_CAP).options[0]
    assert option.availability is Availability.SELECTABLE
    assert option.unavailable_reason is None


def test_linkedin_60_mb_image_is_excluded_at_the_hosted_cap_with_the_same_text(tmp_path: Path) -> None:
    option = _linkedin_image(tmp_path, 60_000_000, HOSTED_CAP).options[0]
    assert option.availability is Availability.EXCLUDED
    assert option.unavailable_reason == "File exceeds the 50000000-byte delivery limit"


def test_linkedin_reason_is_formatted_from_the_request_limit(tmp_path: Path) -> None:
    option = _linkedin_image(tmp_path, 3_000, 2_000).options[0]
    assert option.unavailable_reason == "File exceeds the 2000-byte delivery limit"


def _youtube_info(audio_bytes: int) -> dict:
    info = json.loads((ROOT / "tests/fixtures/ytdlp/youtube-video.json").read_text())
    for row in info["formats"]:
        if row["format_id"] == "140":
            row["filesize"] = audio_bytes
    return info


@pytest.mark.parametrize(("limit", "selectable"), [(LOCAL_CAP, True), (HOSTED_CAP, False)])
def test_ytdlp_300_mb_option_follows_the_request_limit(tmp_path: Path, monkeypatch, limit: int, selectable: bool) -> None:
    import yt_dlp

    from openmedia.sources.ytdlp import YtDlpAdapter

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", lambda self, url, download: _youtube_info(300_000_000))
    request = InspectInput(source_url="https://www.youtube.com/watch?v=fixtureYT01",
        request_id="0123456789abcdef0123456789abcdef", work_directory=tmp_path, deadline=100,
        output_limit=limit)
    result = YtDlpAdapter().inspect(request, transport=SimpleNamespace(), rate_control=QuietRate())
    audio = next(o for o in result.options if o.source_format_id == "140")
    assert (audio.availability is Availability.SELECTABLE) is selectable
    assert audio.media_type is MediaType.AUDIO


def test_worker_inspect_message_requires_the_limit() -> None:
    source = (ROOT / "src/openmedia/workers.py").read_text()
    assert 'message.get("output_limit"' not in source


def test_no_literal_hosted_cap_in_src_outside_config() -> None:
    offenders = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "src").rglob("*.py")
        if path.name != "config.py" and re.search(r"50_000_000|50000000", path.read_text())
    ]
    assert offenders == []
