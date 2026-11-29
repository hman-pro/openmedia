from __future__ import annotations

import json
from pathlib import Path

import pytest

from openmedia.sources import ErrorCategory, SourceAdapterError
from openmedia.sources import InspectInput, TransportResponse
from openmedia.sources.instagram import InstagramImageAdapter, detect_image_format, normalize_post


FIXTURES = Path(__file__).parents[1] / "fixtures" / "instagram"


def load(name: str):
    return json.loads((FIXTURES / name).read_text())


def test_graph_image_produces_one_native_option_without_fetching_primary_bytes() -> None:
    post = load("instagram-image-single-post.json")
    result = normalize_post(post, content_type="image/jpeg", content_length=1234)
    assert result.metadata.media_id == "gbStjFIaB4"
    assert result.metadata.media_kind == "image"
    assert result.metadata.thumbnail_url != result.options[0].transport_ref["url"]
    assert result.options[0].extension == "jpg"
    assert result.options[0].size_bytes == 1234


def test_missing_optional_metadata_is_not_invented() -> None:
    post = load("instagram-image-single-post.json")
    post["caption"] = None
    post["owner_username"] = None
    result = normalize_post(post, content_type="image/webp", content_length=None)
    assert result.metadata.title_or_caption is None
    assert result.metadata.creator is None
    assert result.options[0].extension == "webp"
    assert result.options[0].size_bytes is None


def test_recorded_sidecars_are_rejected_before_first_image_can_be_selected() -> None:
    for post in load("instagram-image-sidecars.json"):
        with pytest.raises(SourceAdapterError) as caught:
            normalize_post(post, content_type="image/jpeg", content_length=100)
        assert caught.value.category is ErrorCategory.UNSUPPORTED_COLLECTION


@pytest.mark.parametrize(
    ("content_type", "body", "expected"),
    [
        ("image/jpeg", b"\xff\xd8\xff\xe0payload", ("jpg", "image/jpeg")),
        ("image/webp", b"RIFF\x04\x00\x00\x00WEBPpayload", ("webp", "image/webp")),
    ],
)
def test_download_format_requires_matching_header_and_signature(content_type, body, expected) -> None:
    assert detect_image_format(content_type, body) == expected


def test_mismatched_header_and_signature_is_rejected() -> None:
    with pytest.raises(SourceAdapterError) as caught:
        detect_image_format("image/jpeg", b"RIFF\x04\x00\x00\x00WEBPpayload")
    assert caught.value.category is ErrorCategory.INVALID_SOURCE_RESPONSE


def test_adapter_uses_parent_rate_control_and_headers_only_probe(tmp_path: Path) -> None:
    events: list[object] = []

    class Transport:
        def head(self, url, **kwargs):
            events.append(("head", url))
            return TransportResponse(url, 200, {"content-type": "image/jpeg", "content-length": "12"}, b"")

        def fetch(self, *args, **kwargs):
            raise AssertionError("inspection must not fetch primary image bytes")

        def download(self, *args, **kwargs):
            raise AssertionError("inspection must not download primary image bytes")

    class Rate:
        def acquire(self, platform, request_class, *, deadline):
            events.append(("rate", platform, request_class))
            return 0

        def limited(self, *args, **kwargs):
            events.append("limited")

    adapter = InstagramImageAdapter(post_loader=lambda _shortcode: load("instagram-image-single-post.json"))
    result = adapter.inspect(
        InspectInput(
            source_url="https://www.instagram.com/p/gbStjFIaB4/",
            request_id="0123456789abcdef0123456789abcdef",
            work_directory=tmp_path,
            deadline=100,
        ),
        transport=Transport(),
        rate_control=Rate(),
    )
    assert result.options[0].size_bytes == 12
    assert events[0] == ("rate", "instagram", "metadata")
    assert events[1][0] == "head"


# --- yt-dlp route (preview.9): Instaloader's anonymous query gets 401 from Instagram -----------

from openmedia.sources.instagram import ytdlp_info_to_post  # noqa: E402


def test_ytdlp_image_info_becomes_one_graph_image_with_the_original_candidate() -> None:
    info = load("instagram-image-ytdlp-info.json")
    post = ytdlp_info_to_post(info)
    result = normalize_post(post, content_type="image/jpeg", content_length=561_677)
    assert result.metadata.media_id == "gbStjFIaB4"
    assert result.metadata.media_kind == "image"
    assert result.metadata.title_or_caption == "Sanitized caption"
    assert result.metadata.creator == "example_creator"
    # The last candidate is the uncropped original; every other one is resized or cropped.
    assert result.options[0].transport_ref["url"] == info["thumbnails"][-1]["url"]
    assert result.metadata.thumbnail_url is None


