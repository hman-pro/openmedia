"""Normalization and exact-format handling for yt-dlp-backed sources.

The normalization layer is intentionally pure. It consumes the bounded inspection object
returned by the worker's yt-dlp binding and never lets an extractor expression cross the
Telegram boundary.
"""

from __future__ import annotations

import math
import mimetypes
import json
import shutil
import subprocess
import resource
from dataclasses import replace
from functools import cache
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from openmedia.models import Availability, FormatOption, MediaKind, MediaMetadata, SizeKind
from openmedia.presentation import sort_options
from openmedia.sources import (
    AUDIO_COVER_MAX_SIDE,
    DownloadInput,
    DownloadResult,
    EXPIRED_URL,
    ErrorCategory,
    GuardedTransport,
    InspectInput,
    InspectResult,
    RateController,
    SourceAdapterError,
    SourceRoute,
    codec_family,
    recognize_source_url,
)


ALLOWED_PROTOCOLS = frozenset({"https"})
YTDLP_OPTIONS: Mapping[str, Any] = {
    "skip_download": True,
    "noplaylist": True,
    "extract_flat": False,
    "ignoreconfig": True,
    "load_info_filename": None,
    "extractor_args": {"youtube": {"player_client": ["default", "android"]}},
    "quiet": True,
    "no_warnings": True,
    "proxy": "",
    "cachedir": False,
    "cookiefile": None,
    "plugin_dirs": [],
    "remote_components": set(),
    "js_runtimes": {"deno": {}},
    # Each entry is a full-match regex over extractor names: "Soundcloud" loads only the
    # single-track extractor, never SoundcloudSet/User/Playlist (009 contract).
    "allowed_extractors": ["Youtube", "LinkedIn", "Instagram", "Soundcloud"],
}

# Feature 009 (research R6/R7): SoundCloud alone may offer HLS audio and progressive MP3.
SOUNDCLOUD_PROTOCOLS = frozenset({"https", "http", "m3u8_native"})
AUDIO_EXTENSIONS = frozenset({"mp4", "webm", "m4a", "opus"})
SOUNDCLOUD_EXTENSIONS = AUDIO_EXTENSIONS | {"mp3"}
# Only fMP4 and MP3 playlists may be joined piece by piece (CLAUDE.md, 009 R1).
SOUNDCLOUD_HLS_EXTENSIONS = frozenset({"m4a", "mp4", "mp3"})
HLS_SIZE_MARGIN = 1.03

_EXTRACTOR_PLATFORM = {
    "youtube": "youtube",
    # Before "linkedin": the lookup uses startswith, so this key must not be shadowed.
    "openmedialinkedinpost": "linkedin",
    "linkedinpost": "linkedin",
    "linkedin": "linkedin",
    "instagram": "instagram",
    "soundcloud": "soundcloud",
}


@cache
def _linkedin_post_extractor() -> type:
    """Return yt-dlp's ``LinkedInIE`` with a post-address match widened to the recognizer.

    Research R7: stock ``LinkedInIE`` accepts only a four-character trailing code, so a share
    link such as ``…-ugcPost-<id>-lwx-/`` never reaches it. This subclass inherits extraction
    unchanged and widens only the address match: ``suitable`` and ``_match_id`` delegate to
    ``recognize_source_url`` (research R6), so the recognizer stays the single source of truth
    for which post addresses exist and what their ID is. It relies on
    ``LinkedInIE._real_extract`` reading its ID through ``self._match_id(url)``; a contract
    test pins that before any yt-dlp upgrade.
    """
    from yt_dlp.extractor.linkedin import LinkedInIE

    def _post_route(url: str):
        try:
            route = recognize_source_url(url)
        except SourceAdapterError:
            return None
        if (
            route.platform != "linkedin"
            or route.route_kind != "post"
            or not route.canonical_url.startswith("https://www.linkedin.com/posts/")
        ):
            return None
        return route

    class OpenMediaLinkedInPostIE(LinkedInIE):
        IE_NAME = "openmedia:linkedin:post"
        _VALID_URL = r"https?://(?:www\.)?linkedin\.com/posts/[^/?#]+"

        @classmethod
        def suitable(cls, url: str) -> bool:
            return _post_route(url) is not None

        @classmethod
        def _match_id(cls, url: str) -> str:
            route = _post_route(url)
            if route is None:
                raise SourceAdapterError(ErrorCategory.UNSUPPORTED_URL, stage="inspection")
            return route.media_id

    return OpenMediaLinkedInPostIE


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _positive_number(value: object) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return value


