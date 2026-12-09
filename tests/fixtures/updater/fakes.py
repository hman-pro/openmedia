"""Controlled substitutes for the updater's boundaries: Docker/Compose, GitHub, the verifier,
Telegram and time. No network, no Docker, no sleeping."""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "deploy/updater"))

from openmedia_updater import IMAGE  # noqa: E402
from openmedia_updater import releases as releases_module  # noqa: E402
from openmedia_updater.compose import Deployment  # noqa: E402
from openmedia_updater.engine import Clock, Engine  # noqa: E402
from openmedia_updater.releases import FetchError, ReleaseRejected  # noqa: E402
from openmedia_updater.state import Store  # noqa: E402
from openmedia_updater.telegram import Telegram, TelegramError  # noqa: E402

SENTINEL_TOKEN = "987654321:SENTINEL-token-must-never-appear-anywhere_x"
SENTINEL_CHAT = 424242424242


def image(n: int) -> str:
    return f"{IMAGE}@sha256:{n:064x}"


def tag(n: int) -> str:
    return f"v0.1.0-preview.{n}"


class FakeClock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.t = start

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds

    def clock(self) -> Clock:
        return Clock(self.now, self.sleep)


def healthy_after(seconds: float) -> Callable[[float], str]:
    return lambda elapsed: "healthy" if elapsed >= seconds else "starting"


@dataclass
class FakeContainer:
    id: str
    image: str
    started: float
    running: bool = True


@dataclass
class FakeDocker:
    """A Compose project with one service, scripted per image."""

    clock: FakeClock
    env_file: Path
    container: FakeContainer | None = None
    images: set = field(default_factory=set)
    health: dict = field(default_factory=dict)      # image -> f(elapsed) -> status
    restarts: dict = field(default_factory=dict)    # image -> f(elapsed) -> count
    running_fn: dict = field(default_factory=dict)  # image -> f(elapsed) -> bool
    fail: dict = field(default_factory=dict)        # operation -> set of images
    calls: list = field(default_factory=list)
    envs: list = field(default_factory=list)
    counter: int = 0
    on_call: Callable[[list], None] | None = None
    inspect_failures: int = 0
    # Local mode: the running bot's --send-notice. ``notice_images`` None = every image can send
    # (011 or later); a set names the images that can (a pre-011 image has no such option).
    notice_images: set | None = None
    notices: list = field(default_factory=list)   # (chat_id, text) the bot sent
    notice_calls: list = field(default_factory=list)  # (argv, env, stdin, timeout)
    notice_fails: bool = False

    def _selected(self) -> str:
        for line in self.env_file.read_text().splitlines():
            if line.startswith("OPENMEDIA_IMAGE="):
                return line.split("=", 1)[1]
        return ""

    def _exec(self, argv: list[str], env: dict[str, str], stdin: str | None, timeout: float | None):
        self.notice_calls.append((list(argv), dict(env), stdin, timeout))
        if argv[10:15] != ["openmedia", "python", "-m", "openmedia", "--send-notice"]:
            raise AssertionError(f"unexpected exec {argv}")
        c = self.container
        if self.notice_fails or c is None or not self._state()[0]:
            return 1, ""
        if self.notice_images is not None and c.image not in self.notice_images:
            return 2, ""
        self.notices.append((int(argv[15]), stdin or ""))
        return 0, ""

    def _state(self) -> tuple[bool, str, int]:
        c = self.container
        elapsed = self.clock.now() - c.started
        running = c.running and self.running_fn.get(c.image, lambda e: True)(elapsed)
        health = self.health.get(c.image, healthy_after(30))(elapsed) if running else "unhealthy"
        restarts = self.restarts.get(c.image, lambda e: 0)(elapsed)
        return running, health, restarts

    def __call__(self, argv: list[str], env: dict[str, str], *, stdin: str | None = None,
                 timeout: float | None = None) -> tuple[int, str]:
        if argv[:2] == ["docker", "compose"] and argv[8:10] == ["exec", "-T"]:
            return self._exec(argv, env, stdin, timeout)
        self.calls.append(list(argv))
        self.envs.append(dict(env))
        if self.on_call:
            self.on_call(argv)
        override = env.get("OPENMEDIA_IMAGE")
        if argv[:2] == ["docker", "compose"]:
            args = argv[8:]
            target = override or self._selected()
            if args == ["config", "--images"]:
                return 0, self._selected() + "\n"
            if args == ["config", "--quiet"]:
                return (1, "") if target in self.fail.get("config", ()) else (0, "")
            if args == ["pull", "openmedia"]:
                if target in self.fail.get("pull", ()):
                    return 1, ""
                self.images.add(target)
                return 0, ""
            if args[:1] == ["run"]:
                return (1, "") if target in self.fail.get("check", ()) else (0, "")
            if args == ["ps", "--status", "running", "-q", "openmedia"]:
                return 0, (self.container.id + "\n") if self.container and self._state()[0] else ""
            if args == ["ps", "-a", "-q", "openmedia"]:
                return 0, (self.container.id + "\n") if self.container else ""
            if args[:1] == ["stop"]:
                if target in self.fail.get("stop", ()):
                    return 1, ""
                if self.container:
                    self.container.running = False
                return 0, ""
            if args[:1] == ["up"]:
                if self.container and self._state()[0]:
                    raise AssertionError("two pollers: up while the service container is running")
                if target in self.fail.get("start", ()) or target not in self.images:
                    return 1, ""
                self.counter += 1
                self.container = FakeContainer(f"c{self.counter}", target, self.clock.now())
                return 0, ""
            raise AssertionError(f"unexpected compose call {args}")
        if argv[:2] == ["docker", "inspect"]:
            if self.inspect_failures:
                self.inspect_failures -= 1
                return 125, ""
            if not self.container or argv[2] != self.container.id:
                return 1, ""
            running, health, restarts = self._state()
            record = {"Id": self.container.id, "RestartCount": restarts, "Config": {"Image": self.container.image},
                      "State": {"Running": running, "Health": {"Status": health}}}
            return 0, json.dumps([record])
        if argv[:3] == ["docker", "image", "inspect"]:
            return (0, "sha256:x\n") if argv[-1] in self.images else (1, "")
        if argv[:3] == ["docker", "image", "ls"]:
            return 0, "\n".join(sorted(self.images)) + "\n"
        if argv[:2] == ["docker", "ps"]:
            return 0, (self.container.image + "\n") if self.container else ""
        if argv[:3] == ["docker", "image", "rm"]:
            self.images.discard(argv[3])
            return 0, ""
        raise AssertionError(f"unexpected docker call {argv}")


