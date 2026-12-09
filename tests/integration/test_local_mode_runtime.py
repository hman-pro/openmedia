"""Feature 011 T007: local-mode wiring in the process entry point (contracts "Server child"/"Health")."""

from __future__ import annotations

import signal
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import openmedia.__main__ as runtime
import openmedia.bot_api_server as server_module
from openmedia.bot_api_server import BotApiServerError, Reachability, TokenRejected
from openmedia.config import DeliveryMode, Settings
from tests.integration.fake_bot_api import FakeLocalBotApi

pytestmark = pytest.mark.loopback

TOKEN = "123456789:local-mode-token-value"
API_ID = "1234567"
API_HASH = "0123456789abcdef0123456789abcdef"


def local_settings(tmp_path: Path, **extra: str) -> Settings:
    api = tmp_path / "api"
    api.mkdir(exist_ok=True)
    (api / "api_id").write_text(API_ID)
    (api / "api_hash").write_text(API_HASH)
    return Settings.from_env({
        "TELEGRAM_BOT_TOKEN": TOKEN, "OPENMEDIA_TELEGRAM_API_DIR": str(api),
        "OPENMEDIA_WORK_DIR": str(tmp_path / "tmpfs"), "OPENMEDIA_LOCAL_WORK_DIR": str(tmp_path / "volume"),
        **extra})


def hosted_settings(tmp_path: Path) -> Settings:
    return Settings.from_env({
        "TELEGRAM_BOT_TOKEN": TOKEN, "OPENMEDIA_TELEGRAM_API_DIR": str(tmp_path / "none"),
        "OPENMEDIA_WORK_DIR": str(tmp_path / "tmpfs")})


@pytest.fixture
def fake_api(monkeypatch: pytest.MonkeyPatch):
    api = FakeLocalBotApi().start()
    monkeypatch.setattr(server_module, "PORT", api.port)
    yield api
    api.stop()


class FreshReachability:
    def __init__(self, fresh: bool) -> None:
        self._fresh = fresh

    def fresh(self) -> bool:
        return self._fresh


# ---- the bot talks to the local server ---------------------------------------------------


async def test_local_application_polls_the_fake_server_and_health_needs_fresh_reachability(
    tmp_path: Path, fake_api: FakeLocalBotApi,
) -> None:
    settings = local_settings(tmp_path)
    settings.hosted_work_dir.mkdir(parents=True)
    reach = FreshReachability(False)
    application, _registry = runtime.build_application(settings, reachability=reach)
    bot = application.bot
    assert bot.local_mode is True
    assert bot.base_url == f"http://127.0.0.1:{fake_api.port}/bot{TOKEN}"
    assert bot.base_file_url == f"http://127.0.0.1:{fake_api.port}/file/bot{TOKEN}"
    health = application.bot_data["openmedia_health"]
    assert health.path == settings.health_path == tmp_path / "tmpfs" / ".openmedia-health.json"
    await bot.initialize()
    try:
        await bot.get_updates(timeout=0)
        assert "getUpdates" in fake_api.methods()
        assert health.ready is False  # stale reachability: the poll does not count
        reach._fresh = True
        await bot.get_updates(timeout=0)
        assert health.ready is True and health.last_poll is not None
    finally:
        await bot.shutdown()


async def test_hosted_application_is_unchanged(tmp_path: Path) -> None:
    settings = hosted_settings(tmp_path)
    application, _registry = runtime.build_application(settings)
    bot = application.bot
    assert bot.local_mode is False
    assert bot.base_url == f"https://api.telegram.org/bot{TOKEN}"
    assert application.bot_data["openmedia_health"].path == tmp_path / "tmpfs" / ".openmedia-health.json"
    assert "openmedia_reachability" not in application.bot_data


# ---- start-up order ----------------------------------------------------------------------


class FakeServer:
    def __init__(self, events: list[str], *, fail: bool = False) -> None:
        self.events = events
        self.fail = fail
        self.stopped = False

    def start(self) -> None:
        self.events.append("server.start")
        if self.fail:
            raise BotApiServerError("did not become ready")

    def stop(self) -> None:
        self.events.append("server.stop")
        self.stopped = True

    async def watch(self, **kwargs: Any) -> int | None:
        import asyncio
        await asyncio.Event().wait()


def test_start_order_is_server_then_log_out_then_polling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = local_settings(tmp_path)
    events: list[str] = []
    seen: dict[str, Any] = {}

    def factory(credential, **kwargs):
        seen["credential"] = credential
        seen["tmp_dir"] = kwargs["tmp_dir"]
        return FakeServer(events)

    def log_out(token, **kwargs):
        seen["token"] = token
        events.append("logOut")

    class App:
        bot_data: dict[str, Any] = {}

        def run_polling(self, **kwargs: Any) -> None:
            events.append("polling")

    def build(settings, **kwargs):
        events.append("build")
        seen["build_kwargs"] = kwargs
        return App(), None

    stub_runtime(monkeypatch, settings)
    monkeypatch.setattr(runtime, "BotApiServer", factory)
    monkeypatch.setattr(runtime, "hosted_log_out", log_out)
    monkeypatch.setattr(runtime, "build_application", build)
    assert runtime.main([]) == 0
    assert events == ["server.start", "logOut", "build", "polling", "server.stop"]
    assert seen["token"] == TOKEN
    assert seen["credential"] == settings.telegram_api
    assert seen["tmp_dir"] == tmp_path  # the parent of the tmpfs OPENMEDIA_WORK_DIR
    assert isinstance(seen["build_kwargs"]["reachability"], Reachability)
    assert seen["build_kwargs"]["server"] is not None