def _size(format_info: Mapping[str, Any]) -> tuple[int | None, SizeKind]:
    exact = _positive_number(format_info.get("filesize"))
    if exact is not None:
        return int(exact), SizeKind.EXACT
    estimated = _positive_number(format_info.get("filesize_approx"))
    if estimated is not None:
        return int(estimated), SizeKind.ESTIMATED
    return None, SizeKind.UNKNOWN


def _mime(media_type: str, extension: str) -> str:
    guessed = mimetypes.types_map.get(f".{extension.lower()}")
    if guessed and guessed.split("/", 1)[0] == media_type:
        return guessed
    if media_type == "audio" and extension in {"m4a", "mp4"}:
        return "audio/mp4"
    if media_type == "video" and extension == "webm":
        return "video/webm"
    if media_type == "audio" and extension == "webm":
        return "audio/webm"
    return f"{media_type}/{extension}"


def _availability(size: int | None, kind: SizeKind, maximum: int) -> tuple[Availability, str | None]:
    if size is not None and kind is SizeKind.EXACT and size > maximum:
        return Availability.EXCLUDED, f"File exceeds the {maximum}-byte delivery limit"
    return Availability.SELECTABLE, None


def _merge_extension(video: Mapping[str, Any], audio: Mapping[str, Any]) -> str | None:
    video_codec = str(video.get("vcodec", "")).lower()
    audio_codec = str(audio.get("acodec", "")).lower()
    video_ext = str(video.get("ext", "")).lower()
    audio_ext = str(audio.get("ext", "")).lower()
    if video_ext == "mp4" and audio_ext in {"m4a", "mp4"}:
        if video_codec.startswith(("avc1", "av01")) and audio_codec.startswith("mp4a"):
            return "mp4"
    if video_ext == "webm" and audio_ext in {"webm", "opus"}:
        if video_codec.startswith("vp9") and audio_codec.startswith("opus"):
            return "webm"
    return None


def _combined_size(
    video: Mapping[str, Any], audio: Mapping[str, Any]
) -> tuple[int | None, SizeKind]:
    video_size, video_kind = _size(video)
    audio_size, audio_kind = _size(audio)
    if video_size is None or audio_size is None:
        return None, SizeKind.UNKNOWN
    # Muxing changes container overhead even when both component sizes are exact.
    kind = SizeKind.ESTIMATED
    return video_size + audio_size, kind


def _allowed_protocol(item: Mapping[str, Any], *, soundcloud: bool) -> bool:
    protocol = item.get("protocol")
    if protocol in ALLOWED_PROTOCOLS:
        return True
    # yt-dlp labels SoundCloud's progressive MP3 "http" although its URL is https (009 R7).
    url = item.get("url")
    return soundcloud and protocol in SOUNDCLOUD_PROTOCOLS and isinstance(url, str) and url.startswith("https://")


def _is_preview(item: Mapping[str, Any]) -> bool:
    """The extractor's own preview marking (009 R2), never a duration guess."""
    return str(item.get("format_id", "")).endswith("_preview") or item.get("preference") == -10


