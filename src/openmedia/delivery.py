"""Native-byte Telegram delivery (inline video, playable audio, or document) with explicit uncertainty semantics."""

from __future__ import annotations

import asyncio
import contextlib
import os
import stat
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut

from openmedia.choices import mobile_aac
from openmedia.media_titles import DeliveryLabels, derive_media_titles, shorten
from openmedia.models import DeliveryResult, DownloadRequest, FormatOption, MediaType
from openmedia.network import FileBoundaryError, ResponseTooLarge, validate_owned_file
from openmedia.sources import AUDIO_COVER_MAX_BYTES, AUDIO_COVER_MAX_SIDE, COVER_FILE, DownloadResult


# Telegram's audio-thumbnail limits (Bot API sendAudio "thumbnail"): JPEG, under 200 kB, at
# most 320 px on each side. A cover outside them is dropped, never re-encoded (009 R8).
COVER_MAX_BYTES = AUDIO_COVER_MAX_BYTES
COVER_MAX_SIDE = AUDIO_COVER_MAX_SIDE
COVER_NAME = "thumbnail.jpg"
# Telegram's sendAudio plays MP3 and M4A, and AAC in an audio-only MP4 is the same container;
# other audio (e.g. WebM/Opus) stays a document.
PLAYER_EXTENSIONS = frozenset({"m4a", "mp3"})
# Start-of-frame markers carry the dimensions; C4 (DHT), C8 (JPG) and CC (DAC) share the range.
_SOF_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """Return (width, height) from the first start-of-frame marker, or None if malformed."""
    if not data.startswith(b"\xff\xd8"):
        return None
    index = 2
    while index + 4 <= len(data):
        if data[index] != 0xFF:
            return None
        marker = data[index + 1]
        if marker == 0xFF:  # fill byte
            index += 1
            continue
        if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
            return None
        length = int.from_bytes(data[index + 2:index + 4], "big")
        if length < 2 or index + 2 + length > len(data):
            return None
        if marker in _SOF_MARKERS:
            if length < 7:
                return None
            height = int.from_bytes(data[index + 5:index + 7], "big")
            width = int.from_bytes(data[index + 7:index + 9], "big")
            return width, height
        index += 2 + length
    return None


PLAYER_TITLE_MAX_CHARS = 128


def _player_audio(selected: FormatOption, downloaded: DownloadResult) -> bool:
    extension = downloaded.extension.lower()
    return selected.media_type == MediaType.AUDIO and (
        extension in PLAYER_EXTENSIONS or (extension == selected.extension and mobile_aac(selected)))


def _player_title(text: str | None) -> str | None:
    """The first non-blank line, at most 128 characters cut between whole graphemes.

    A whole Instagram caption is no title.
    """
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return shorten(line, PLAYER_TITLE_MAX_CHARS)
    return None


def cover_thumbnail(owned_directory: Path) -> Path | None:
    """The dedicated cover, else the card thumbnail, whichever first meets Telegram's audio-cover limits."""
    for name in (COVER_FILE, COVER_NAME):
        path = _valid_cover(owned_directory / name)
        if path is not None:
            return path
    return None


def _valid_cover(path: Path) -> Path | None:
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > COVER_MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    size = _jpeg_size(data) if len(data) <= COVER_MAX_BYTES and data.startswith(b"\xff\xd8\xff") else None
    if size is None or not all(1 <= side <= COVER_MAX_SIDE for side in size):
        return None
    return path


def _failure(status: str, category: str, next_step: str) -> DeliveryResult:
    return DeliveryResult(
        status=status,
        error_category=category,
        failed_stage="sending",
        next_step=next_step,
        notification_sent=False,
    )


def _link_for_send(source: Path, owned_directory: Path, filename: str) -> Path:
    """Hard-link the validated download as ``<owned>/send/<filename>`` (011 R7).

    The local Bot API server shows the last path component as the file's name, and no request
    field overrides it, so the link carries the sanitized title. A hard link on the same volume
    costs no copy and no bytes; the request directory's cleanup removes both names. Any
    failure is an ``OSError`` and becomes ``local_file`` like any other local file problem.
    """
    if not filename or Path(filename).name != filename or filename in {".", ".."}:
        raise OSError("unsafe delivery file name")
    directory = owned_directory / "send"
    directory.mkdir(mode=0o700, exist_ok=True)
    target = directory / filename
    target.unlink(missing_ok=True)
    os.link(source, target, follow_symlinks=False)
    return target


