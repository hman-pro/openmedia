"""Feature 009: SoundCloud segmented downloads through the real adapter and guarded transport.

Only the socket layer (`GuardedHTTPTransport._open`) is scripted. The HLS track is a real
fragmented-MP4 AAC encode, so signature and ffprobe validation run on genuine joined pieces.
"""

from __future__ import annotations

import io
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from openmedia.models import FormatOption, MediaKind, MediaMetadata
from openmedia.network import GuardedHTTPTransport, ResponseTooLarge
from openmedia.sources import DownloadInput, ErrorCategory, InspectResult, SourceAdapterError, SourceRouter
from openmedia.sources.ytdlp import YtDlpAdapter

from tests.integration.test_merge import tool

RATE = SimpleNamespace(acquire=lambda *args, **kwargs: None)
BASE = "https://playback.example.invalid/track/aac_160k/"
TRACK = MediaMetadata("soundcloud", "https://soundcloud.com/example-artist/example-track",
    "example-artist/example-track", media_kind=MediaKind.AUDIO)


class Served:
    """Answer each URL from a table; a list value is replayed one status per request."""

    def __init__(self, monkeypatch, table: dict[str, object]) -> None:
        self.transport = GuardedHTTPTransport()
        self.table = table
        self.urls: list[str] = []
        self.error_bodies_read = 0
        monkeypatch.setattr(self.transport, "_open", self.open)

    def open(self, url, **kwargs):
        self.urls.append(url)
        entry = self.table.get(url, (404, b""))
        if isinstance(entry, list):
            entry = entry.pop(0)
        status, body = entry
        stream = io.BytesIO(body)

        def read(size=-1):
            if status >= 300:
                self.error_bodies_read += 1
            return stream.read(size)

        response = SimpleNamespace(status=status, read=read,
            getheader=lambda name: str(len(body)) if name.lower() == "content-length" else None,
            getheaders=lambda: [("Content-Length", str(len(body)))])
        return SimpleNamespace(close=lambda: None), response, url


