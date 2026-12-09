"""Bot API calls with the deployment's own token: ``getMe`` (reachability) and ``sendMessage``.

The token is read from the 008 token file at each call (so a rotation is picked up), lives only
in the request URL built here, and never reaches an exception, ``repr`` or log line. Failures
surface as ``TelegramError`` with a fixed kind; the original exception is suppressed.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

API = "https://api.telegram.org"
_TOKEN = re.compile(r"[0-9]+:[A-Za-z0-9_-]+")
TIMEOUT = 10


class TelegramError(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _build_local_opener() -> urllib.request.OpenerDirector:
    """Local-mode reachability: no proxies from the environment, no redirects followed."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _local_default_open(request: urllib.request.Request, timeout: float) -> Any:
    return _build_local_opener().open(request, timeout=timeout)


def _default_open(request: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - fixed https origin


class Telegram:
    def __init__(self, token_file: Callable[[], Path], opener: Callable[..., Any] = _default_open, *,
                 deployment: Any = None) -> None:
        self._token_file = token_file
        self._open = opener
        # An injected opener serves both modes (controlled tests); the default one differs.
        self._local_open = _local_default_open if opener is _default_open else opener
        self._deployment = deployment

    def _local(self) -> bool:
        """Evaluated on every operation, so adding or removing the credential files switches mode."""
        return self._deployment is not None and self._deployment.local_mode()

    def __repr__(self) -> str:
        return "Telegram()"

    def _token(self) -> str:
        try:
            text = self._token_file().read_text(encoding="ascii")
        except (OSError, ValueError):
            raise TelegramError("token_unreadable") from None
        if text.endswith("\r\n"):
            text = text[:-2]
        elif text.endswith("\n"):
            text = text[:-1]
        if not _TOKEN.fullmatch(text):
            raise TelegramError("token_malformed")
        return text

    def _call(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = API + "/bot" + self._token() + "/" + method
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(url, data=data, method="POST" if data else "GET")
        if data:
            request.add_header("Content-Type", "application/json")
        try:
            with self._open(request, timeout=TIMEOUT) as response:
                body = response.read(1_000_000)
        except urllib.error.HTTPError as exc:
            kind = "unauthorized" if exc.code == 401 else "rejected" if 400 <= exc.code < 500 else "unavailable"
            raise TelegramError(kind) from None
        except (urllib.error.URLError, OSError, TimeoutError, ValueError):
            raise TelegramError("unreachable") from None
        except Exception:
            raise TelegramError("unreachable") from None
        try:
            parsed = json.loads(body)
        except ValueError:
            raise TelegramError("unavailable") from None
        if not isinstance(parsed, dict) or parsed.get("ok") is not True:
            raise TelegramError("rejected")
        return parsed

    def _probe_local(self) -> bool:
        """Token-less ``HEAD https://api.telegram.org/``: any HTTP answer means Telegram is reachable."""
        request = urllib.request.Request(API + "/", method="HEAD")
        try:
            response = self._local_open(request, timeout=TIMEOUT)
        except urllib.error.HTTPError:
            return True
        except Exception:
            return False
        close = getattr(response, "close", None)
        if close is not None:
            close()
        return True

    def probe(self) -> bool:
        """True when an authenticated call that does not read updates succeeds (local mode: when
        the Telegram origin answers at all, with no token)."""
        if self._local():
            return self._probe_local()
        try:
            self._call("getMe")
        except TelegramError:
            return False
        return True

    def send(self, chat_id: int, text: str) -> None:
        if self._local():
            if not self._deployment.send_notice(chat_id, text):
                raise TelegramError("notice_not_sent")
            return
        self._call("sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})