async def _send(
    bot: Any,
    *,
    request: DownloadRequest,
    selected: FormatOption,
    downloaded: DownloadResult,
    labels: DeliveryLabels,
    file: Any,
    duration_seconds: float | None,
    timeout: float,
    as_document: bool = False,
) -> Any:
    """``video``/``silent`` play inline via ``sendVideo``; audio in MP3/M4A plays via ``sendAudio``.

    That holds on every route (2026-12-10 design). Other audio formats and every picture stay
    a document.
    """
    common = {
        "chat_id": request.chat_id,
        "caption": labels.caption,
        "filename": labels.filename,
        "parse_mode": None,
        "read_timeout": timeout,
        "write_timeout": timeout,
    }
    if selected.media_type == MediaType.VIDEO:
        # Metadata hints only; the uploaded bytes are the downloaded file, unchanged (R7).
        # Telegram's player draws the frame from these, so the measured file wins over the
        # source listing, which some sources (Instagram progressive MP4) leave empty.
        hints: dict[str, int] = {}
        width = downloaded.width or selected.width
        height = downloaded.height or selected.height
        if downloaded.duration_seconds is not None:
            duration_seconds = downloaded.duration_seconds
        if width:
            hints["width"] = width
        if height:
            hints["height"] = height
        if duration_seconds is not None and duration_seconds >= 0:
            hints["duration"] = int(round(duration_seconds))
        return await bot.send_video(video=file, supports_streaming=True, **hints, **common)
    metadata = request.metadata
    if not as_document and _player_audio(selected, downloaded):
        # Metadata hints only; the uploaded bytes are the native file, unchanged (009 R8).
        audio_hints: dict[str, Any] = {}
        title = _player_title(metadata.title_or_caption) if metadata is not None else None
        if title:
            audio_hints["title"] = title
        if metadata is not None and metadata.creator:
            audio_hints["performer"] = metadata.creator
        measured = downloaded.duration_seconds if downloaded.duration_seconds is not None else duration_seconds
        if measured is not None and measured >= 0:
            audio_hints["duration"] = int(round(measured))
        directory = request.work_directory
        cover = cover_thumbnail(directory) if directory is not None else None
        thumbnail = None
        if cover is not None:
            try:
                thumbnail = open(cover, "rb")
            except OSError:
                thumbnail = None  # a missing cover never blocks delivery (FR-006)
        with thumbnail if thumbnail is not None else contextlib.nullcontext():
            if thumbnail is not None:
                audio_hints["thumbnail"] = thumbnail
            return await bot.send_audio(audio=file, **audio_hints, **common)
    # Pictures too: never `sendPhoto`, that recompresses (contracts/telegram-bot.md).
    return await bot.send_document(document=file, **common)


async def deliver_media(
    bot: Any,
    *,
    request: DownloadRequest,
    downloaded: DownloadResult,
    owned_directory: Path,
    max_file_bytes: int,
    deadline: float,
    duration_seconds: float | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    local_mode: bool = False,
) -> DeliveryResult:
    """Send once, except for a definite RetryAfter rejection inside the same deadline."""
    try:
        actual = validate_owned_file(
            downloaded.path,
            owned_directory,
            max_bytes=max_file_bytes,
        )
    except (FileBoundaryError, ResponseTooLarge):
        return _failure("failed", "invalid_output", "Submit the link again for fresh choices.")
    try:
        selected = request.option(request.selected_option_id)  # type: ignore[arg-type]
    except (KeyError, TypeError):
        return _failure("failed", "invalid_selection", "Submit the link again for fresh choices.")
    if (
        actual != downloaded.actual_bytes
        or downloaded.media_id != request.media_id
        or downloaded.source_format_id != selected.source_format_id
        or downloaded.extension != selected.extension
        or downloaded.mime_type != selected.mime_type
        or str(downloaded.media_type) != selected.media_type.value
    ):
        return _failure("failed", "format_changed", "Submit the link again to review current choices.")

    labels = derive_media_titles(
        request.metadata.title_or_caption if request.metadata else None,
        selected.extension,
    )

    send_path: Path | None = None
    if local_mode:
        # The Bot API server reads this path itself; the bot never reads the file into memory.
        try:
            send_path = _link_for_send(downloaded.path, owned_directory, labels.filename)
        except OSError:
            return _failure("failed", "local_file", "Submit the link again.")

    as_document = False
    while True:
        if monotonic() >= deadline:
            return _failure("failed", "timeout", "Retry with the link later.")
        try:
            with (contextlib.nullcontext(send_path) if send_path is not None
                    else downloaded.path.open("rb")) as file:
                message = await _send(
                    bot,
                    request=request,
                    selected=selected,
                    downloaded=downloaded,
                    labels=labels,
                    file=file,
                    duration_seconds=duration_seconds,
                    timeout=max(0.1, deadline - monotonic()),
                    as_document=as_document,
                )
            message_id = getattr(message, "message_id", None)
            if not isinstance(message_id, int) or message_id <= 0:
                return _failure(
                    "unknown",
                    "ambiguous_upload",
                    "Check this chat before submitting the link again.",
                )
            return DeliveryResult(
                status="confirmed",
                message_id=message_id,
                actual_bytes=actual,
            )
        except RetryAfter as exc:
            retry = exc.retry_after
            seconds = retry.total_seconds() if isinstance(retry, timedelta) else float(retry)
            if seconds < 0 or monotonic() + seconds >= deadline:
                return _failure("failed", "rate_limited", "Retry the link later.")
            await sleep(seconds)
        except Forbidden:
            return _failure("failed", "blocked", "Unblock the bot and submit the link again.")
        except BadRequest:
            if not as_document and _player_audio(selected, downloaded):
                # A definite rejection, so nothing was posted: send the same bytes the way
                # they went before 2026-12-10, once, inside the same deadline.
                as_document = True
                continue
            return _failure("failed", "telegram_rejected", "Choose another option or link.")
        except (TimedOut, NetworkError):
            # Telegram may have accepted the body before the connection failed.
            return _failure(
                "unknown",
                "ambiguous_upload",
                "Check this chat before submitting the link again.",
            )
        except TelegramError:
            return _failure("failed", "telegram_error", "Retry the link later.")
        except OSError:
            return _failure("failed", "local_file", "Submit the link again.")