def build_hls(root: Path) -> tuple[str, list[tuple[str, bytes]]]:
    """A 3-second AAC track as a VOD fMP4 playlist with relative URIs, like SoundCloud's shape."""
    subprocess.run([tool("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:a", "aac", "-b:a", "64k", "-f", "hls", "-hls_segment_type", "fmp4", "-hls_time", "1",
        "-hls_playlist_type", "vod", "-hls_fmp4_init_filename", "init.mp4", str(root / "playlist.m3u8")], check=True)
    playlist = (root / "playlist.m3u8").read_text()
    names = ["init.mp4"] + [line for line in playlist.splitlines() if line and not line.startswith("#")]
    return playlist, [(BASE + name, (root / name).read_bytes()) for name in names]


def hls_option(playlist_url: str = BASE + "playlist.m3u8") -> FormatOption:
    return FormatOption(0, "yt_dlp", "hls_aac_160k", "audio", "m4a", "audio/mp4", bitrate=160,
        transport_ref={"url": playlist_url, "headers": {}, "vcodec": "none", "acodec": "mp4a.40.2", "protocol": "hls"})


def download_input(work: Path, option: FormatOption, output_limit: int = 1_000_000) -> DownloadInput:
    return DownloadInput("a" * 32, TRACK, option, work, time.monotonic() + 30, output_limit, 4_000_000)


@pytest.fixture
def hls(tmp_path):
    source = tmp_path / "source"; source.mkdir()
    work = tmp_path / "work"; work.mkdir()
    playlist, pieces = build_hls(source)
    return SimpleNamespace(work=work, playlist=playlist, pieces=pieces, joined=b"".join(body for _, body in pieces))


def test_hls_track_is_the_exact_join_of_its_pieces_and_validates(hls, monkeypatch):
    served = Served(monkeypatch, {BASE + "playlist.m3u8": (200, hls.playlist.encode()), **{u: (200, b) for u, b in hls.pieces}})
    result = SourceRouter(ytdlp=YtDlpAdapter()).download(download_input(hls.work, hls_option()),
        transport=served.transport, rate_control=RATE)
    assert result.path.read_bytes() == hls.joined and result.actual_bytes == len(hls.joined)
    assert result.extension == "m4a" and result.media_type == "audio"
    assert result.duration_seconds == pytest.approx(3, abs=0.2)
    assert served.urls == [BASE + "playlist.m3u8"] + [url for url, _ in hls.pieces]
    assert sorted(path.name for path in hls.work.iterdir()) == ["selected.m4a"]


@pytest.mark.parametrize("expired_at", ["playlist", "piece"])
def test_expiry_refreshes_once_and_restarts_from_the_first_piece(hls, monkeypatch, expired_at):
    new_base = "https://playback.example.invalid/fresh/"
    table: dict[str, object] = {BASE + "playlist.m3u8": (200, hls.playlist.encode()), **{u: (200, b) for u, b in hls.pieces}}
    third = hls.pieces[2][0]
    if expired_at == "playlist":
        table[BASE + "playlist.m3u8"] = (403, b"<html>expired</html>")
    else:
        table[third] = (410, b"<html>expired</html>")
    fresh_playlist = hls.playlist  # relative URIs resolve against the fresh playlist URL
    table[new_base + "playlist.m3u8"] = (200, fresh_playlist.encode())
    table.update({url.replace(BASE, new_base): (200, body) for url, body in hls.pieces})
    served = Served(monkeypatch, table)
    adapter = YtDlpAdapter()
    inspections: list[bool] = []

    def inspect(*args, **kwargs):
        inspections.append(True)
        return InspectResult(TRACK, (hls_option(new_base + "playlist.m3u8"),))

    monkeypatch.setattr(adapter, "inspect", inspect)
    result = SourceRouter(ytdlp=adapter).download(download_input(hls.work, hls_option()),
        transport=served.transport, rate_control=RATE)
    assert inspections == [True]
    assert result.path.read_bytes() == hls.joined
    restart = served.urls.index(new_base + "playlist.m3u8")
    assert served.urls[restart + 1:] == [url.replace(BASE, new_base) for url, _ in hls.pieces]
    # A media piece's error body is never read; the playlist is a bounded metadata fetch whose
    # error body is read into memory and discarded, like every other metadata request.
    assert served.error_bodies_read == 0 or expired_at == "playlist"


@pytest.mark.parametrize(("status", "category"), [(429, ErrorCategory.RATE_LIMITED), (404, ErrorCategory.UNAVAILABLE)])
def test_playlist_failures_are_terminal_and_leave_nothing(hls, monkeypatch, status, category):
    served = Served(monkeypatch, {BASE + "playlist.m3u8": (status, b"<html>no</html>")})
    with pytest.raises(SourceAdapterError) as caught:
        SourceRouter(ytdlp=YtDlpAdapter()).download(download_input(hls.work, hls_option()),
            transport=served.transport, rate_control=RATE)
    assert caught.value.category is category
    assert served.urls == [BASE + "playlist.m3u8"] and list(hls.work.iterdir()) == []


def test_an_encrypted_playlist_is_refused_before_any_piece(hls, monkeypatch):
    locked = hls.playlist.replace("#EXT-X-MAP", '#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\n#EXT-X-MAP', 1)
    served = Served(monkeypatch, {BASE + "playlist.m3u8": (200, locked.encode())})
    with pytest.raises(SourceAdapterError) as caught:
        SourceRouter(ytdlp=YtDlpAdapter()).download(download_input(hls.work, hls_option()),
            transport=served.transport, rate_control=RATE)
    assert caught.value.category is ErrorCategory.FORMAT_UNAVAILABLE
    assert served.urls == [BASE + "playlist.m3u8"] and list(hls.work.iterdir()) == []


def test_the_output_limit_applies_to_the_joined_total(hls, monkeypatch):
    served = Served(monkeypatch, {BASE + "playlist.m3u8": (200, hls.playlist.encode()), **{u: (200, b) for u, b in hls.pieces}})
    with pytest.raises(ResponseTooLarge):
        SourceRouter(ytdlp=YtDlpAdapter()).download(download_input(hls.work, hls_option(), output_limit=len(hls.joined) - 1),
            transport=served.transport, rate_control=RATE)
    assert list(hls.work.iterdir()) == []


@pytest.mark.parametrize("id3", [True, False], ids=["id3-tag", "bare-frames"])
def test_progressive_mp3_uses_the_single_file_path_and_its_signature(tmp_path, monkeypatch, id3):
    source = tmp_path / "track.mp3"
    subprocess.run([tool("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
        "-c:a", "libmp3lame", *([] if id3 else ["-id3v2_version", "0", "-write_xing", "0"]), str(source)], check=True)
    body = source.read_bytes()
    assert body.startswith(b"ID3") is id3
    work = tmp_path / "work"; work.mkdir()
    url = "https://media.example.invalid/track.mp3"
    served = Served(monkeypatch, {url: (200, body)})
    option = FormatOption(0, "yt_dlp", "http_mp3_0_0", "audio", "mp3", "audio/mpeg", bitrate=128,
        transport_ref={"url": url, "headers": {}, "vcodec": "none", "acodec": "mp3"})
    result = SourceRouter(ytdlp=YtDlpAdapter()).download(download_input(work, option),
        transport=served.transport, rate_control=RATE)
    assert result.path.read_bytes() == body and result.extension == "mp3"
    assert served.urls == [url]


def test_a_non_mp3_body_offered_as_mp3_is_removed(tmp_path, monkeypatch):
    work = tmp_path / "work"; work.mkdir()
    url = "https://media.example.invalid/track.mp3"
    served = Served(monkeypatch, {url: (200, b"<html>not audio</html>")})
    option = FormatOption(0, "yt_dlp", "http_mp3_0_0", "audio", "mp3", "audio/mpeg",
        transport_ref={"url": url, "headers": {}, "vcodec": "none", "acodec": "mp3"})
    with pytest.raises(SourceAdapterError) as caught:
        SourceRouter(ytdlp=YtDlpAdapter()).download(download_input(work, option), transport=served.transport, rate_control=RATE)
    # The same classification as every other native file whose signature is wrong.
    assert caught.value.category is ErrorCategory.INVALID_SOURCE_RESPONSE
    assert list(work.iterdir()) == []
