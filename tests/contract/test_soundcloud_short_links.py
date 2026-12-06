"""Feature 009: `on.soundcloud.com` share links (contracts/soundcloud-source "Short-link resolution")."""

from __future__ import annotations

import time

import pytest

from openmedia.sources import ErrorCategory, SourceAdapterError
from tests.contract.test_linkedin import ShortLinkRate, ShortLinkTransport

SHORT = "https://on.soundcloud.com/9TqpUbrnArHjKNAq6"
TRACK = "https://soundcloud.com/excision/robokitty"
APP_SHARE = TRACK + "?utm_source=mobi&utm_campaign=social_sharing&si=778182af1ad34db1af5cdd0f55235afc"


def resolve(*, status: int = 302, location: str | None = None, raises: BaseException | None = None):
    from openmedia.sources.shortlinks import resolve_short_link

    log: list[str] = []
    transport = ShortLinkTransport(log, status=status, location=location, raises=raises)
    rate = ShortLinkRate(log)
    deadline = time.monotonic() + 60
    try:
        outcome = resolve_short_link(SHORT, platform="soundcloud", transport=transport, rate_control=rate, deadline=deadline)
    except SourceAdapterError as error:
        outcome = error
    assert log == ["acquire", "head"]
    assert rate.acquired == [("soundcloud", "metadata", deadline)]
    assert transport.heads[0][0] == SHORT and transport.heads[0][1].get("follow_redirects") is False
    return outcome


@pytest.mark.parametrize("location", [APP_SHARE, "https://m.soundcloud.com/excision/robokitty?si=x",
    "https://www.soundcloud.com/excision/robokitty/"])
def test_an_app_share_link_resolves_to_the_track_without_tracking(location) -> None:
    outcome = resolve(location=location)
    assert isinstance(outcome, str) and "?" not in outcome
    assert outcome.rstrip("/").endswith("/excision/robokitty")


def test_a_secret_track_keeps_its_token() -> None:
    assert resolve(location="https://soundcloud.com/a/b/s-AbCdE?si=1") == "https://soundcloud.com/a/b/s-AbCdE"


@pytest.mark.parametrize(
    ("status", "location", "category", "detail"),
    [
        (404, None, ErrorCategory.SHORT_LINK_UNRESOLVED, "not_found"),
        (200, None, ErrorCategory.SHORT_LINK_UNRESOLVED, "no_redirect"),
        (302, None, ErrorCategory.SHORT_LINK_UNRESOLVED, "no_redirect"),
        (302, "https://on.soundcloud.com/other", ErrorCategory.SHORT_LINK_UNRESOLVED, "too_many_redirects"),
        (302, "/other", ErrorCategory.SHORT_LINK_UNRESOLVED, "too_many_redirects"),
        (302, "https://example.com/excision/robokitty", ErrorCategory.SHORT_LINK_NOT_POST, "outside_soundcloud"),
        (302, "http://soundcloud.com/excision/robokitty", ErrorCategory.SHORT_LINK_NOT_POST, "outside_soundcloud"),
        (302, "https://api.soundcloud.com/tracks/1", ErrorCategory.SHORT_LINK_NOT_POST, "outside_soundcloud"),
        (302, "https://soundcloud.com:8443/excision/robokitty", ErrorCategory.SHORT_LINK_NOT_POST, "outside_soundcloud"),
        (302, "https://user@soundcloud.com/excision/robokitty", ErrorCategory.SHORT_LINK_NOT_POST, "outside_soundcloud"),
        (302, "https://www.linkedin.com/posts/x-share-7508424761698410497-2cX9/", ErrorCategory.SHORT_LINK_NOT_POST, "outside_soundcloud"),
        (302, "https://soundcloud.com/discover", ErrorCategory.SHORT_LINK_NOT_POST, "not_a_track"),
        (302, "https://soundcloud.com/a/b/comments", ErrorCategory.SHORT_LINK_NOT_POST, "not_a_track"),
    ],
)
def test_failure_outcomes(status, location, category, detail) -> None:
    outcome = resolve(status=status, location=location)
    assert isinstance(outcome, SourceAdapterError), outcome
    assert (outcome.category, outcome.detail, outcome.stage) == (category, detail, "inspection")


@pytest.mark.parametrize("location", ["https://soundcloud.com/excision/sets/an-ep?si=1", "https://soundcloud.com/excision"])
def test_a_short_link_to_a_collection_gets_the_collection_refusal(location) -> None:
    outcome = resolve(location=location)
    assert isinstance(outcome, SourceAdapterError)
    assert outcome.category is ErrorCategory.UNSUPPORTED_COLLECTION and outcome.stage == "inspection"


def test_connection_failures_and_timeouts() -> None:
    assert resolve(raises=ConnectionResetError()).detail == "unreachable"
    assert resolve(raises=TimeoutError()).detail == "timed_out"


def test_linkedin_rules_never_accept_soundcloud_and_vice_versa() -> None:
    from openmedia.sources.shortlinks import resolve_short_link
    log: list[str] = []
    transport = ShortLinkTransport(log, status=301, location=TRACK)
    with pytest.raises(SourceAdapterError) as caught:
        resolve_short_link("https://lnkd.in/p/abc", platform="linkedin", transport=transport,
            rate_control=ShortLinkRate(log), deadline=time.monotonic() + 60)
    assert caught.value.detail == "outside_linkedin"


def test_the_router_resolves_then_inspects_the_track(tmp_path) -> None:
    from openmedia.models import FormatOption, MediaMetadata
    from openmedia.sources import InspectInput, InspectResult, SourceRouter

    class Stub:
        def __init__(self):
            self.urls: list[str] = []

        def inspect(self, request, **kwargs):
            self.urls.append(request.source_url)
            metadata = MediaMetadata("soundcloud", TRACK, "excision/robokitty", media_kind="audio")
            return InspectResult(metadata, (FormatOption(0, "yt_dlp", "hls_aac_160k", "audio", "m4a", "audio/mp4"),))

    stub = Stub()
    log: list[str] = []
    transport = ShortLinkTransport(log, status=302, location=APP_SHARE)
    router = SourceRouter(ytdlp=stub, instagram=object(), linkedin=object())
    result = router.inspect(InspectInput(source_url=SHORT, request_id="a" * 32, work_directory=tmp_path,
        deadline=time.monotonic() + 30), transport=transport, rate_control=ShortLinkRate(log))
    assert stub.urls == [TRACK] and result.metadata.media_id == "excision/robokitty"
