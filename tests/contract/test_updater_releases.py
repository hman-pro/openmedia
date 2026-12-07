"""Anonymous release discovery and asset download (FR-001–FR-003, research R9)."""
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/updater"))
from openmedia_updater import releases  # noqa: E402
from openmedia_updater.versions import Version  # noqa: E402


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self._url = url

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def entry(tag, **changes):
    value = {"tag_name": tag, "name": tag + " preview", "draft": False, "immutable": True}
    value.update(changes)
    return value


def test_accepted_releases_are_finished_immutable_image_releases_newest_first():
    listing = [entry("v0.1.0-preview.9"), entry("v0.1.0-preview.10"), entry("sources-v0.1.0-preview.10"),
               entry("v0.1.0-preview.11", name="v0.1.0-preview.11 — incomplete preview"),
               entry("v0.1.0-preview.12", draft=True), entry("v0.1.0-preview.13", immutable=False),
               entry("v0.2.0", name="v0.2.0"), "garbage", entry("latest")]
    assert [r.tag for r in releases.accepted(listing)] == ["v0.2.0", "v0.1.0-preview.10", "v0.1.0-preview.9"]


def test_newest_candidate_skips_excluded_and_never_goes_back():
    listing = [entry("v0.1.0-preview.9"), entry("v0.1.0-preview.10"), entry("v0.1.0-preview.11")]
    running = Version.parse("v0.1.0-preview.9")
    assert releases.newest_candidate(listing, running, set()).tag == "v0.1.0-preview.11"
    assert releases.newest_candidate(listing, running, {"v0.1.0-preview.11"}).tag == "v0.1.0-preview.10"
    assert releases.newest_candidate(listing, running, {"v0.1.0-preview.11", "v0.1.0-preview.10"}) is None
    assert releases.newest_candidate(listing, Version.parse("v0.1.0-preview.11"), set()) is None


def manifest(tag="v0.1.0-preview.10", **changes):
    value = {"version": tag, "source_revision": "a" * 40, "index_digest": "sha256:" + "b" * 64,
             "artifacts": [{"name": n, "size": 4} for n in releases.IMAGE_RELEASE_ASSETS + releases.SOURCE_RELEASE_ASSETS]}
    value.update(changes)
    return json.dumps(value).encode()


def test_fetch_downloads_only_the_image_evidence_with_manifest_sizes(tmp_path):
    seen = []

    def opener(request, timeout):
        url = request.full_url
        seen.append((url, timeout))
        if url.endswith("release-manifest.json"):
            return Response(manifest(), url)
        return Response(b"data", "https://release-assets.githubusercontent.com/x")
    result = releases.fetch(releases.Http(opener), "v0.1.0-preview.10", tmp_path)
    assert result.image == "ghcr.io/hman-pro/openmedia@sha256:" + "b" * 64
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == sorted(["release-manifest.json", *releases.UNLISTED, *releases.IMAGE_RELEASE_ASSETS,
                            *releases.SOURCE_RELEASE_ASSETS])
    assert not any("sources-0" in url or "notices" in url for url, _ in seen)
    assert any("/download/sources-v0.1.0-preview.10/source-manifest.json" in url for url, _ in seen)
    assert all(timeout == 60 for _, timeout in seen)


def test_an_asset_larger_than_the_manifest_says_is_refused(tmp_path):
    def opener(request, timeout):
        url = request.full_url
        return Response(manifest() if url.endswith("release-manifest.json") else b"toolong", url)
    with pytest.raises(releases.ReleaseRejected, match="larger"):
        releases.fetch(releases.Http(opener), "v0.1.0-preview.10", tmp_path)


@pytest.mark.parametrize("changes,reason", [
    ({"version": "v0.1.0-preview.11"}, "another version"),
    ({"index_digest": "sha256:xyz"}, "digest"),
    ({"source_revision": "short"}, "revision"),
    ({"artifacts": [{"name": "release-index.json", "size": 4}]}, "lacks"),
])
def test_a_manifest_that_does_not_fit_is_a_rejection(tmp_path, changes, reason):
    def opener(request, timeout):
        url = request.full_url
        return Response(manifest(**changes) if url.endswith("release-manifest.json") else b"data", url)
    with pytest.raises(releases.ReleaseRejected, match=reason):
        releases.fetch(releases.Http(opener), "v0.1.0-preview.10", tmp_path)


def test_network_and_server_errors_are_transient_and_404_is_a_rejection():
    def failing(error):
        def opener(request, timeout):
            raise error
        return releases.Http(opener)
    with pytest.raises(releases.FetchError):
        failing(urllib.error.URLError("down")).get(releases.LISTING, 10)
    with pytest.raises(releases.FetchError):
        failing(urllib.error.HTTPError(releases.LISTING, 503, "x", {}, None)).get(releases.LISTING, 10)
    with pytest.raises(releases.ReleaseRejected):
        failing(urllib.error.HTTPError(releases.LISTING, 404, "x", {}, None)).get(releases.LISTING, 10)
    with pytest.raises(releases.FetchError):
        failing(urllib.error.HTTPError(releases.LISTING, 404, "x", {}, None)).listing()


def test_redirects_outside_the_allowed_hosts_are_refused():
    handler = releases._RestrictedRedirect()
    request = releases.urllib.request.Request("https://github.com/x")
    with pytest.raises(urllib.error.HTTPError):
        handler.redirect_request(request, None, 302, "Found", {}, "https://evil.example/x")
    with pytest.raises(urllib.error.HTTPError):
        handler.redirect_request(request, None, 302, "Found", {}, "http://release-assets.githubusercontent.com/x")
    assert handler.redirect_request(request, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/x")
    http = releases.Http(lambda request, timeout: Response(b"x", "https://evil.example/"))
    with pytest.raises(releases.FetchError):
        http.get(releases.LISTING, 10)
    with pytest.raises(ValueError):
        http.get("https://evil.example/", 10)


def test_reachability_counts_any_http_answer():
    def answer(error):
        def opener(request, timeout):
            if error:
                raise error
            return Response(b"", request.full_url)
        return releases.Http(opener)
    assert answer(None).reachable(releases.TUF_CDN)
    assert answer(urllib.error.HTTPError(releases.TUF_CDN, 403, "x", {}, None)).reachable(releases.TUF_CDN)
    assert not answer(urllib.error.URLError("down")).reachable(releases.TUF_CDN)
