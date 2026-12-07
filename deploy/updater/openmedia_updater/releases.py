"""Anonymous release discovery and asset download (FR-001–FR-003, research R9)."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from openmedia_updater import REPOSITORY
from openmedia_updater.versions import Version

LISTING = "https://api.github.com/repos/" + REPOSITORY + "/releases?per_page=50"
DOWNLOAD = "https://github.com/" + REPOSITORY + "/releases/download/"
TUF_CDN = "https://tuf-repo-cdn.sigstore.dev/"
ALLOWED_HOSTS = frozenset({
    "api.github.com", "github.com", "release-assets.githubusercontent.com",
    "objects.githubusercontent.com", "tuf-repo-cdn.sigstore.dev",
})
TIMEOUT = 60
SMALL_LIMIT = 2_000_000
LISTING_LIMIT = 10_000_000
# Bundles are not hashed by the manifest (they sign it); cap them like other small files.
UNLISTED = ("release-manifest.sigstore.json", "provenance.sigstore.json")
IMAGE_RELEASE_ASSETS = ("release-index.json", "manifest-amd64.json", "manifest-arm64.json",
                        "sbom-amd64.spdx.json", "sbom-arm64.spdx.json")
SOURCE_RELEASE_ASSETS = ("source-manifest.json", "inventory-amd64.json", "inventory-arm64.json")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_REVISION = re.compile(r"[0-9a-f]{40}")


class FetchError(Exception):
    """A transient failure: network, timeout, server error, rate limit."""


class ReleaseRejected(Exception):
    """The release itself is unusable: missing or oversized asset, identity mismatch."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Release:
    version: Version
    tag: str


@dataclass(frozen=True)
class Manifest:
    version: str
    source_revision: str
    index_digest: str

    @property
    def image(self) -> str:
        from openmedia_updater import IMAGE
        return IMAGE + "@" + self.index_digest


class _RestrictedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        parts = urlsplit(newurl)
        if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
            raise urllib.error.HTTPError(req.full_url, 599, "redirect outside allowed hosts", headers, None)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_opener() -> Callable[..., Any]:
    opener = urllib.request.build_opener(_RestrictedRedirect())
    return opener.open


class Http:
    def __init__(self, opener: Callable[..., Any] | None = None) -> None:
        self._open = opener or default_opener()

    def get(self, url: str, limit: int, *, accept: str = "application/octet-stream") -> bytes:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
            raise ValueError("refusing a URL outside the allowed hosts")
        request = urllib.request.Request(url, headers={"User-Agent": "openmedia-updater", "Accept": accept})
        try:
            with self._open(request, timeout=TIMEOUT) as response:
                final = urlsplit(response.geturl())
                if final.scheme != "https" or final.hostname not in ALLOWED_HOSTS:
                    raise FetchError("redirected outside allowed hosts")
                data = response.read(limit + 1)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise ReleaseRejected("missing asset") from None
            raise FetchError("http") from None
        except FetchError:
            raise
        except Exception:
            raise FetchError("network") from None
        if len(data) > limit:
            raise ReleaseRejected("asset larger than expected")
        return data

    def reachable(self, url: str) -> bool:
        """Any HTTP answer counts as reachable; only a network failure does not."""
        try:
            self.get(url, 4096, accept="*/*")
        except FetchError as exc:
            return str(exc) == "http"
        except ReleaseRejected:
            return True
        return True

    def listing(self) -> list[dict[str, Any]]:
        try:
            data = self.get(LISTING, LISTING_LIMIT, accept="application/vnd.github+json")
        except ReleaseRejected:
            raise FetchError("listing") from None
        try:
            value = json.loads(data)
        except ValueError:
            raise FetchError("listing") from None
        if not isinstance(value, list):
            raise FetchError("listing")
        return value


def accepted(listing: Iterable[dict[str, Any]]) -> list[Release]:
    """Published, immutable image releases whose distribution finished (FR-002), newest first."""
    result = []
    for item in listing:
        if not isinstance(item, dict):
            continue
        tag = item.get("tag_name")
        version = Version.parse(tag)
        if version is None or item.get("draft") is not False or item.get("immutable") is not True:
            continue
        # The accepted title set by publish.py; incomplete titles never equal these.
        if item.get("name") not in (tag + " preview", tag):
            continue
        result.append(Release(version, tag))
    return sorted(result, key=lambda r: r.version, reverse=True)


def newest_candidate(listing: Iterable[dict[str, Any]], running: Version, excluded: set[str]) -> Release | None:
    """The newest accepted release newer than ``running`` that has not failed or been rejected."""
    for release in accepted(listing):
        if not release.version > running:
            return None
        if release.tag not in excluded:
            return release
    return None


def parse_manifest(data: bytes, tag: str) -> tuple[Manifest, dict[str, dict[str, Any]]]:
    try:
        value = json.loads(data)
    except ValueError:
        raise ReleaseRejected("unreadable release manifest") from None
    if not isinstance(value, dict):
        raise ReleaseRejected("unreadable release manifest")
    if value.get("version") != tag:
        raise ReleaseRejected("manifest names another version")
    revision, digest = value.get("source_revision"), value.get("index_digest")
    if not isinstance(revision, str) or not _REVISION.fullmatch(revision):
        raise ReleaseRejected("manifest revision malformed")
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        raise ReleaseRejected("manifest digest malformed")
    artifacts = value.get("artifacts")
    if not isinstance(artifacts, list):
        raise ReleaseRejected("manifest artifacts malformed")
    by_name = {a.get("name"): a for a in artifacts if isinstance(a, dict)}
    return Manifest(tag, revision, digest), by_name


def fetch(http: Http, tag: str, directory: Path) -> Manifest:
    """Download what ``verify-image`` needs into ``directory``; sizes come from the manifest."""
    directory = Path(directory)
    raw = http.get(DOWNLOAD + tag + "/release-manifest.json", SMALL_LIMIT)
    manifest, artifacts = parse_manifest(raw, tag)
    (directory / "release-manifest.json").write_bytes(raw)
    for name in UNLISTED:
        (directory / name).write_bytes(http.get(DOWNLOAD + tag + "/" + name, SMALL_LIMIT))
    for release_tag, names in ((tag, IMAGE_RELEASE_ASSETS), ("sources-" + tag, SOURCE_RELEASE_ASSETS)):
        for name in names:
            artifact = artifacts.get(name)
            size = artifact.get("size") if artifact else None
            if type(size) is not int or size <= 0:
                raise ReleaseRejected("manifest lacks " + name)
            (directory / name).write_bytes(http.get(DOWNLOAD + release_tag + "/" + name, size))
    return manifest
