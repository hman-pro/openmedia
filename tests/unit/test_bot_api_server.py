"""Feature 011 T006: the Bot API server child, the hosted logOut and the reachability signal."""

from __future__ import annotations

import json
import logging
import os
import socket
import stat
import sys
import textwrap
from pathlib import Path

import httpx
import pytest

from openmedia.bot_api_server import (
    BotApiServer,
    BotApiServerError,
    Reachability,
    TokenRejected,
    build_argv,
    build_environment,
    hosted_log_out,
)
from openmedia.config import TelegramApiCredential

pytestmark = pytest.mark.loopback

CREDENTIAL = TelegramApiCredential(api_id="1234567", api_hash="0123456789abcdef0123456789abcdef")
TOKEN = "123456789:AA-this-value-must-never-be-rendered"
SECRETS = (CREDENTIAL.api_id, CREDENTIAL.api_hash, TOKEN)

FAKE_SERVER = textwrap.dedent('''\
    #!{python}
    import json, os, pathlib, signal, socket, sys, time
    args = sys.argv[1:]
    def option(name):
        return next(a.split("=", 1)[1] for a in args if a.startswith(name + "="))
    root = pathlib.Path(option("--dir")).parent
    root.joinpath("record.json").write_text(json.dumps({{"argv": args, "env": dict(os.environ)}}))
    sys.stdout.write("stdout noise " + os.environ["TELEGRAM_API_HASH"] + "\\n"); sys.stdout.flush()
    sys.stderr.write("stderr noise " + os.environ["TELEGRAM_API_ID"] + "\\n"); sys.stderr.flush()
    mode = root.joinpath("mode").read_text() if root.joinpath("mode").exists() else "listen"
    if mode.startswith("exit"):
        sys.exit(int(mode[4:]))
    if mode == "ignore_term":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if mode == "never":
        time.sleep(600)
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((option("--http-ip-address"), int(option("--http-port"))))
    listener.listen()
    while True:
        if root.joinpath("exit_now").exists():
            sys.exit(7)
        listener.settimeout(0.05)
        try:
            listener.accept()[0].close()
        except OSError:
            pass
''')


class Clock:
    """A hand-advanced monotonic clock whose sleep advances it instead of waiting."""

    def __init__(self) -> None:
        self.now = 1_000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        import time

        self.sleeps.append(seconds)
        self.now += seconds
        time.sleep(min(seconds, 0.01))  # real child processes still need real time to start


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def fake_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = bin_dir / "telegram-bot-api"
    executable.write_text(FAKE_SERVER.format(python=sys.executable))
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    (tmp_path / "tmp" / "openmedia-bot-api").mkdir(parents=True)
    return tmp_path / "tmp"


def set_mode(tmp_dir: Path, mode: str) -> None:
    (tmp_dir / "openmedia-bot-api" / "mode").write_text(mode)


def make_server(tmp_dir: Path, clock: Clock | None = None, **kwargs) -> tuple[BotApiServer, Clock]:
    clock = clock or Clock()
    server = BotApiServer(
        CREDENTIAL, tmp_dir=tmp_dir, port=free_port(), monotonic=clock, sleep=clock.sleep, **kwargs)
    return server, clock


def test_argv_is_exactly_the_contract() -> None:
    assert build_argv(Path("/tmp")) == [
        "telegram-bot-api", "--local", "--http-ip-address=127.0.0.1", "--http-port=8081",
        "--http-stat-port=0", "--dir=/tmp/openmedia-bot-api/data",
        "--temp-dir=/tmp/openmedia-bot-api/temp", "--verbosity=0", "--memory-verbosity=0",
    ]


def test_environment_is_only_path_and_the_credential() -> None:
    assert build_environment(CREDENTIAL, "/bin:/usr/bin") == {
        "PATH": "/bin:/usr/bin", "TELEGRAM_API_ID": "1234567",
        "TELEGRAM_API_HASH": "0123456789abcdef0123456789abcdef",
    }


def test_the_credential_object_never_renders() -> None:
    for text in (repr(CREDENTIAL), str(CREDENTIAL)):
        assert not any(secret in text for secret in SECRETS)


