"""Strict HLS media-playlist parsing for feature 009 (data-model "HlsMediaPlaylist").

Only the narrow shape that can be joined byte-for-byte into one native file is accepted: one
unencrypted, finished (VOD) media playlist whose pieces are an optional init section followed
by whole segments. Anything else is refused as ``format_unavailable``, never repaired.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from openmedia.sources import ErrorCategory, SourceAdapterError

MAX_SEGMENTS = 2000
MAX_URI_LENGTH = 4096
_REFUSED_TAGS = ("#EXT-X-STREAM-INF", "#EXT-X-I-FRAME-STREAM-INF", "#EXT-X-DISCONTINUITY", "#EXT-X-BYTERANGE")
_ATTRIBUTE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^",]*)')


@dataclass(frozen=True, slots=True)
class MediaPlaylist:
    init_url: str | None
    segment_urls: tuple[str, ...]

    @property
    def urls(self) -> tuple[str, ...]:
        """Every piece in delivery order: the init section first, when there is one."""
        return ((self.init_url,) if self.init_url else ()) + self.segment_urls


def _refuse() -> SourceAdapterError:
    return SourceAdapterError(ErrorCategory.FORMAT_UNAVAILABLE, stage="download")


def _attributes(value: str) -> dict[str, str]:
    pairs = _ATTRIBUTE.findall(value)
    attributes = {key: raw.strip('"') for key, raw in pairs}
    if len(attributes) != len(pairs):  # a repeated attribute is ambiguous, e.g. two METHODs
        raise _refuse()
    return attributes


def _absolute(uri: str, base_url: str) -> str:
    if not uri or len(uri) > MAX_URI_LENGTH:
        raise _refuse()
    absolute = urljoin(base_url, uri)
    try:
        parts = urlsplit(absolute)
        port = parts.port
    except ValueError:
        raise _refuse() from None
    if parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.password is not None:
        raise _refuse()
    if port not in (None, 443) or parts.fragment:
        raise _refuse()
    if len(absolute) > MAX_URI_LENGTH:
        raise _refuse()
    return absolute


def parse_media_playlist(text: str, base_url: str) -> MediaPlaylist:
    """Return the playlist's pieces in order, or raise ``format_unavailable``."""
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines or lines[0] != "#EXTM3U":
        raise _refuse()
    init_url: str | None = None
    segments: list[str] = []
    ended = False
    for line in lines[1:]:
        if ended:
            raise _refuse()
        if line.startswith("#"):
            tag = line.split(":", 1)[0]
            if tag in _REFUSED_TAGS:
                raise _refuse()
            if tag == "#EXT-X-KEY":
                if _attributes(line.split(":", 1)[1] if ":" in line else "").get("METHOD") != "NONE":
                    raise _refuse()
            elif tag == "#EXT-X-MAP":
                attributes = _attributes(line.split(":", 1)[1] if ":" in line else "")
                if init_url is not None or segments or "BYTERANGE" in attributes or "URI" not in attributes:
                    raise _refuse()
                init_url = _absolute(attributes["URI"], base_url)
            elif tag == "#EXT-X-ENDLIST":
                ended = True
            continue
        segments.append(_absolute(line, base_url))
        if len(segments) > MAX_SEGMENTS:
            raise _refuse()
    if not ended or not segments:
        raise _refuse()
    return MediaPlaylist(init_url, tuple(segments))