def listing_entry(n: int, *, title: str | None = None, draft: bool = False, immutable: bool = True) -> dict:
    t = tag(n)
    return {"tag_name": t, "name": title if title is not None else t + " preview", "draft": draft,
            "immutable": immutable, "prerelease": True}


def manifest_bytes(n: int, *, version: str | None = None) -> bytes:
    artifacts = [{"name": name, "size": 100} for name in
                 releases_module.IMAGE_RELEASE_ASSETS + releases_module.SOURCE_RELEASE_ASSETS]
    return json.dumps({"version": version or tag(n), "source_revision": f"{n:040x}",
                       "index_digest": f"sha256:{n:064x}", "artifacts": artifacts}).encode()


class FakeHttp:
    def __init__(self, releases: list[int] | None = None) -> None:
        self.entries = [listing_entry(n) for n in (releases or [])]
        self.listing_error = False
        self.get_error: dict[str, Exception] = {}
        self.manifests: dict[str, bytes] = {}
        self.tuf_reachable = True
        self.gets: list[str] = []
        self.listings = 0

    def listing(self) -> list[dict]:
        self.listings += 1
        if self.listing_error:
            raise FetchError("listing")
        return list(self.entries)

    def get(self, url: str, limit: int, *, accept: str = "") -> bytes:
        self.gets.append(url)
        version_tag = url.split("/releases/download/")[1].split("/")[0].removeprefix("sources-")
        if version_tag in self.get_error:
            raise self.get_error[version_tag]
        if url.endswith("/release-manifest.json"):
            return self.manifests.get(version_tag) or manifest_bytes(int(version_tag.rsplit(".", 1)[1]))
        return b"x" * min(limit, 100)

    def reachable(self, url: str) -> bool:
        return self.tuf_reachable


