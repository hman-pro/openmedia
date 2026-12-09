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


# ------------------------------------------------------------------ local mode (011 T015)

from openmedia_updater import telegram as telegram_module  # noqa: E402
from openmedia_updater.compose import Deployment  # noqa: E402


class Recorder:
    def __init__(self, outcome=None):
        self.requests = []
        self.outcome = outcome

    def __call__(self, request, timeout):
        self.requests.append((request.get_method(), request.full_url, timeout, request.data))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return Response(b"")


class Runs:
    def __init__(self, code=0):
        self.code = code
        self.calls = []

    def __call__(self, argv, env, **kwargs):
        self.calls.append((argv, env, kwargs))
        return self.code, ""


def local_deployment(tmp_path, *names, runner=None):
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    (deploy / "deploy.env").write_text("OPENMEDIA_IMAGE=x\nOPENMEDIA_TOKEN_FILE=" + str(tmp_path / "no-token") + "\n")
    (deploy / "compose.yaml").write_text("")
    if names:
        (deploy / "telegram-api").mkdir()
    for name in names:
        (deploy / "telegram-api" / name).write_text("secret\n")
    return Deployment(deploy, runner=runner or Runs())


@pytest.mark.parametrize("names,expected", [((), False), (("api_id",), True), (("api_hash",), True),
                                            (("api_id", "api_hash"), True), (("other",), False)])
def test_either_credential_file_triggers_local_mode(tmp_path, names, expected):
    assert local_deployment(tmp_path, *names).local_mode() is expected


def test_a_dangling_symlink_still_counts_and_nothing_is_opened(tmp_path):
    deployment = local_deployment(tmp_path)
    (deployment.deploy_dir / "telegram-api").mkdir()
    (deployment.deploy_dir / "telegram-api" / "api_hash").symlink_to(tmp_path / "nowhere")
    assert deployment.local_mode() is True


def test_local_mode_is_checked_on_every_operation(tmp_path, token_file):
    deployment = local_deployment(tmp_path)
    rec = Recorder()
    telegram = Telegram(lambda: token_file, rec, deployment=deployment)
    telegram.probe()
    assert TOKEN in rec.requests[0][1]
    (deployment.deploy_dir / "telegram-api").mkdir()
    (deployment.deploy_dir / "telegram-api" / "api_id").write_text("1")
    telegram.probe()
    assert rec.requests[1][:2] == ("HEAD", "https://api.telegram.org/")


def test_local_probe_is_a_tokenless_head_with_a_ten_second_timeout(tmp_path):
    rec = Recorder()
    deployment = local_deployment(tmp_path, "api_id")
    assert Telegram(lambda: tmp_path / "no-token", rec, deployment=deployment).probe() is True
    assert rec.requests == [("HEAD", "https://api.telegram.org/", 10, None)]


@pytest.mark.parametrize("code", [200, 301, 302, 404, 403, 500])
def test_any_http_status_is_reachable(tmp_path, code):
    err = urllib.error.HTTPError("https://api.telegram.org/", code, "x", {}, None)
    deployment = local_deployment(tmp_path, "api_hash")
    assert Telegram(lambda: tmp_path / "no-token", Recorder(err), deployment=deployment).probe() is True


@pytest.mark.parametrize("failure", [urllib.error.URLError("down"), TimeoutError(), OSError("x")])
def test_a_network_failure_is_unreachable(tmp_path, failure):
    deployment = local_deployment(tmp_path, "api_id")
    assert Telegram(lambda: tmp_path / "no-token", Recorder(failure), deployment=deployment).probe() is False


def test_the_default_local_opener_ignores_proxies_and_never_follows_redirects(monkeypatch):
    monkeypatch.setenv("http_proxy", "http://proxy.invalid:3128")
    monkeypatch.setenv("https_proxy", "http://proxy.invalid:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    opener = telegram_module._build_local_opener()
    import urllib.request
    proxies = [h for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)]
    # An empty ProxyHandler registers no handler at all; the point is that no env proxy handler exists.
    assert all(not h.proxies for h in proxies)
    assert not any(getattr(h, "proxies", None) for h in opener.handlers)
    assert [type(h).__name__ for h in opener.handlers].count("ProxyHandler") == 0
    redirect = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
    request = urllib.request.Request("https://api.telegram.org/", method="HEAD")
    assert all(h.redirect_request(request, None, 302, "Found", {}, "https://elsewhere/") is None for h in redirect)


def test_local_send_runs_the_notice_through_the_compose_wrapper(tmp_path):
    runs = Runs()
    deployment = local_deployment(tmp_path, "api_id", runner=runs)
    rec = Recorder()
    Telegram(lambda: tmp_path / "no-token", rec, deployment=deployment).send(77, "hello there")
    argv, env, kwargs = runs.calls[0]
    assert argv[:2] == ["docker", "compose"]
    assert argv[8:] == ["exec", "-T", "openmedia", "python", "-m", "openmedia", "--send-notice", "77"]
    assert env == {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}
    assert kwargs == {"stdin": "hello there", "timeout": 30}
    assert rec.requests == []


def test_local_send_failure_is_a_telegram_error(tmp_path):
    deployment = local_deployment(tmp_path, "api_id", runner=Runs(1))
    with pytest.raises(TelegramError) as info:
        Telegram(lambda: tmp_path / "no-token", Recorder(), deployment=deployment).send(1, "x")
    assert info.value.kind == "notice_not_sent"


def test_no_request_carries_the_token_in_local_mode(tmp_path, token_file):
    deployment = local_deployment(tmp_path, "api_id")
    rec = Recorder(urllib.error.HTTPError("https://api.telegram.org/", 404, "x", {}, None))
    telegram = Telegram(lambda: token_file, rec, deployment=deployment)
    telegram.probe()
    telegram.send(1, "x")
    assert rec.requests and all(TOKEN not in url and "/bot" not in url for _, url, _, _ in rec.requests)
    assert all(TOKEN not in str(data) for *_, data in rec.requests)


def test_local_mode_never_reads_the_token_file(tmp_path):
    def exploding():
        raise AssertionError("token file touched")
    deployment = local_deployment(tmp_path, "api_id")
    telegram = Telegram(exploding, Recorder(), deployment=deployment)
    assert telegram.probe() is True
    telegram.send(1, "x")
