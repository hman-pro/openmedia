"""Bot API calls never expose the token (FR-026)."""
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/updater"))
from openmedia_updater.telegram import Telegram, TelegramError  # noqa: E402

TOKEN = "987654321:SENTINEL-token-must-never-appear-anywhere_x"


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def token_file(tmp_path):
    path = tmp_path / "token"
    path.write_text(TOKEN + "\r\n")
    return path


def test_send_posts_plain_json_to_the_chat(token_file):
    seen = []

    def opener(request, timeout):
        seen.append((request.full_url, request.get_method(), json.loads(request.data), timeout))
        return Response(b'{"ok":true,"result":{}}')
    Telegram(lambda: token_file, opener).send(12345, "hello")
    url, method, body, timeout = seen[0]
    assert url == "https://api.telegram.org/bot" + TOKEN + "/sendMessage"
    assert method == "POST" and timeout == 10
    assert body == {"chat_id": 12345, "text": "hello", "disable_web_page_preview": True}


def test_probe_uses_get_me_which_never_reads_updates(token_file):
    urls = []

    def opener(request, timeout):
        urls.append(request.full_url)
        return Response(b'{"ok":true,"result":{}}')
    assert Telegram(lambda: token_file, opener).probe() is True
    assert urls[0].endswith("/getMe")


@pytest.mark.parametrize("failure,kind", [
    (urllib.error.HTTPError("https://api.telegram.org/bot" + TOKEN + "/x", 401, "Unauthorized", {}, None), "unauthorized"),
    (urllib.error.HTTPError("https://api.telegram.org/bot" + TOKEN + "/x", 403, "Forbidden", {}, None), "rejected"),
    (urllib.error.URLError("https://api.telegram.org/bot" + TOKEN), "unreachable"),
    (TimeoutError(TOKEN), "unreachable"),
])
def test_failures_carry_a_fixed_kind_and_no_token(token_file, failure, kind):
    def opener(request, timeout):
        raise failure
    telegram = Telegram(lambda: token_file, opener)
    with pytest.raises(TelegramError) as info:
        telegram.send(1, "x")
    assert info.value.kind == kind
    assert TOKEN not in str(info.value) and TOKEN not in repr(info.value)
    assert info.value.__suppress_context__ and info.value.__cause__ is None
    assert TOKEN not in repr(telegram)
    assert telegram.probe() is False


def test_a_not_ok_answer_is_a_rejection(token_file):
    with pytest.raises(TelegramError, match="rejected"):
        Telegram(lambda: token_file, lambda r, timeout: Response(b'{"ok":false}')).send(1, "x")


@pytest.mark.parametrize("content", ["", "not a token\n", TOKEN + "\n\n"])
def test_a_malformed_token_file_is_refused_without_a_call(tmp_path, content):
    path = tmp_path / "token"
    path.write_text(content)
    called = []
    with pytest.raises(TelegramError, match="token_malformed"):
        Telegram(lambda: path, lambda r, timeout: called.append(r)).send(1, "x")
    assert called == []


def test_an_unreadable_token_file_is_refused(tmp_path):
    with pytest.raises(TelegramError, match="token_unreadable"):
        Telegram(lambda: tmp_path / "missing", lambda r, timeout: None).send(1, "x")