class FakeVerifier:
    def __init__(self) -> None:
        self.verdicts: dict[str, list[str]] = {}
        self.calls: list[str] = []

    def verify(self, directory: Path, manifest) -> str:
        self.calls.append(manifest.version)
        queue = self.verdicts.get(manifest.version)
        return queue.pop(0) if queue else "ok"


class FakeTelegram:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.reachable: Callable[[float], bool] = lambda now: True
        self.deliver = True
        self.sent: list[tuple[int, str]] = []
        self.probes = 0

    def probe(self) -> bool:
        self.probes += 1
        return self.reachable(self.clock.now())

    def send(self, chat_id: int, text: str) -> None:
        if not self.deliver:
            raise TelegramError("unreachable")
        self.sent.append((chat_id, text))


class Reply(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeNet:
    """The opener behind the real ``Telegram`` in local mode; records every request."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.reachable: Callable[[float], bool] = lambda now: True
        self.status = 200
        self.requests: list[tuple[str, str]] = []  # (method, url)
        self.tokens_seen: list[str] = []

    def __call__(self, request, timeout):
        self.requests.append((request.get_method(), request.full_url))
        if SENTINEL_TOKEN in request.full_url or (request.data and SENTINEL_TOKEN.encode() in request.data):
            self.tokens_seen.append(request.full_url)
        if not self.reachable(self.clock.now()):
            raise urllib.error.URLError("down")
        if self.status != 200:
            raise urllib.error.HTTPError(request.full_url, self.status, "x", {}, None)
        return Reply(b"")


@dataclass
class World:
    engine: Engine
    docker: FakeDocker
    http: FakeHttp
    verifier: FakeVerifier
    telegram: FakeTelegram
    clock: FakeClock
    store: Store
    deploy_dir: Path
    log: list
    net: FakeNet | None = None

    def state(self) -> dict:
        return self.store.load()

    def messages(self) -> list[str]:
        if self.net is not None:
            return [text for _, text in self.docker.notices]
        return [text for _, text in self.telegram.sent]

    def selected(self) -> str:
        return self.docker._selected()


def make_world(tmp_path: Path, *, running: int = 9, releases: list[int] | None = None, left: bool = True,
               local: bool = False) -> World:
    deploy = tmp_path / "opt-openmedia"
    deploy.mkdir(parents=True)
    (deploy / "compose.yaml").write_text("name: openmedia\n")
    token = deploy / "token"
    token.write_text(SENTINEL_TOKEN + "\n")
    (deploy / "deploy.env").write_text(
        f"OPENMEDIA_IMAGE={image(running)}\nOPENMEDIA_TOKEN_FILE={token}\nOPENMEDIA_MAX_WORKERS=2\n")
    clock = FakeClock()
    docker = FakeDocker(clock, deploy / "deploy.env")
    docker.images.add(image(running))
    docker.container = FakeContainer("c0", image(running), clock.now() - 3600)
    store = Store(tmp_path / "state")
    if left:
        state = store.load()
        state["left"] = {"version": tag(running), "image": image(running)}
        store.save(state)
    http = FakeHttp(releases if releases is not None else [running])
    verifier = FakeVerifier()
    net = None
    if local:
        (deploy / "telegram-api").mkdir()
        (deploy / "telegram-api" / "api_id").write_text("12345\n")
        token.unlink()  # local mode never reads the token: make any read fail loudly
    deployment = Deployment(deploy, runner=docker)
    if local:
        net = FakeNet(clock)
        telegram = Telegram(deployment.token_file, net, deployment=deployment)
    else:
        telegram = FakeTelegram(clock)
    log: list[str] = []
    engine = Engine(store=store, deployment=deployment, http=http, verifier=verifier,
                    telegram=telegram, chat_id=SENTINEL_CHAT, clock=clock.clock(), out=log.append)
    return World(engine, docker, http, verifier, telegram, clock, store, deploy, log, net)


__all__ = ["FetchError", "ReleaseRejected", "make_world", "image", "tag", "healthy_after",
           "SENTINEL_TOKEN", "SENTINEL_CHAT"]