def stub_runtime(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setattr(runtime.Settings, "from_env", lambda: settings)
    monkeypatch.setattr(runtime, "validate_local_runtime", lambda s: None)
    monkeypatch.setattr(runtime, "configure_logging", lambda s: None)
    monkeypatch.setattr(runtime, "configure_diagnostics", lambda s: (lambda: None))
    monkeypatch.setattr(runtime, "sweep_work_directories", lambda *a, **k: [])


def test_server_that_never_starts_ends_with_failure_and_never_logs_out(tmp_path: Path, monkeypatch) -> None:
    events: list[str] = []
    stub_runtime(monkeypatch, local_settings(tmp_path))
    monkeypatch.setattr(runtime, "BotApiServer", lambda *a, **k: FakeServer(events, fail=True))
    monkeypatch.setattr(runtime, "hosted_log_out", lambda *a, **k: events.append("logOut"))
    monkeypatch.setattr(runtime, "build_application", lambda *a, **k: pytest.fail("must not build"))
    assert runtime.main([]) == 1
    assert "logOut" not in events and events[-1] == "server.stop"


def test_rejected_token_stops_the_server_and_exits_one(tmp_path: Path, monkeypatch, capsys) -> None:
    events: list[str] = []
    stub_runtime(monkeypatch, local_settings(tmp_path))
    monkeypatch.setattr(runtime, "BotApiServer", lambda *a, **k: FakeServer(events))

    def reject(*a, **k):
        raise TokenRejected("telegram rejected the bot token")

    monkeypatch.setattr(runtime, "hosted_log_out", reject)
    monkeypatch.setattr(runtime, "build_application", lambda *a, **k: pytest.fail("must not build"))
    assert runtime.main([]) == 1
    assert events == ["server.start", "server.stop"]
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err


def test_hosted_mode_never_starts_a_server(tmp_path: Path, monkeypatch) -> None:
    ran: list[str] = []

    class App:
        def run_polling(self, **kwargs: Any) -> None:
            ran.append("polling")

    stub_runtime(monkeypatch, hosted_settings(tmp_path))
    monkeypatch.setattr(runtime, "BotApiServer", lambda *a, **k: pytest.fail("hosted mode must not start a server"))
    monkeypatch.setattr(runtime, "hosted_log_out", lambda *a, **k: pytest.fail("hosted mode must not log out"))
    monkeypatch.setattr(runtime, "build_application", lambda settings: (App(), None))
    assert runtime.main([]) == 0
    assert ran == ["polling"]


def test_unrequested_server_exit_makes_the_process_fail(tmp_path: Path, monkeypatch) -> None:
    events: list[str] = []
    stub_runtime(monkeypatch, local_settings(tmp_path))
    monkeypatch.setattr(runtime, "BotApiServer", lambda *a, **k: FakeServer(events))
    monkeypatch.setattr(runtime, "hosted_log_out", lambda *a, **k: None)

    class App:
        bot_data: dict[str, Any] = {}

        def run_polling(self, **kwargs: Any) -> None:
            self.bot_data[runtime.SERVER_EXIT_KEY] = 3  # what the watcher records before SIGTERM

    monkeypatch.setattr(runtime, "build_application", lambda settings, **k: (App(), None))
    assert runtime.main([]) == 1


# ---- check-config ------------------------------------------------------------------------


def test_check_config_prints_the_delivery_line_and_needs_the_server_binary(tmp_path: Path, monkeypatch, capsys) -> None:
    settings = local_settings(tmp_path)
    monkeypatch.setattr(runtime.Settings, "from_env", lambda: settings)
    monkeypatch.setattr(runtime, "BotApiServer", lambda *a, **k: pytest.fail("check-config must not start it"))
    monkeypatch.setattr(runtime, "hosted_log_out", lambda *a, **k: pytest.fail("check-config must not log out"))
    monkeypatch.setattr(runtime, "build_application", lambda *a, **k: pytest.fail("must not poll"))
    monkeypatch.setattr(runtime.importlib.util, "find_spec", lambda name: object())

    def which(name: str) -> str | None:
        return None if name == "telegram-bot-api" else f"/usr/bin/{name}"

    monkeypatch.setattr(runtime.shutil, "which", which)
    assert runtime.main(["--check-config"]) == 2
    assert "telegram-bot-api" in capsys.readouterr().err
    monkeypatch.setattr(runtime.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert runtime.main(["--check-config"]) == 0
    out = capsys.readouterr().out
    assert "delivery=local (max 536870912 bytes)" in out
    assert TOKEN not in out and API_HASH not in out and API_ID not in out


def test_hosted_check_config_prints_the_hosted_delivery_line_and_does_not_need_the_server(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    settings = hosted_settings(tmp_path)
    monkeypatch.setattr(runtime.Settings, "from_env", lambda: settings)
    monkeypatch.setattr(runtime.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(runtime.shutil, "which", lambda name: None if name == "telegram-bot-api" else f"/usr/bin/{name}")
    assert runtime.main(["--check-config"]) == 0
    assert "delivery=hosted (max 50000000 bytes)" in capsys.readouterr().out


def test_healthcheck_reads_the_health_path_in_local_mode(tmp_path: Path, monkeypatch, capsys) -> None:
    settings = local_settings(tmp_path)
    settings.hosted_work_dir.mkdir(parents=True)
    health = runtime.RuntimeHealth(settings.health_path)
    health.record_successful_poll()
    monkeypatch.setattr(runtime.Settings, "from_env", lambda: settings)
    assert runtime.main(["--healthcheck"]) == 0
