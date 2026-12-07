"""The updater record: one root-only JSON file, replaced atomically, plus a run lock."""

from __future__ import annotations

import contextlib
import copy
import fcntl
import json
import os
import re
import tempfile
from collections.abc import Iterator
from pathlib import Path

from openmedia_updater import IMAGE
from openmedia_updater.versions import Version

SCHEMA_VERSION = 1
OUTBOX_LIMIT = 20
PHASES = ("swapping", "watching", "persisting", "rolling_back")
_IMAGE = re.compile(re.escape(IMAGE) + r"@sha256:[0-9a-f]{64}")

EMPTY = {
    "schema_version": SCHEMA_VERSION,
    "left": None,
    "paused": None,
    "manual_attention": None,
    "failed": {},
    "rejected": {},
    "fetch_failures": {},
    "listing_failures": 0,
    "interruptions": {},
    "attempt": None,
    "last_check": None,
    "outbox": [],
}


class StateError(Exception):
    """The record is unreadable or has an unknown shape; the updater takes no action."""


def valid_image(value: object) -> bool:
    return isinstance(value, str) and _IMAGE.fullmatch(value) is not None


def _release(value: object) -> bool:
    return (
        isinstance(value, dict)
        and Version.parse(value.get("version")) is not None
        and valid_image(value.get("image"))
    )


def validate(state: object) -> dict:
    if not isinstance(state, dict) or state.get("schema_version") != SCHEMA_VERSION:
        raise StateError("unknown state schema")
    merged = copy.deepcopy(EMPTY)
    merged.update(state)
    if merged["left"] is not None and not _release(merged["left"]):
        raise StateError("invalid left release")
    for key in ("failed", "rejected", "fetch_failures", "interruptions"):
        if not isinstance(merged[key], dict) or any(Version.parse(k) is None for k in merged[key]):
            raise StateError("invalid " + key)
    attempt = merged["attempt"]
    if attempt is not None:
        if (
            not isinstance(attempt, dict)
            or attempt.get("phase") not in PHASES
            or not _release(attempt.get("previous"))
            or not _release(attempt.get("candidate"))
        ):
            raise StateError("invalid attempt")
    if not isinstance(merged["outbox"], list):
        raise StateError("invalid outbox")
    return merged


class Store:
    """``state.json``, the run lock and the pause-request flag in one root-only directory."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.path = self.directory / "state.json"
        self.lock_path = self.directory / "lock"
        self.pause_request = self.directory / "pause-request"

    def ensure(self) -> None:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)

    def load(self) -> dict:
        try:
            text = self.path.read_text()
        except FileNotFoundError:
            return copy.deepcopy(EMPTY)
        except OSError:
            raise StateError("state unreadable") from None
        try:
            return validate(json.loads(text))
        except ValueError:
            raise StateError("state is not JSON") from None

    def save(self, state: dict) -> None:
        state = validate(state)
        state["outbox"] = state["outbox"][-OUTBOX_LIMIT:]
        self.ensure()
        fd, name = tempfile.mkstemp(prefix=".state.", dir=self.directory)
        try:
            with os.fdopen(fd, "w") as output:
                os.fchmod(output.fileno(), 0o600)
                json.dump(state, output, indent=2, sort_keys=True)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    @contextlib.contextmanager
    def locked(self, *, wait: bool = False) -> Iterator[bool]:
        """Yield True while holding the run lock, or False when another run holds it."""
        self.ensure()
        fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def pause_requested(self) -> bool:
        return self.pause_request.exists()

    def request_pause(self) -> None:
        self.ensure()
        fd = os.open(self.pause_request, os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)

    def clear_pause_request(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            self.pause_request.unlink()
