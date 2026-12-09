"""The bot's own Telegram Bot API server (feature 011, local mode only).

Three small pieces live here, all specified by specs/011-local-bot-api-server/contracts/
local-runtime.md:

* ``BotApiServer`` supervises the ``telegram-bot-api`` child process. It is started with
  ``subprocess`` rather than asyncio so that it can come up (and be torn down) before and
  after PTB's own event loop, and so no event loop owns its pipes.
* ``hosted_log_out`` logs the bot out of the hosted service once per start.
* ``Reachability`` is the token-less signal that Telegram can be reached at all.

The credential reaches the child's environment only. The child's stdin, stdout and stderr are
``/dev/null`` (its logs would otherwise contain the bot token), and nothing here formats the
credential or the token into a message.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import subprocess
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx

from openmedia.config import TelegramApiCredential

HOST = "127.0.0.1"
PORT = 8081
EXECUTABLE = "telegram-bot-api"
READY_SECONDS = 30.0
RESTART_FLOOR_SECONDS = 60.0
TERMINATE_GRACE_SECONDS = 1.0
READY_POLL_SECONDS = 0.2
HOSTED_URL = "https://api.telegram.org"
REACHABILITY_INTERVAL_SECONDS = 30.0
REACHABILITY_TIMEOUT_SECONDS = 10.0
REACHABILITY_MAX_AGE_SECONDS = 90.0
LOG_OUT_BACKOFF_SECONDS = (5, 10, 20, 40, 60)

_log = logging.getLogger("openmedia")


class BotApiServerError(RuntimeError):
    """The server did not come up. The text never carries a credential."""


class TokenRejected(RuntimeError):
    """The hosted service answered 401 or 404 to logOut: the bot token is wrong."""


def local_base_urls() -> tuple[str, str]:
    """``base_url`` and ``base_file_url`` for the local server (the port is read at call time)."""
    return f"http://{HOST}:{PORT}/bot", f"http://{HOST}:{PORT}/file/bot"


def build_argv(tmp_dir: Path, *, port: int | None = None) -> list[str]:
    port = PORT if port is None else port
    root = Path(tmp_dir) / "openmedia-bot-api"
    return [
        EXECUTABLE,
        "--local",
        f"--http-ip-address={HOST}",
        f"--http-port={port}",
        "--http-stat-port=0",
        f"--dir={root / 'data'}",
        f"--temp-dir={root / 'temp'}",
        "--verbosity=0",
        "--memory-verbosity=0",
    ]


def build_environment(credential: TelegramApiCredential, path: str) -> dict[str, str]:
    """Only PATH and the credential: no token, no proxy settings, nothing inherited."""
    return {"PATH": path, "TELEGRAM_API_ID": credential.api_id, "TELEGRAM_API_HASH": credential.api_hash}


class BotApiServer:
    """One ``telegram-bot-api`` child: ``starting`` -> ``ready`` -> ``stopping`` -> ``exited``."""

    def __init__(
        self,
        credential: TelegramApiCredential,
        *,
        tmp_dir: Path,
        port: int | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        ready_seconds: float = READY_SECONDS,
        floor_seconds: float = RESTART_FLOOR_SECONDS,
        grace_seconds: float = TERMINATE_GRACE_SECONDS,
    ) -> None:
        self._credential = credential
        self._tmp_dir = Path(tmp_dir)
        self.port = PORT if port is None else port
        self._monotonic = monotonic
        self._sleep = sleep
        self._ready_seconds = ready_seconds
        self._floor_seconds = floor_seconds
        self._grace_seconds = grace_seconds
        self._process: subprocess.Popen[bytes] | None = None
        self._stopping = False
        self.escalated = False
        self.started_at = 0.0

    def __repr__(self) -> str:
        return f"BotApiServer(port={self.port})"

    # -- lifecycle ---------------------------------------------------------------------

    def start(self) -> None:
        """Spawn the child and wait for it to accept TCP connections (30 s)."""
        root = self._tmp_dir / "openmedia-bot-api"
        for name in ("data", "temp"):
            (root / name).mkdir(mode=0o700, parents=True, exist_ok=True)
            (root / name).chmod(0o700)
        try:
            self._process = subprocess.Popen(
                build_argv(self._tmp_dir, port=self.port),
                env=build_environment(self._credential, os.environ.get("PATH", os.defpath)),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
        except OSError:
            raise BotApiServerError("bot api server could not be started") from None
        self.started_at = self._monotonic()
        deadline = self.started_at + self._ready_seconds
        while True:
            code = self.exit_code()
            if code is not None:
                _log.error("openmedia: bot api server exited (code %d)", code)
                self._hold_floor()
                raise BotApiServerError("bot api server exited while starting")
            if self._accepts():
                return
            if self._monotonic() >= deadline:
                _log.error("openmedia: bot api server did not become ready")
                self._terminate()
                self._hold_floor()
                raise BotApiServerError("bot api server did not become ready")
            self._sleep(READY_POLL_SECONDS)

    def _accepts(self) -> bool:
        import socket

        try:
            with socket.create_connection((HOST, self.port), timeout=1.0):
                return True
        except OSError:
            return False

    def _hold_floor(self) -> None:
        remaining = self._floor_seconds - (self._monotonic() - self.started_at)
        if remaining > 0:
            self._sleep(remaining)

    def require_running(self) -> None:
        """Fail like a start-up exit if the child died while we were busy (e.g. in ``logOut``)."""
        code = self.exit_code()
        if code is None:
            return
        _log.error("openmedia: bot api server exited (code %d)", code)
        self._hold_floor()
        raise BotApiServerError("bot api server exited before polling")

    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def exit_code(self) -> int | None:
        return None if self._process is None else self._process.poll()

    async def watch(
        self,
        *,
        poll_seconds: float = 1.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> int | None:
        """Return the exit code once an unrequested exit has been logged and the 60 s floor held.

        Returns ``None`` when the exit was requested through ``stop``. The caller then ends the
        process with a failure status, so a crash loop restarts the server about once a minute.
        """
        while True:
            code = self.exit_code()
            if code is not None:
                break
            await sleep(poll_seconds)
        if self._stopping:
            return None
        _log.error("openmedia: bot api server exited (code %d)", code)
        remaining = self._floor_seconds - (self._monotonic() - self.started_at)
        if remaining > 0:
            await sleep(remaining)
        return code

    def stop(self) -> None:
        """SIGTERM, then SIGKILL after the grace period (at most two graces, 2 s)."""
        self._stopping = True
        self._terminate()

    def _terminate(self) -> None:
        process = self._process
        if process is None or process.poll() is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            process.terminate()
        try:
            process.wait(timeout=self._grace_seconds)
        except subprocess.TimeoutExpired:
            self.escalated = True
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=self._grace_seconds)


def hosted_log_out(
    token: str,
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
    base_url: str = HOSTED_URL,
) -> None:
    """Log the bot out of the hosted service once; retry anything but success or a bad token.

    Success is ``ok: true`` or HTTP 400 "Logged out". HTTP 401 and 404 (a malformed token) raise ``TokenRejected``. Network
    errors, 429, 5xx and anything unexpected wait 5, 10, 20, 40, 60, 60... seconds and retry.
    Neither the token nor any transport error text is logged or raised.
    """
    attempt = 0
    # httpx logs every request URL at INFO, and this URL carries the token.
    httpx_log = logging.getLogger("httpx")
    previous_level = httpx_log.level
    httpx_log.setLevel(logging.WARNING)
    with contextlib.ExitStack() as stack:
        stack.callback(httpx_log.setLevel, previous_level)
        client = stack.enter_context(httpx.Client(transport=transport, timeout=30.0))
        while True:
            outcome = _log_out_once(client, f"{base_url}/bot{token}/logOut")
            if outcome == "done":
                return
            if outcome == "rejected":
                raise TokenRejected("telegram rejected the bot token")
            sleep(LOG_OUT_BACKOFF_SECONDS[min(attempt, len(LOG_OUT_BACKOFF_SECONDS) - 1)])
            attempt += 1


def _log_out_once(client: httpx.Client, url: str) -> str:
    try:
        response = client.post(url)
    except Exception:  # noqa: BLE001 - the error text can embed the token-bearing URL
        return "retry"
    # 404 is how the hosted service answers a malformed token; retrying it can never succeed.
    if response.status_code in (401, 404):
        return "rejected"
    try:
        body: Any = response.json()
    except ValueError:
        return "retry"
    if not isinstance(body, dict):
        return "retry"
    if response.status_code == 200 and body.get("ok") is True:
        return "done"
    if response.status_code == 400 and body.get("description") == "Logged out":
        return "done"
    return "retry"


class Reachability:
    """The wall time of the last token-less HTTPS response from Telegram's hosted address."""

    def __init__(
        self,
        *,
        url: str = HOSTED_URL + "/",
        wall_time: Callable[[], float] = time.time,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        interval: float = REACHABILITY_INTERVAL_SECONDS,
        timeout: float = REACHABILITY_TIMEOUT_SECONDS,
        max_age: float = REACHABILITY_MAX_AGE_SECONDS,
    ) -> None:
        self._url = url
        self._wall_time = wall_time
        self._transport = transport
        self._sleep = sleep
        self._interval = interval
        self._timeout = timeout
        self._max_age = max_age
        self.last_reachable: float | None = None

    def fresh(self) -> bool:
        if self.last_reachable is None:
            return False
        return 0 <= self._wall_time() - self.last_reachable < self._max_age

    async def check_once(self) -> None:
        """One HEAD, no redirects, no credential. Any HTTP status means reachable."""
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout, follow_redirects=False
            ) as client:
                await client.head(self._url)
        except Exception:  # noqa: BLE001 - unreachable is the answer, not an error
            return
        self.last_reachable = self._wall_time()

    async def run(self) -> None:
        while True:
            await self.check_once()
            await self._sleep(self._interval)