def test_child_receives_exact_argv_and_environment_and_no_token(fake_server: Path, capfd) -> None:
    server, _clock = make_server(fake_server)
    server.start()
    try:
        record = json.loads((fake_server / "openmedia-bot-api" / "record.json").read_text())
    finally:
        server.stop()
    port = server.port
    assert record["argv"] == build_argv(fake_server, port=port)[1:]
    assert f"--http-port={port}" in record["argv"]
    assert "--http-ip-address=127.0.0.1" in record["argv"]
    # The interpreter may add locale variables of its own (PEP 538); nothing else may appear.
    env = {k: v for k, v in record["env"].items() if k not in {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"}}
    assert env == build_environment(CREDENTIAL, os.environ["PATH"])
    assert not any(secret in " ".join(record["argv"]) for secret in SECRETS)
    assert TOKEN not in json.dumps(record["env"])
    captured = capfd.readouterr()
    assert captured.out == "" and captured.err == ""  # child output went to /dev/null


def test_directories_are_created_private(fake_server: Path) -> None:
    server, _ = make_server(fake_server)
    server.start()
    try:
        for name in ("data", "temp"):
            directory = fake_server / "openmedia-bot-api" / name
            assert directory.is_dir()
            assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    finally:
        server.stop()


def test_ready_state_and_clean_stop_with_sigterm(fake_server: Path) -> None:
    server, _clock = make_server(fake_server)
    server.start()
    assert server.running()
    server.stop()
    assert not server.running()
    assert server.exit_code() is not None
    assert not server.escalated


def test_stop_escalates_to_sigkill_after_five_seconds(fake_server: Path) -> None:
    set_mode(fake_server, "ignore_term")
    server, _clock = make_server(fake_server, grace_seconds=0.3)
    server.start()
    server.stop()
    assert not server.running()
    assert server.escalated


def test_readiness_timeout_logs_fixed_line_waits_the_floor_and_raises(fake_server: Path, caplog) -> None:
    set_mode(fake_server, "never")
    server, clock = make_server(fake_server)
    started = clock.now
    with caplog.at_level(logging.INFO, logger="openmedia"), pytest.raises(BotApiServerError) as caught:
        server.start()
    assert clock.now - started >= 60.0  # never earlier than 60 s after the server started
    assert not server.running()
    assert "openmedia: bot api server did not become ready" in caplog.text
    assert not any(secret in caplog.text + str(caught.value) for secret in SECRETS)


def test_exit_while_starting_logs_the_code_and_waits_the_floor(fake_server: Path, caplog) -> None:
    set_mode(fake_server, "exit3")
    server, clock = make_server(fake_server)
    started = clock.now
    with caplog.at_level(logging.INFO, logger="openmedia"), pytest.raises(BotApiServerError):
        server.start()
    assert clock.now - started >= 60.0
    assert "openmedia: bot api server exited (code 3)" in caplog.text


async def test_exit_while_ready_logs_fixed_line_and_holds_the_sixty_second_floor(fake_server: Path, caplog) -> None:
    server, clock = make_server(fake_server)
    server.start()
    clock.now += 10  # ten seconds after the start
    (fake_server / "openmedia-bot-api" / "exit_now").write_text("")
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock.now += seconds
        if len(slept) > 200:  # the child needs a moment to notice the file
            raise AssertionError("child never exited")
        if server.exit_code() is None:
            import asyncio
            await asyncio.sleep(0.02)

    with caplog.at_level(logging.INFO, logger="openmedia"):
        code = await server.watch(poll_seconds=0.0, sleep=sleep)
    assert code == 7
    assert caplog.text.count("openmedia: bot api server exited (code 7)") == 1
    assert caplog.text.count("bot api server") == 1  # no other server text
    # Time since the start is at least the 60 s floor when the watcher returns.
    assert clock.now - server.started_at >= 60.0
    assert not any(secret in caplog.text for secret in SECRETS)


async def test_watch_returns_none_after_a_requested_stop(fake_server: Path, caplog) -> None:
    server, _ = make_server(fake_server)
    server.start()
    server.stop()
    with caplog.at_level(logging.INFO, logger="openmedia"):
        assert await server.watch(poll_seconds=0.0) is None
    assert "bot api server" not in caplog.text


# ---- hosted logOut ---------------------------------------------------------------------


def log_out(responses, sleeps: list[float]):
    calls: list[httpx.Request] = []
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        status, body = item
        return httpx.Response(status, json=body)

    hosted_log_out(TOKEN, transport=httpx.MockTransport(handler), sleep=sleeps.append)
    return calls


def test_log_out_success_on_ok_true() -> None:
    sleeps: list[float] = []
    calls = log_out([(200, {"ok": True, "result": True})], sleeps)
    assert [call.method for call in calls] == ["POST"]
    assert str(calls[0].url) == f"https://api.telegram.org/bot{TOKEN}/logOut"
    assert sleeps == []


def test_log_out_treats_logged_out_as_success() -> None:
    sleeps: list[float] = []
    calls = log_out([(400, {"ok": False, "error_code": 400, "description": "Logged out"})], sleeps)
    assert len(calls) == 1 and sleeps == []


def test_log_out_401_is_fatal_and_never_leaks_the_token() -> None:
    with pytest.raises(TokenRejected) as caught:
        log_out([(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})], [])
    assert TOKEN not in str(caught.value) and TOKEN not in repr(caught.value)


def test_log_out_retries_429_5xx_network_and_other_400_with_the_backoff() -> None:
    sleeps: list[float] = []
    calls = log_out([
        (429, {"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 3"}),
        (502, {"ok": False}),
        httpx.ConnectError("down"),
        (400, {"ok": False, "error_code": 400, "description": "Bad Request: something else"}),
        (500, {"ok": False}),
        (500, {"ok": False}),
        (200, {"ok": True, "result": True}),
    ], sleeps)
    assert len(calls) == 7
    assert sleeps == [5, 10, 20, 40, 60, 60]


def test_log_out_network_error_text_is_not_logged(caplog) -> None:
    with caplog.at_level(logging.DEBUG):
        log_out([httpx.ConnectError(f"boom {TOKEN}"), (200, {"ok": True, "result": True})], [])
    assert TOKEN not in caplog.text


# ---- reachability ----------------------------------------------------------------------


class WallClock:
    def __init__(self) -> None:
        self.now = 5_000.0

    def __call__(self) -> float:
        return self.now


async def test_reachability_fresh_then_stale() -> None:
    wall = WallClock()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"location": "https://elsewhere.example/"})

    reach = Reachability(wall_time=wall, transport=httpx.MockTransport(handler))
    assert not reach.fresh()  # nothing observed yet
    await reach.check_once()
    assert reach.fresh()  # any HTTP status, redirect not followed
    assert len(requests) == 1
    assert requests[0].method == "HEAD" and str(requests[0].url) == "https://api.telegram.org/"
    assert "authorization" not in requests[0].headers
    wall.now += 89
    assert reach.fresh()
    wall.now += 1
    assert not reach.fresh()  # 90 s old


