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
        self.last_reachable = 0.0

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

    def require_running(self) -> None:
        pass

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


# ---- review fixes (I2, I3, M1-M5) -----------------------------------------------------------


class StubServer(FakeServer):
    """FakeServer plus the pre-application liveness check poll_local makes."""

    def __init__(self, events: list[str], *, dead: bool = False, exit_value: int | None = None) -> None:
        super().__init__(events)
        self.dead = dead
        self.exit_value = exit_value

    def require_running(self) -> None:
        self.events.append("require_running")
        if self.dead:
            raise BotApiServerError("bot api server exited before polling")

    async def watch(self, **kwargs: Any) -> int | None:
        if self.exit_value is not None:
            return self.exit_value
        return await super().watch(**kwargs)


async def test_production_delivery_passes_local_mode_to_deliver_media(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    async def fake_deliver(bot, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(status=SimpleNamespace(value="failed"), actual_bytes=0, error_category=None)

    monkeypatch.setattr(runtime, "deliver_media", fake_deliver)
    for settings, expected in ((local_settings(tmp_path), True), (hosted_settings(tmp_path), False)):
        application, _registry = runtime.build_application(settings)
        callbacks = application.bot_data["openmedia_callbacks"]
        request = SimpleNamespace(work_directory=tmp_path, processing_deadline=1e12, metadata=None)
        monkeypatch.setattr(callbacks, "observe", lambda *a, **k: None)
        monkeypatch.setattr(callbacks, "terminal", lambda *a, **k: None)
        await callbacks.deliver(request, SimpleNamespace())
        assert seen["local_mode"] is expected


async def test_server_exit_raises_sigterm_and_records_the_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    settings = local_settings(tmp_path)
    settings.hosted_work_dir.mkdir(parents=True)
    raised: list[int] = []
    monkeypatch.setattr(runtime.signal, "raise_signal", raised.append)
    application, _registry = runtime.build_application(
        settings, reachability=Reachability(), server=StubServer([], exit_value=3))
    monkeypatch.setattr(runtime, "_publish_profile", lambda *a, **k: asyncio.sleep(0))
    monkeypatch.setattr(Reachability, "check_once", lambda self: asyncio.sleep(0))
    monkeypatch.setattr(Reachability, "run", lambda self: asyncio.Event().wait())
    await application.post_init(application)
    await application.bot_data["openmedia_server_watch"]
    assert raised == [signal.SIGTERM]
    assert application.bot_data[runtime.SERVER_EXIT_KEY] == 3
    await application.post_shutdown(application)


async def test_register_handlers_gets_the_effective_cap_and_mode(tmp_path: Path) -> None:
    replies: list[str] = []

    class Message:
        async def reply_text(self, text: str) -> None:
            replies.append(text)

    update = SimpleNamespace(effective_message=Message())
    for settings, figure in ((local_settings(tmp_path), "512 MB"), (hosted_settings(tmp_path), "50 MB")):
        application, _registry = runtime.build_application(settings)
        handler = next(h for group in application.handlers.values() for h in group
                       if getattr(h, "commands", None) == frozenset({"help"}))
        await handler.callback(update, None)
        assert figure in replies[-1]


async def test_profile_publication_gets_the_effective_cap_and_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    seen: list[tuple[Any, ...]] = []

    async def record(bot, cap, mode):
        seen.append((cap, mode))

    monkeypatch.setattr(runtime, "publish_profile", record)
    settings = local_settings(tmp_path)
    settings.hosted_work_dir.mkdir(parents=True)
    application, _registry = runtime.build_application(settings)
    await application.post_init(application)
    await application.bot_data["openmedia_profile"]
    assert seen == [(settings.max_file_bytes, DeliveryMode.LOCAL)]
    assert settings.max_file_bytes == 536_870_912
    await application.post_shutdown(application)


def test_poll_local_removes_a_stale_health_file_before_anything_else(tmp_path: Path, monkeypatch) -> None:
    settings = local_settings(tmp_path)
    settings.health_path.parent.mkdir(parents=True)
    settings.health_path.write_text('{"ready":true}')
    monkeypatch.setattr(runtime, "BotApiServer", lambda *a, **k: FakeServer([], fail=True))
    with pytest.raises(BotApiServerError):
        runtime.poll_local(settings, [])
    assert not settings.health_path.exists()


def test_server_dead_before_the_application_is_built_fails_the_start(tmp_path: Path, monkeypatch) -> None:
    events: list[str] = []
    stub_runtime(monkeypatch, local_settings(tmp_path))
    monkeypatch.setattr(runtime, "BotApiServer", lambda *a, **k: StubServer(events, dead=True))
    monkeypatch.setattr(runtime, "hosted_log_out", lambda *a, **k: events.append("logOut"))
    monkeypatch.setattr(runtime, "build_application", lambda *a, **k: pytest.fail("must not build"))
    assert runtime.main([]) == 1
    assert events == ["server.start", "logOut", "require_running", "server.stop"]


def test_unwritable_local_work_dir_is_a_configuration_error(tmp_path: Path, monkeypatch, capsys) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("")
    settings = local_settings(tmp_path, OPENMEDIA_LOCAL_WORK_DIR=str(blocker / "work"))
    with pytest.raises(runtime.ConfigError, match="OPENMEDIA_LOCAL_WORK_DIR is not writable"):
        runtime.validate_local_runtime(settings)
    monkeypatch.setattr(runtime.Settings, "from_env", lambda: settings)
    assert runtime.main(["--check-config"]) == 2
    assert "OPENMEDIA_LOCAL_WORK_DIR is not writable" in capsys.readouterr().err


class ClockedReachability:
    def __init__(self, last: float) -> None:
        self.last_reachable = last

    def fresh(self) -> bool:
        return True  # inside the 90 s window


async def test_local_health_goes_stale_ninety_seconds_after_the_last_reachability_success(
    tmp_path: Path, fake_api: FakeLocalBotApi,
) -> None:
    settings = local_settings(tmp_path)
    settings.hosted_work_dir.mkdir(parents=True)
    now = [1000.0]
    reach = ClockedReachability(1000.0)
    application, _registry = runtime.build_application(settings, reachability=reach)
    health = application.bot_data["openmedia_health"]
    health.wall_time = lambda: now[0]
    await application.bot.initialize()
    try:
        await application.bot.get_updates(timeout=0)
        now[0] = 1060.0  # polls go on while Telegram is unreachable, still inside the window
        await application.bot.get_updates(timeout=0)
        now[0] = 1089.0
        health.write()
        assert runtime.check_runtime_health(settings.health_path, wall_time=lambda: now[0])[0] is True
        now[0] = 1090.0
        health.write()
        assert runtime.check_runtime_health(settings.health_path, wall_time=lambda: now[0]) == (
            False, "last successful poll is stale")
    finally:
        await application.bot.shutdown()


def test_shutdown_budget_fits_the_compose_grace() -> None:
    from openmedia.bot_api_server import TERMINATE_GRACE_SECONDS
    assert TERMINATE_GRACE_SECONDS == 1.0
    ptb = runtime.SHUTDOWN_WORK_SECONDS + runtime.SHUTDOWN_KILL_SECONDS + runtime.SHUTDOWN_STOP_SECONDS
    # server.stop(): SIGTERM wait, then SIGKILL wait, one grace each.
    assert ptb + 2 * TERMINATE_GRACE_SECONDS < 30
