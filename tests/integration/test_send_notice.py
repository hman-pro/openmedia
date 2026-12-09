"""Feature 011 T014: ``--send-notice <chat_id>`` for the updater (contracts "--send-notice")."""

from __future__ import annotations

import io
import json
from pathlib import Path
from urllib.parse import parse_qs

import pytest
from telegram.error import NetworkError

import openmedia.__main__ as runtime
import openmedia.bot_api_server as server_module
from openmedia.config import Settings
from tests.conftest import FakeTelegramTransport
from tests.integration.fake_bot_api import FakeLocalBotApi

TOKEN = "123456789:notice-token-value"
API_ID = "1234567"
API_HASH = "0123456789abcdef0123456789abcdef"
CHAT_ID = -1001234567890
TEXT = "Updated to preview.11. Details: ok"


def settings_for(tmp_path: Path, *, local: bool) -> Settings:
    api = tmp_path / "api"
    api.mkdir(exist_ok=True)
    if local:
        (api / "api_id").write_text(API_ID)
        (api / "api_hash").write_text(API_HASH)
    return Settings.from_env({"TELEGRAM_BOT_TOKEN": TOKEN, "OPENMEDIA_TELEGRAM_API_DIR": str(api),
        "OPENMEDIA_WORK_DIR": str(tmp_path / "tmpfs"), "OPENMEDIA_LOCAL_WORK_DIR": str(tmp_path / "vol")})


def feed(monkeypatch: pytest.MonkeyPatch, settings: Settings, data: bytes) -> None:
    monkeypatch.setattr(runtime.Settings, "from_env", lambda: settings)
    monkeypatch.setattr("sys.stdin", type("In", (), {"buffer": io.BytesIO(data)})())


def fields_of(body: bytes) -> dict:
    try:
        return json.loads(body)
    except ValueError:
        return {key: values[0] for key, values in parse_qs(body.decode()).items()}


@pytest.mark.loopback
def test_local_mode_posts_to_the_loopback_server_and_prints_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = FakeLocalBotApi().start()
    try:
        monkeypatch.setattr(server_module, "PORT", api.port)
        feed(monkeypatch, settings_for(tmp_path, local=True), TEXT.encode())
        monkeypatch.setattr(runtime, "BotApiServer", lambda *a, **k: pytest.fail("must not start a server"))
        monkeypatch.setattr(runtime, "hosted_log_out", lambda *a, **k: pytest.fail("must not log out"))
        monkeypatch.setattr(runtime, "check_runtime_health", lambda *a, **k: (True, "healthy"))
        assert runtime.main(["--send-notice", str(CHAT_ID)]) == 0
        assert api.methods() == ["sendMessage"]  # no getMe, no logOut
        [(path, body)] = api.calls("sendMessage")
    finally:
        api.stop()
    assert path == f"/bot{TOKEN}/sendMessage"
    fields = fields_of(body)
    assert str(fields["chat_id"]) == str(CHAT_ID) and fields["text"] == TEXT
    assert "parse_mode" not in fields
    preview = fields["link_preview_options"]
    assert (json.loads(preview) if isinstance(preview, str) else preview) == {"is_disabled": True}
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_hosted_mode_posts_to_the_hosted_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    transport = FakeTelegramTransport()
    monkeypatch.setattr(runtime, "HTTPXRequest", lambda *a, **k: transport)
    feed(monkeypatch, settings_for(tmp_path, local=False), TEXT.encode())
    assert runtime.main(["--send-notice", str(CHAT_ID)]) == 0
    [call] = transport.calls
    assert call.url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert call.parameters["text"] == TEXT and call.parameters["chat_id"] == CHAT_ID
    assert capsys.readouterr().out == ""


def run_failing(monkeypatch, tmp_path, data: bytes, capsys, *, local: bool = False, transport=None):
    transport = transport or FakeTelegramTransport()
    monkeypatch.setattr(runtime, "HTTPXRequest", lambda *a, **k: transport)
    feed(monkeypatch, settings_for(tmp_path, local=local), data)
    code = runtime.main(["--send-notice", str(CHAT_ID)])
    captured = capsys.readouterr()
    return code, captured, transport


def test_stdin_over_4096_bytes_is_refused_before_any_request(tmp_path, monkeypatch, capsys) -> None:
    code, captured, transport = run_failing(monkeypatch, tmp_path, b"a" * 4097, capsys)
    assert code == 1 and transport.calls == []
    assert captured.out == ""
    assert captured.err == "openmedia: notice not sent (NoticeTooLarge)\n"