async def test_reachability_failure_keeps_the_last_success_only() -> None:
    wall = WallClock()
    outcomes: list[object] = [httpx.Response(200), httpx.ConnectTimeout("slow")]

    def handler(request: httpx.Request) -> httpx.Response:
        item = outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    reach = Reachability(wall_time=wall, transport=httpx.MockTransport(handler))
    await reach.check_once()
    wall.now += 60
    await reach.check_once()  # failure is swallowed
    assert reach.fresh()
    wall.now += 40
    assert not reach.fresh()


async def test_reachability_loop_checks_every_thirty_seconds() -> None:
    wall = WallClock()
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(204)

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= 2:
            raise asyncio_cancelled()

    def asyncio_cancelled() -> BaseException:
        import asyncio
        return asyncio.CancelledError()

    reach = Reachability(wall_time=wall, transport=httpx.MockTransport(handler), sleep=sleep)
    with pytest.raises(BaseException):
        await reach.run()
    assert sleeps == [30.0, 30.0]
    assert reach.fresh()


def test_require_running_after_an_early_exit_logs_the_line_and_holds_the_floor(fake_server: Path, caplog) -> None:
    server, clock = make_server(fake_server)
    server.start()
    (fake_server / "openmedia-bot-api" / "exit_now").write_text("")
    for _ in range(500):
        if server.exit_code() is not None:
            break
        import time
        time.sleep(0.01)
    clock.now += 10
    with caplog.at_level(logging.INFO, logger="openmedia"), pytest.raises(BotApiServerError):
        server.require_running()
    assert caplog.text.count("openmedia: bot api server exited (code 7)") == 1
    assert clock.now - server.started_at >= 60.0


def test_require_running_is_silent_while_the_child_lives(fake_server: Path, caplog) -> None:
    server, _clock = make_server(fake_server)
    server.start()
    try:
        server.require_running()
    finally:
        server.stop()
    assert "bot api server" not in caplog.text


@pytest.mark.parametrize("status", [401, 404])
def test_log_out_401_and_404_are_fatal_without_retry(status: int) -> None:
    class NoRetry(list):
        def append(self, item):
            raise AssertionError("retried")

    sleeps = NoRetry()
    with pytest.raises(TokenRejected):
        log_out([(status, {"ok": False, "description": "Unauthorized" if status == 401 else "Not Found"})], sleeps)
    assert sleeps == []