def _soundcloud_candidates(candidates: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Drop the login-only original, encrypted streams, previews, and HLS copies of a progressive file."""
    candidates = [
        item
        for item in candidates
        if item.get("format_id") != "download" and not str(item.get("format_id", "")).startswith("hls-aes")
    ]
    full = [item for item in candidates if not _is_preview(item)]
    if candidates and not full:
        raise SourceAdapterError(ErrorCategory.PREVIEW_ONLY, stage="inspection")
    progressive = {
        (str(item.get("acodec")).lower(), item.get("abr") or item.get("tbr"))
        for item in full
        if item.get("protocol") != "m3u8_native"
    }
    return [
        item
        for item in full
        if item.get("protocol") != "m3u8_native"
        or (str(item.get("acodec")).lower(), item.get("abr") or item.get("tbr")) not in progressive
    ]


def _soundcloud_cover(info: Mapping[str, Any]) -> str | None:
    """The 300×300 artwork serves both the card and the audio cover (009 R8)."""
    thumbnails = info.get("thumbnails")
    if isinstance(thumbnails, list):
        for item in thumbnails:
            if isinstance(item, Mapping) and item.get("id") == "t300x300" and _text(item.get("url")):
                return _text(item.get("url"))
    return _text(info.get("thumbnail"))


def _small_jpeg_cover(info: Mapping[str, Any]) -> str | None:
    """The largest listed JPEG whose sides both fit Telegram's audio cover (≤ 320 px)."""
    thumbnails = info.get("thumbnails")
    if not isinstance(thumbnails, list):
        return None
    best: tuple[int, str] | None = None
    for item in thumbnails:
        if not isinstance(item, Mapping):
            continue
        url, width, height = _text(item.get("url")), item.get("width"), item.get("height")
        try:
            parts = urlsplit(url) if url is not None else None
        except ValueError:
            continue
        if (parts is None or parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.password is not None or not parts.path.lower().endswith(".jpg")):
            continue
        if not all(type(side) is int and 1 <= side <= AUDIO_COVER_MAX_SIDE for side in (width, height)):
            continue
        if best is None or width * height > best[0]:
            best = (width * height, url)
    return best[1] if best else None


def _music_artist(info: Mapping[str, Any]) -> str | None:
    """yt-dlp's credited artists, which avoid auto-generated "Artist - Topic" uploaders."""
    artists = info.get("artists")
    if isinstance(artists, list):
        names = [name.strip() for name in artists if isinstance(name, str) and name.strip()]
        if names:
            return ", ".join(names)
    return _text(info.get("artist"))


def _range_bytes(item: Mapping[str, Any]) -> int | None:
    # yt-dlp's own YouTube download size per request; a whole-file GET is throttled upstream.
    options = item.get("downloader_options")
    size = options.get("http_chunk_size") if isinstance(options, Mapping) else None
    return int(size) if isinstance(size, int) and not isinstance(size, bool) and size > 0 else None


def normalize_info(info: Mapping[str, Any], *, max_file_bytes: int, source_route: SourceRoute | None = None) -> InspectResult:
    """Convert one yt-dlp inspection result into immutable server-bound choices."""
    if max_file_bytes <= 0:
        raise ValueError("max_file_bytes must be positive")
    if info.get("_type") in {"playlist", "multi_video"} or info.get("entries") is not None:
        raise SourceAdapterError(ErrorCategory.UNSUPPORTED_COLLECTION, stage="inspection")
    if info.get("is_live") is True or info.get("live_status") in {
        "is_live",
        "is_upcoming",
        "post_live",
    }:
        raise SourceAdapterError(ErrorCategory.UNSUPPORTED_COLLECTION, stage="inspection")

    extractor = str(info.get("extractor_key") or info.get("extractor") or "").lower()
    platform = next(
        (value for key, value in _EXTRACTOR_PLATFORM.items() if extractor.startswith(key)),
        None,
    )
    media_id = _text(info.get("id"))
    canonical_url = _text(info.get("webpage_url") or info.get("original_url"))
    if platform is None or media_id is None or canonical_url is None:
        raise SourceAdapterError(ErrorCategory.INVALID_SOURCE_RESPONSE, stage="inspection")
    soundcloud = source_route is not None and source_route.platform == "soundcloud"
    if soundcloud and platform == "soundcloud":
        # A SoundCloud track is identified by its path (009 R5); yt-dlp's numeric id never is.
        media_id = source_route.media_id
    if source_route is not None and (platform != source_route.platform or media_id != source_route.media_id):
        raise SourceAdapterError(ErrorCategory.INVALID_SOURCE_RESPONSE, stage="inspection")
    music = source_route is not None and source_route.platform in {"youtube", "soundcloud"} and source_route.route_kind == "audio"
    if music:
        canonical_url = source_route.canonical_url
    duration = _positive_number(info.get("duration"))
    metadata = MediaMetadata(
        platform=platform,
        canonical_url=canonical_url,
        media_id=media_id,
        title_or_caption=_text(info.get("title") or info.get("description")),
        creator=(_music_artist(info) if music and platform == "youtube" else None)
        or _text(info.get("uploader") or info.get("channel") or info.get("creator")),
        duration_seconds=float(duration) if duration is not None else None,
        thumbnail_url=_soundcloud_cover(info) if soundcloud else _text(info.get("thumbnail")),
        media_kind=MediaKind.AUDIO if music else MediaKind.VIDEO,
        cover_url=_small_jpeg_cover(info) if music and platform == "youtube" else None,
    )

    formats_value = info.get("formats")
    if music and formats_value is not None and not isinstance(formats_value, list):
        raise SourceAdapterError(ErrorCategory.INVALID_SOURCE_RESPONSE, stage="inspection")
    if not isinstance(formats_value, list):
        raise SourceAdapterError(ErrorCategory.NO_NATIVE_AUDIO if music else ErrorCategory.NO_FORMATS, stage="inspection")
    if music and any(not isinstance(item, Mapping) for item in formats_value):
        raise SourceAdapterError(ErrorCategory.INVALID_SOURCE_RESPONSE, stage="inspection")
    candidates = [
        item
        for item in formats_value
        if isinstance(item, Mapping)
        and _allowed_protocol(item, soundcloud=soundcloud)
        and _text(item.get("format_id"))
        and _text(item.get("url"))
    ]
    if soundcloud:
        candidates = _soundcloud_candidates(candidates)
    # Auto-dubbed videos repeat every audio stream per language; yt-dlp ranks the original track
    # highest by language_preference. Keeping only that track picks the original language and
    # stops video x audio pairing from multiplying past the worker protocol's result limit.
    preferences = [
        item["language_preference"]
        for item in candidates
        if item.get("vcodec") == "none" and isinstance(item.get("language_preference"), (int, float))
    ]
    if preferences:
        original = max(preferences)
        candidates = [
            item
            for item in candidates
            if item.get("vcodec") != "none"
            or not isinstance(item.get("language_preference"), (int, float))
            or item["language_preference"] == original
        ]
    options: list[FormatOption] = []
    video_only: list[Mapping[str, Any]] = []
    audio_only: list[Mapping[str, Any]] = []
    for item in candidates:
        # yt-dlp reports an unknown codec as None and an absent stream as "none".
        video_codec = str(item["vcodec"]).lower() if item.get("vcodec") else None
        audio_codec = str(item["acodec"]).lower() if item.get("acodec") else None
        has_video = video_codec != "none"
        has_audio = audio_codec != "none"
        if music and (has_video or not has_audio or audio_codec is None):
            continue
        if not has_video and not has_audio:
            continue
        if has_video and not has_audio:
            video_only.append(item)
        if has_audio and not has_video:
            audio_only.append(item)
        media_type = "video" if has_video else "audio"
        extension = str(item.get("ext") or "").lower()
        if extension not in (SOUNDCLOUD_EXTENSIONS if soundcloud else AUDIO_EXTENSIONS):
            continue
        hls = item.get("protocol") == "m3u8_native"
        if hls and extension not in SOUNDCLOUD_HLS_EXTENSIONS:
            continue
        size, size_kind = _size(item)
        if hls and size is not None and size_kind is SizeKind.ESTIMATED:
            # Per-piece boxes make the joined file about 1% larger than the bitrate estimate.
            size = math.ceil(size * HLS_SIZE_MARGIN)
        availability, reason = _availability(size, size_kind, max_file_bytes)
        options.append(
            FormatOption(
                option_id=len(options),
                adapter="yt_dlp",
                source_format_id=str(item["format_id"]),
                media_type=media_type,
                extension=extension,
                mime_type=_mime(media_type, extension),
                width=int(item["width"]) if _positive_number(item.get("width")) else None,
                height=int(item["height"]) if _positive_number(item.get("height")) else None,
                bitrate=float(item.get("tbr") or item.get("abr")) if _positive_number(item.get("tbr") or item.get("abr")) else None,
                includes_audio=has_audio if has_video else None,
                size_bytes=size,
                size_kind=size_kind,
                transport_ref={
                    "url": item["url"],
                    "headers": dict(item.get("http_headers") or {}),
                    "vcodec": video_codec,
                    "acodec": audio_codec,
                    "range_bytes": _range_bytes(item),
                    **({"protocol": "hls"} if hls else {}),
                },
                availability=availability,
                unavailable_reason=reason,
            )
        )

    for video in video_only:
        for audio in audio_only:
            extension = _merge_extension(video, audio)
            if extension is None:
                continue
            size, size_kind = _combined_size(video, audio)
            availability, reason = _availability(size, size_kind, max_file_bytes)
            if size is None or size > max_file_bytes:
                availability = Availability.EXCLUDED
                reason = "Combined size is unknown or exceeds the delivery limit"
            options.append(
                FormatOption(
                    option_id=len(options),
                    adapter="yt_dlp",
                    source_format_id=f"{video['format_id']}+{audio['format_id']}",
                    media_type="video",
                    extension=extension,
                    mime_type=_mime("video", extension),
                    width=int(video["width"]) if _positive_number(video.get("width")) else None,
                    height=int(video["height"]) if _positive_number(video.get("height")) else None,
                    bitrate=float(video["tbr"]) if _positive_number(video.get("tbr")) else None,
                    includes_audio=True,
                    size_bytes=size,
                    size_kind=size_kind,
                    transport_ref={
                        "video_url": video["url"],
                        "audio_url": audio["url"],
                        "video_headers": dict(video.get("http_headers") or {}),
                        "audio_headers": dict(audio.get("http_headers") or {}),
                        "vcodec": str(video.get("vcodec")),
                        "acodec": str(audio.get("acodec")),
                        "video_range_bytes": _range_bytes(video),
                        "audio_range_bytes": _range_bytes(audio),
                    },
                    availability=availability,
                    unavailable_reason=reason,
                )
            )
    if not options:
        raise SourceAdapterError(ErrorCategory.NO_NATIVE_AUDIO if music else ErrorCategory.NO_FORMATS, stage="inspection")
    ordered = sort_options(options)
    rebound = tuple(replace(option, option_id=index) for index, option in enumerate(ordered))
    return InspectResult(metadata=metadata, options=rebound)


def _inside_regular_file(path: Path, root: Path) -> Path:
    try:
        resolved_root = root.resolve(strict=True)
        resolved = path.resolve(strict=True)
        resolved.relative_to(resolved_root)
        info = path.lstat()
    except (OSError, ValueError) as exc:
        raise SourceAdapterError(ErrorCategory.UNSAFE_DESTINATION, stage="merge") from exc
    if path.is_symlink() or not path.is_file() or info.st_size < 0:
        raise SourceAdapterError(ErrorCategory.UNSAFE_DESTINATION, stage="merge")
    return resolved


def merge_streams(
    video_path: Path,
    audio_path: Path,
    output_path: Path,
    *,
    owned_directory: Path,
    extension: str,
    video_codec: str,
    audio_codec: str,
    output_limit: int,
    workspace_limit: int,
    timeout: float = 595.0,
) -> int:
    """Merge exactly one local video and audio stream with FFmpeg stream copy."""
    if output_limit <= 0 or workspace_limit < output_limit or timeout <= 0:
        raise ValueError("merge limits and timeout are invalid")
    root = Path(owned_directory).resolve(strict=True)
    video = _inside_regular_file(Path(video_path), root)
    audio = _inside_regular_file(Path(audio_path), root)
    output = Path(output_path)
    try:
        output.parent.resolve(strict=True).relative_to(root)
    except (OSError, ValueError) as exc:
        raise SourceAdapterError(ErrorCategory.UNSAFE_DESTINATION, stage="merge") from exc
    if not output.is_absolute() or output.exists() or output.is_symlink():
        raise SourceAdapterError(ErrorCategory.UNSAFE_DESTINATION, stage="merge")
    video_family = codec_family(video_codec)
    audio_family = codec_family(audio_codec)
    compatible = (
        extension == "mp4" and video_family in {"h264", "av1"} and audio_family == "aac"
    ) or (extension == "webm" and video_family == "vp9" and audio_family == "opus")
    if not compatible:
        raise SourceAdapterError(ErrorCategory.FORMAT_UNAVAILABLE, stage="merge")
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if ffmpeg is None or ffprobe is None:
        raise SourceAdapterError(
            ErrorCategory.INTERNAL,
            stage="merge",
            detail="FFmpeg and ffprobe must be installed",
        )
    from openmedia.network import workspace_usage

    used = workspace_usage(root)
    if used >= workspace_limit:
        raise SourceAdapterError(ErrorCategory.STORAGE_EXHAUSTED, stage="merge")
    write_ceiling = min(output_limit, workspace_limit - used)
    def bound_output():
        resource.setrlimit(resource.RLIMIT_FSIZE, (write_ceiling, write_ceiling))
    command = [
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-i",
        str(video),
        "-i",
        str(audio),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c",
        "copy",
        "-n",
        str(output),
    ]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=timeout, preexec_fn=bound_output)
        size = output.stat().st_size
        if size > output_limit:
            raise SourceAdapterError(ErrorCategory.TOO_LARGE, stage="merge")
        if workspace_usage(root) > workspace_limit:
            raise SourceAdapterError(ErrorCategory.STORAGE_EXHAUSTED, stage="merge")
        probe = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,codec_name",
                "-of",
                "json",
                str(output),
            ],
            check=True,
            text=True,
            capture_output=True,
            timeout=min(timeout, 30.0),
        )
        streams = json.loads(probe.stdout).get("streams")
        if not isinstance(streams, list) or len(streams) != 2:
            raise SourceAdapterError(ErrorCategory.INVALID_SOURCE_RESPONSE, stage="merge")
        actual = [(item.get("codec_type"), codec_family(str(item.get("codec_name")))) for item in streams]
        if actual != [("video", video_family), ("audio", audio_family)]:
            raise SourceAdapterError(ErrorCategory.INVALID_SOURCE_RESPONSE, stage="merge")
        return size
    except subprocess.TimeoutExpired as exc:
        raise SourceAdapterError(ErrorCategory.TIMEOUT, stage="merge") from exc
    except (subprocess.CalledProcessError, OSError, json.JSONDecodeError) as exc:
        if output.exists() and output.stat().st_size >= write_ceiling:
            output.unlink()
            category = ErrorCategory.TOO_LARGE if write_ceiling == output_limit else ErrorCategory.STORAGE_EXHAUSTED
            raise SourceAdapterError(category, stage="merge") from exc
        raise SourceAdapterError(ErrorCategory.INVALID_SOURCE_RESPONSE, stage="merge") from exc
    finally:
        # Refused/invalid outputs never survive for later delivery.
        if output.exists() and output.is_file() and output.stat().st_size > output_limit:
            output.unlink()


