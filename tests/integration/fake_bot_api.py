"""A fake *local* Bot API server on 127.0.0.1 for feature 011 tests.

It speaks just enough of the Bot API for python-telegram-bot: ``/bot<token>/<method>`` with form
or JSON bodies, answered from a script. Tests using it must carry ``@pytest.mark.loopback`` (the
network guard in tests/conftest.py then lets 127.0.0.1 through and nothing else).
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class FakeLocalBotApi:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, bytes]] = []  # (method name, path, raw body)
        self.responses: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:  # silence
                return

            def _answer(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length) if length else b""
                method = self.path.rsplit("/", 1)[-1].split("?", 1)[0]
                with owner._lock:
                    owner.requests.append((method, self.path, body))
                    queued = owner.responses.get(method)
                    payload = queued.pop(0) if queued else owner.default(method)
                if method == "getUpdates":
                    time.sleep(0.02)  # never spin
                data = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_POST = _answer
            do_GET = _answer

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port: int = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @staticmethod
    def default(method: str) -> dict[str, Any]:
        if method == "getUpdates":
            return {"ok": True, "result": []}
        if method == "getMe":
            return {"ok": True, "result": {"id": 1, "is_bot": True, "first_name": "t", "username": "t_bot"}}
        if method in {"getMyDescription"}:
            return {"ok": True, "result": {"description": ""}}
        if method in {"getMyShortDescription"}:
            return {"ok": True, "result": {"short_description": ""}}
        if method == "sendMessage":
            return {"ok": True, "result": {"message_id": 9, "date": 0, "chat": {"id": 1, "type": "private"}}}
        return {"ok": True, "result": True}

    def start(self) -> FakeLocalBotApi:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def methods(self) -> list[str]:
        with self._lock:
            return [name for name, _path, _body in self.requests]

    def calls(self, method: str) -> list[tuple[str, bytes]]:
        with self._lock:
            return [(path, body) for name, path, body in self.requests if name == method]