def test_ytdlp_carousel_is_a_collection_and_no_image_is_picked() -> None:
    info = load("instagram-image-ytdlp-info.json")
    carousel = {**info, "_type": "playlist", "entries": [dict(info), dict(info)]}
    with pytest.raises(SourceAdapterError) as caught:
        normalize_post(ytdlp_info_to_post(carousel), content_type="image/jpeg", content_length=1)
    assert caught.value.category is ErrorCategory.UNSUPPORTED_COLLECTION


def test_ytdlp_post_with_video_formats_is_left_to_the_video_route() -> None:
    info = {**load("instagram-image-ytdlp-info.json"), "formats": [{"format_id": "1", "url": "https://x.invalid/v"}]}
    with pytest.raises(SourceAdapterError) as caught:
        normalize_post(ytdlp_info_to_post(info), content_type="image/jpeg", content_length=1)
    assert caught.value.category is ErrorCategory.INVALID_SOURCE_RESPONSE


def test_ytdlp_image_without_candidates_is_an_invalid_response() -> None:
    info = {**load("instagram-image-ytdlp-info.json"), "thumbnails": [], "thumbnail": None}
    with pytest.raises(SourceAdapterError) as caught:
        normalize_post(ytdlp_info_to_post(info), content_type="image/jpeg", content_length=1)
    assert caught.value.category is ErrorCategory.INVALID_SOURCE_RESPONSE


def _probe_transport():
    class Transport:
        def head(self, url, **kwargs):
            return TransportResponse(url, 200, {"content-type": "image/jpeg", "content-length": "12"}, b"")
    return Transport()


class _Rate:
    def acquire(self, platform, request_class, *, deadline):
        return 0

    def limited(self, *args, **kwargs):
        pass


def _inspect(adapter, tmp_path):
    return adapter.inspect(
        InspectInput(source_url="https://www.instagram.com/p/gbStjFIaB4/", request_id="0" * 32,
            work_directory=tmp_path, deadline=100),
        transport=_probe_transport(), rate_control=_Rate())


def test_adapter_reads_the_post_through_ytdlp_first(tmp_path: Path, monkeypatch) -> None:
    calls: list[str] = []
    adapter = InstagramImageAdapter()
    monkeypatch.setattr(adapter, "_load_ytdlp", lambda *a: calls.append("yt-dlp") or ytdlp_info_to_post(load("instagram-image-ytdlp-info.json")))
    monkeypatch.setattr(adapter, "_load_instaloader", lambda *a: calls.append("instaloader") or load("instagram-image-single-post.json"))
    result = _inspect(adapter, tmp_path)
    assert calls == ["yt-dlp"]
    assert result.metadata.media_id == "gbStjFIaB4"


def test_adapter_falls_back_to_instaloader_only_when_ytdlp_is_unavailable(tmp_path: Path, monkeypatch) -> None:
    calls: list[str] = []

    def unavailable(*_args):
        calls.append("yt-dlp")
        raise SourceAdapterError(ErrorCategory.UNAVAILABLE, stage="inspection")

    adapter = InstagramImageAdapter()
    monkeypatch.setattr(adapter, "_load_ytdlp", unavailable)
    monkeypatch.setattr(adapter, "_load_instaloader", lambda *a: calls.append("instaloader") or load("instagram-image-single-post.json"))
    assert _inspect(adapter, tmp_path).metadata.media_id == "gbStjFIaB4"
    assert calls == ["yt-dlp", "instaloader"]


@pytest.mark.parametrize("category", [ErrorCategory.RATE_LIMITED, ErrorCategory.TIMEOUT])
def test_adapter_does_not_retry_through_instaloader_after_a_definite_ytdlp_answer(tmp_path: Path, monkeypatch, category) -> None:
    def definite(*_args):
        raise SourceAdapterError(category, stage="inspection")

    adapter = InstagramImageAdapter()
    monkeypatch.setattr(adapter, "_load_ytdlp", definite)
    monkeypatch.setattr(adapter, "_load_instaloader", lambda *a: pytest.fail("Instaloader must not run"))
    with pytest.raises(SourceAdapterError) as caught:
        _inspect(adapter, tmp_path)
    assert caught.value.category is category