def _validate_native_signature(path: Path, extension: str) -> None:
    with path.open("rb") as stream:
        prefix = stream.read(16)
    valid = {
        "mp4": len(prefix) >= 8 and prefix[4:8] == b"ftyp",
        "m4a": len(prefix) >= 8 and prefix[4:8] == b"ftyp",
        "webm": prefix.startswith(b"\x1aE\xdf\xa3"),
        "opus": prefix.startswith(b"OggS"),
        # An ID3v2 tag, or an MPEG audio frame sync: 11 set bits (009 R7).
        "mp3": prefix.startswith(b"ID3") or (len(prefix) >= 2 and prefix[0] == 0xFF and prefix[1] & 0xE0 == 0xE0),
    }.get(extension, False)
    if not valid:
        raise SourceAdapterError(ErrorCategory.INVALID_SOURCE_RESPONSE, stage="download")


def _validate_selected_streams(path: Path, option: FormatOption) -> tuple[int | None, int | None, float | None]:
    """Check the file against the option; return its measured width, height, and duration."""
    try:
        probe = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
            "-show_entries", "stream=codec_type,codec_name,width,height:stream_disposition=attached_pic:stream_tags=rotate:stream_side_data=rotation:format=duration", "-of", "json", str(path)],
            check=True, capture_output=True, text=True, timeout=10)
        report = json.loads(probe.stdout)
        streams = report["streams"]
        if option.media_type == "audio":
            # An audio file's embedded cover (an MP3 ID3 picture) is a still, not a video stream.
            streams = [s for s in streams if not (s.get("disposition") or {}).get("attached_pic")]
        video = [s for s in streams if s.get("codec_type") == "video"]
        audio = [s for s in streams if s.get("codec_type") == "audio"]
        expected_video = option.media_type == "video"
        expected_audio = option.media_type == "audio" or option.includes_audio is True
        if len(video) != int(expected_video) or len(audio) != int(expected_audio) or len(streams) != len(video) + len(audio):
            raise ValueError("stream types changed")
        reference = option.transport_ref or {}
        for kind, entries, codec_key in (("video", video, "vcodec"), ("audio", audio, "acodec")):
            if entries and reference.get(codec_key) and codec_family(entries[0]["codec_name"]) != codec_family(reference[codec_key]):
                raise ValueError("source codec changed")
        # An MP4 offered with no codec information was chosen as a last-resort "phone-playable"
        # candidate (research R1), so the promise is checked on the real file instead.
        if option.media_type == "video" and option.extension == "mp4" and not reference.get("vcodec"):
            if codec_family(video[0]["codec_name"]) != "h264":
                raise ValueError("unknown-codec MP4 video is not H.264")
            if option.includes_audio and codec_family(audio[0]["codec_name"]) != "aac":
                raise ValueError("unknown-codec MP4 audio is not AAC")
        if video and any(getattr(option, field) is not None and video[0].get(field) != getattr(option, field) for field in ("width", "height")):
            raise ValueError("source dimensions changed")
        width, height = (_positive_number(video[0].get(side)) if video else None for side in ("width", "height"))
        if video and _quarter_turn(video[0]):
            # Stored pixels plus a display matrix: report the frame as players show it.
            width, height = height, width
        duration = _positive_number(_float_or_none(report.get("format", {}).get("duration")))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        raise SourceAdapterError(ErrorCategory.FORMAT_UNAVAILABLE, stage="download") from exc
    return (int(width) if width else None, int(height) if height else None,
        float(duration) if duration else None)