def test_exactly_4096_bytes_is_accepted(tmp_path, monkeypatch, capsys) -> None:
    code, _captured, transport = run_failing(monkeypatch, tmp_path, b"a" * 4096, capsys)
    assert code == 0 and len(transport.calls) == 1


@pytest.mark.parametrize(("data", "error"), [(b"\xff\xfe", "UnicodeDecodeError"), (b"  \n", "EmptyNotice")])
def test_unusable_text_is_refused(tmp_path, monkeypatch, capsys, data: bytes, error: str) -> None:
    code, captured, transport = run_failing(monkeypatch, tmp_path, data, capsys)
    assert code == 1 and transport.calls == []
    assert captured.err == f"openmedia: notice not sent ({error})\n"


def test_telegram_failure_prints_only_the_error_type(tmp_path, monkeypatch, capsys) -> None:
    class Failing(FakeTelegramTransport):
        async def do_request(self, *args, **kwargs):
            raise NetworkError(f"boom {TOKEN} {CHAT_ID} {TEXT}")

    code, captured, _ = run_failing(monkeypatch, tmp_path, TEXT.encode(), capsys, transport=Failing())
    assert code == 1
    assert captured.out == ""
    assert captured.err == "openmedia: notice not sent (NetworkError)\n"
    assert TOKEN not in captured.err and str(CHAT_ID) not in captured.err and TEXT not in captured.err


def test_bad_telegram_answer_is_a_failure_too(tmp_path, monkeypatch, capsys) -> None:
    transport = FakeTelegramTransport()
    transport.queue_error("sendMessage", "Forbidden: bot was blocked", status_code=403)
    code, captured, _ = run_failing(monkeypatch, tmp_path, TEXT.encode(), capsys, transport=transport)
    assert code == 1 and captured.err == "openmedia: notice not sent (Forbidden)\n"


def test_configuration_error_exits_two_without_reading_stdin(tmp_path, monkeypatch, capsys) -> None:
    def broken():
        from openmedia.config import ConfigError
        raise ConfigError("TELEGRAM_API: api_id is present but api_hash is missing")

    monkeypatch.setattr(runtime.Settings, "from_env", broken)
    assert runtime.main(["--send-notice", str(CHAT_ID)]) == 2
    assert "TELEGRAM_API" in capsys.readouterr().err


def test_chat_id_must_be_an_integer(capsys) -> None:
    with pytest.raises(SystemExit) as caught:
        runtime.main(["--send-notice", "not-a-number"])
    assert caught.value.code == 2


def run_local_notice(monkeypatch, tmp_path, capsys, healthy: bool, transport=None):
    settings = settings_for(tmp_path, local=True)
    feed(monkeypatch, settings, TEXT.encode())
    monkeypatch.setattr(runtime, "check_runtime_health",
        lambda path, **k: (healthy, "healthy" if healthy else "polling is not ready"))
    return runtime.main(["--send-notice", str(CHAT_ID)])


def test_local_notice_is_refused_until_the_bot_is_polling(tmp_path, monkeypatch, capsys) -> None:
    async def post(*a, **k):
        raise AssertionError("must not contact the server before the hosted logOut has happened")

    monkeypatch.setattr(runtime, "_post_notice", post)
    assert run_local_notice(monkeypatch, tmp_path, capsys, healthy=False) == 1
    assert capsys.readouterr().err.strip() == "openmedia: notice not sent (BotNotReady)"


def test_local_notice_is_sent_once_health_is_good(tmp_path, monkeypatch, capsys) -> None:
    sent: list[int] = []

    async def post(settings, chat_id, text):
        sent.append(chat_id)

    monkeypatch.setattr(runtime, "_post_notice", post)
    assert run_local_notice(monkeypatch, tmp_path, capsys, healthy=True) == 0
    assert sent == [CHAT_ID]


def test_hosted_notice_does_not_consult_health(tmp_path, monkeypatch, capsys) -> None:
    sent: list[int] = []

    async def post(settings, chat_id, text):
        sent.append(chat_id)

    monkeypatch.setattr(runtime, "_post_notice", post)
    monkeypatch.setattr(runtime, "check_runtime_health", lambda *a, **k: pytest.fail("hosted ignores health"))
    feed(monkeypatch, settings_for(tmp_path, local=False), TEXT.encode())
    assert runtime.main(["--send-notice", str(CHAT_ID)]) == 0
    assert sent == [CHAT_ID]
