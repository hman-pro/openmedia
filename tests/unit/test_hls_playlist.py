"""Feature 009: strict HLS media-playlist parsing (data-model "HlsMediaPlaylist")."""

from __future__ import annotations

import pytest

from openmedia.sources import ErrorCategory, SourceAdapterError
from openmedia.sources.hls import MAX_SEGMENTS, parse_media_playlist

BASE = "https://playback.example.invalid/track/aac_160k/playlist.m3u8?expires=1&Signature=x"
FMP4 = """#EXTM3U
#EXT-X-VERSION:7
#EXT-X-TARGETDURATION:10
#EXT-X-MEDIA-SEQUENCE:0
#EXT-X-PLAYLIST-TYPE:VOD
#EXT-X-MAP:URI="https://playback.example.invalid/track/aac_160k/init.mp4?expires=1"
#EXTINF:9.98,
https://playback.example.invalid/track/aac_160k/segment-0.m4s?expires=1
#EXTINF:9.98,
segment-1.m4s?expires=1
#EXT-X-ENDLIST
"""


def test_parses_an_fmp4_playlist_with_init_and_relative_segments() -> None:
    playlist = parse_media_playlist(FMP4, BASE)
    assert playlist.init_url == "https://playback.example.invalid/track/aac_160k/init.mp4?expires=1"
    assert playlist.segment_urls == (
        "https://playback.example.invalid/track/aac_160k/segment-0.m4s?expires=1",
        "https://playback.example.invalid/track/aac_160k/segment-1.m4s?expires=1",
    )
    assert playlist.urls == (playlist.init_url, *playlist.segment_urls)


def test_parses_an_mp3_playlist_without_a_map_and_tolerates_crlf_and_method_none() -> None:
    text = "#EXTM3U\r\n#EXT-X-KEY:METHOD=NONE\r\n#EXTINF:10,\r\n/a/0.mp3\r\n#EXTINF:5,\r\n/a/1.mp3\r\n#EXT-X-ENDLIST\r\n"
    playlist = parse_media_playlist(text, BASE)
    assert playlist.init_url is None
    assert playlist.urls == ("https://playback.example.invalid/a/0.mp3", "https://playback.example.invalid/a/1.mp3")


def _refused(text: str) -> None:
    with pytest.raises(SourceAdapterError) as caught:
        parse_media_playlist(text, BASE)
    assert caught.value.category is ErrorCategory.FORMAT_UNAVAILABLE


@pytest.mark.parametrize(
    "mutate",
    [
        lambda t: t.replace("#EXTM3U\n", ""),
        lambda t: t.replace("#EXT-X-ENDLIST\n", ""),
        lambda t: t.replace("#EXT-X-VERSION:7", "#EXT-X-STREAM-INF:BANDWIDTH=1"),
        lambda t: t.replace("#EXT-X-VERSION:7", '#EXT-X-KEY:METHOD=AES-128,URI="https://k.example.invalid/k"'),
        lambda t: t.replace("#EXT-X-VERSION:7", "#EXT-X-KEY:METHOD=SAMPLE-AES"),
        lambda t: t.replace("#EXTINF:9.98,\nsegment-1", "#EXT-X-DISCONTINUITY\n#EXTINF:9.98,\nsegment-1"),
        lambda t: t.replace("#EXTINF:9.98,\nsegment-1", "#EXT-X-BYTERANGE:100@0\n#EXTINF:9.98,\nsegment-1"),
        lambda t: t.replace("#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-PLAYLIST-TYPE:VOD\n#EXT-X-MAP:URI=\"init2.mp4\""),
        lambda t: t.replace("#EXTINF:9.98,\nsegment-1", "#EXT-X-MAP:URI=\"late.mp4\"\n#EXTINF:9.98,\nsegment-1"),
        lambda t: t.replace('#EXT-X-MAP:URI="https', '#EXT-X-MAP:BYTERANGE="10@0",URI="https'),
        lambda t: t.replace("#EXT-X-MAP:URI=", "#EXT-X-MAP:NOURI="),
        lambda t: t.replace("segment-1.m4s", "http://insecure.example.invalid/segment-1.m4s"),
        lambda t: t.replace("segment-1.m4s", "segment-1.m4s" + "x" * 4100),
        lambda t: t.replace("segment-1.m4s?expires=1", "https://user:pw@playback.example.invalid/s.m4s"),
        lambda t: "#EXTM3U\n#EXT-X-ENDLIST\n",
        lambda t: t.replace("#EXT-X-VERSION:7", "#EXT-X-KEY:METHOD=AES-128,METHOD=NONE"),
        lambda t: t.replace("segment-1.m4s?expires=1", "segment-1.m4s?expires=1#frag"),
        lambda t: t.replace("segment-1.m4s?expires=1", "https://playback.example.invalid:8443/s.m4s"),
    ],
    ids=["no-extm3u", "no-endlist", "master", "aes", "sample-aes", "discontinuity", "byterange", "two-maps",
         "late-map", "map-byterange", "map-no-uri", "http-segment", "long-uri", "credentials", "no-segments",
         "repeated-attribute", "fragment", "other-port"],
)
def test_refuses_playlists_outside_the_rule(mutate) -> None:
    _refused(mutate(FMP4))


def test_refuses_more_than_the_segment_bound() -> None:
    body = "".join(f"#EXTINF:1,\ns{i}.m4s\n" for i in range(MAX_SEGMENTS + 1))
    _refused(f"#EXTM3U\n{body}#EXT-X-ENDLIST\n")
    body = "".join(f"#EXTINF:1,\ns{i}.m4s\n" for i in range(MAX_SEGMENTS))
    assert len(parse_media_playlist(f"#EXTM3U\n{body}#EXT-X-ENDLIST\n", BASE).segment_urls) == MAX_SEGMENTS


def test_accepts_an_explicit_default_https_port() -> None:
    playlist = parse_media_playlist(FMP4.replace("segment-1.m4s?expires=1", "https://playback.example.invalid:443/s.m4s"), BASE)
    assert playlist.segment_urls[-1] == "https://playback.example.invalid:443/s.m4s"