def _quarter_turn(stream: Mapping[str, Any]) -> bool:
    """True when the display matrix (or legacy ``rotate`` tag) turns the frame by 90 or 270."""
    angles = [entry.get("rotation") for entry in stream.get("side_data_list", ()) if isinstance(entry, Mapping)]
    angles.append((stream.get("tags") or {}).get("rotate"))
    rotation = next((angle for angle in map(_float_or_none, angles) if angle is not None), 0.0)
    return round(rotation) % 180 == 90


def _float_or_none(value: object) -> float | None:
    """ffprobe reports duration as a decimal string, or ``N/A`` when it cannot tell."""
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


class YtDlpAdapter:
    """yt-dlp inspection plus guard-owned exact resource downloads."""

    name = "yt_dlp"

    def __init__(self, *, max_file_bytes: int = 50_000_000) -> None:
        self.max_file_bytes = max_file_bytes

    def inspect(
        self,
        request: InspectInput,
        *,
        transport: GuardedTransport,
        rate_control: RateController,
    ) -> InspectResult:
        route = recognize_source_url(request.source_url)
        if route.platform not in {"youtube", "linkedin", "instagram", "soundcloud"}:
            raise SourceAdapterError(ErrorCategory.UNSUPPORTED_URL, stage="inspection")
        rate_control.acquire(route.platform, "metadata", deadline=request.deadline)
        try:
            import yt_dlp

            from openmedia.sources.http import MetadataHTTP
            client = MetadataHTTP(transport, rate_control, request, route.platform)
            options = dict(YTDLP_OPTIONS)
            options["paths"] = {"home": str(request.work_directory)}
            options["outtmpl"] = {"default": "inspection-unused.%(ext)s"}
            with client.bound(), yt_dlp.YoutubeDL(options) as extractor:
                extractor.add_info_extractor(_linkedin_post_extractor()())
                extractor.urlopen = client.ytdlp
                info = extractor.extract_info(route.canonical_url if route.route_kind == "audio" else request.source_url, download=False)
        except SourceAdapterError:
            raise
        except Exception as exc:
            raise SourceAdapterError(ErrorCategory.UNAVAILABLE, stage="inspection") from exc
        if not isinstance(info, Mapping):
            raise SourceAdapterError(ErrorCategory.INVALID_SOURCE_RESPONSE, stage="inspection")
        result = normalize_info(info, max_file_bytes=min(self.max_file_bytes, request.output_limit), source_route=route)
        if result.metadata.platform != route.platform or result.metadata.media_id != route.media_id:
            raise SourceAdapterError(ErrorCategory.INVALID_SOURCE_RESPONSE, stage="inspection")
        return result

    @staticmethod
    def _download_hls(request: DownloadInput, reference: Mapping[str, Any], destination: Path, *, transport: GuardedTransport) -> int:
        """Join the source's own HLS pieces, in playlist order, into one file (009 contract)."""
        from openmedia.sources.hls import parse_media_playlist

        playlist_url = str(reference["url"])
        headers = reference.get("headers")
        response = transport.fetch_metadata(playlist_url, headers=headers, deadline=request.deadline)
        if not 200 <= response.status < 300:
            # Classified from the status alone, exactly as a media download (network._download_piece).
            category = ErrorCategory.RATE_LIMITED if response.status == 429 else ErrorCategory.UNAVAILABLE
            detail = EXPIRED_URL if response.status in {403, 410} else None
            raise SourceAdapterError(category, stage="download", detail=detail)
        try:
            text = response.body.decode("utf-8")
        except UnicodeDecodeError:
            raise SourceAdapterError(ErrorCategory.FORMAT_UNAVAILABLE, stage="download") from None
        playlist = parse_media_playlist(text, response.url or playlist_url)
        return transport.download_pieces(
            playlist.urls,
            destination,
            output_limit=request.output_limit,
            workspace_limit=request.workspace_limit,
            headers=headers,
            deadline=request.deadline,
        )

    def download(
        self,
        request: DownloadInput,
        *,
        transport: GuardedTransport,
        rate_control: RateController,
    ) -> DownloadResult:
        option = request.option
        reference = option.transport_ref
        if not isinstance(reference, Mapping):
            raise SourceAdapterError(ErrorCategory.FORMAT_UNAVAILABLE, stage="download")
        rate_control.acquire(request.metadata.platform, "media", deadline=request.deadline)
        destination = request.work_directory / f"selected.{option.extension}"
        if "+" in option.source_format_id:
            video = request.work_directory / "component-video"
            audio = request.work_directory / "component-audio"
            try:
                transport.download(
                    str(reference["video_url"]),
                    video,
                    output_limit=request.output_limit,
                    workspace_limit=request.workspace_limit,
                    headers=reference.get("video_headers"),
                    deadline=request.deadline,
                    range_bytes=reference.get("video_range_bytes"),
                )
                transport.download(
                    str(reference["audio_url"]),
                    audio,
                    output_limit=request.output_limit,
                    workspace_limit=request.workspace_limit,
                    headers=reference.get("audio_headers"),
                    deadline=request.deadline,
                    range_bytes=reference.get("audio_range_bytes"),
                )
                actual = merge_streams(
                    video,
                    audio,
                    destination,
                    owned_directory=request.work_directory,
                    extension=option.extension,
                    video_codec=str(reference.get("vcodec", "")),
                    audio_codec=str(reference.get("acodec", "")),
                    output_limit=request.output_limit,
                    workspace_limit=request.workspace_limit,
                )
            finally:
                for component in (video, audio):
                    try:
                        component.unlink()
                    except FileNotFoundError:
                        pass
        elif reference.get("protocol") == "hls":
            actual = self._download_hls(request, reference, destination, transport=transport)
        else:
            try:
                actual = transport.download(
                    str(reference["url"]),
                    destination,
                    output_limit=request.output_limit,
                    workspace_limit=request.workspace_limit,
                    headers=reference.get("headers"),
                    deadline=request.deadline,
                    range_bytes=reference.get("range_bytes"),
                )
            except KeyError as exc:
                raise SourceAdapterError(ErrorCategory.FORMAT_UNAVAILABLE, stage="download") from exc
        try:
            if "+" not in option.source_format_id:
                _validate_native_signature(destination, option.extension)
            width, height, duration = _validate_selected_streams(destination, option)
        except SourceAdapterError:
            destination.unlink(missing_ok=True)
            raise
        return DownloadResult(
            path=destination,
            actual_bytes=actual,
            media_id=request.metadata.media_id,
            source_format_id=option.source_format_id,
            media_type=option.media_type.value,
            extension=option.extension,
            mime_type=option.mime_type,
            width=width if option.media_type == "video" else None,
            height=height if option.media_type == "video" else None,
            duration_seconds=duration,
        )
