"""Command line: ``run``, ``status``, ``pause``, ``resume``, ``clear``, ``clear-attention``,
``install-check`` (contracts/updater-cli.md). Root only; never prints the token or chat ID."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from openmedia_updater import REPOSITORY
from openmedia_updater.compose import Deployment
from openmedia_updater.engine import Clock, Engine
from openmedia_updater.releases import FetchError, Http
from openmedia_updater.state import StateError, Store
from openmedia_updater.telegram import Telegram, TelegramError
from openmedia_updater.verify import Verifier
from openmedia_updater.versions import Version

INSTALL_DIR = Path("/opt/openmedia/updater")
STATE_DIR = Path("/var/lib/openmedia-updater")


class ConfigError(Exception):
    pass


def load_config(path: Path) -> dict:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        raise ConfigError("config unreadable") from None
    if not isinstance(value, dict) or type(value.get("chat_id")) is not int:
        raise ConfigError("config needs an integer chat_id")
    deploy_dir = Path(value.get("deploy_dir", "/opt/openmedia"))
    if not deploy_dir.is_absolute():
        raise ConfigError("deploy_dir must be absolute")
    if value.get("repository", REPOSITORY) != REPOSITORY:
        raise ConfigError("only the canonical repository is supported")
    return {"chat_id": value["chat_id"], "deploy_dir": deploy_dir}


def journal_line(line: str) -> None:
    """One flushed stdout line per event: journald otherwise sees nothing until the run ends."""
    print(line, flush=True)


def build(install_dir: Path, state_dir: Path, out=journal_line) -> Engine:
    config = load_config(install_dir / "config.json")
    deployment = Deployment(config["deploy_dir"])
    store = Store(state_dir)
    return Engine(
        store=store,
        deployment=deployment,
        http=Http(),
        verifier=Verifier(install_dir, home=state_dir / "home"),
        telegram=Telegram(deployment.token_file, deployment=deployment),
        chat_id=config["chat_id"],
        clock=Clock(time.time, time.sleep),
        out=out,
    )


def status(engine: Engine, out=print) -> int:
    state = engine.store.load()
    container = engine.deployment.current()
    left = state["left"]
    out("left: " + (left["version"] if left else "none"))
    if container is None:
        out("running: none")
    else:
        same = left is not None and container.image == left["image"]
        out(f"running: {'yes' if container.running else 'no'}, health {container.health}, "
            f"{'matches left' if same else 'differs from left'}")
    selected = engine.deployment.selected()
    out("selected: " + ("matches left" if left and selected == left["image"] else "differs from left"))
    out("paused: " + (state["paused"]["reason"] if state["paused"] else "no"))
    out("manual attention: " + (state["manual_attention"]["reason"] if state["manual_attention"] else "no"))
    out("pause requested: " + ("yes" if engine.store.pause_requested() else "no"))
    check = state["last_check"]
    out("last check: " + (f"{check['at']} {check['outcome']}" if check else "never"))
    attempt = state["attempt"]
    out("attempt: " + (f"{attempt['phase']} {attempt['previous']['version']} -> {attempt['candidate']['version']}"
                       if attempt else "none"))
    for key in ("failed", "rejected"):
        entries = sorted(state[key].items(), key=lambda kv: Version.parse(kv[0]))
        out(f"{key}: " + (", ".join(f"{v} ({r['reason']})" for v, r in entries) if entries else "none"))
    out(f"queued messages: {len(state['outbox'])}")
    out("telegram: " + ("local" if engine.deployment.local_mode() else "hosted"))
    return 0


def _locked_update(engine: Engine, wait: float, change) -> int:
    deadline = time.monotonic() + wait
    while True:
        with engine.store.locked() as acquired:
            if acquired:
                engine.state = engine.store.load()
                return change()
        if time.monotonic() >= deadline:
            print("An update is running; it will finish first. Try again later.", file=sys.stderr)
            return 3
        time.sleep(2)


def main(argv: list[str] | None = None, *, install_dir: Path = INSTALL_DIR, state_dir: Path = STATE_DIR,
         engine: Engine | None = None) -> int:
    parser = argparse.ArgumentParser(prog="openmedia-updater", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--dry-run", action="store_true")
    sub.add_parser("status")
    pause = sub.add_parser("pause")
    pause.add_argument("--wait", type=int, default=900)
    sub.add_parser("resume")
    clear = sub.add_parser("clear")
    clear.add_argument("version")
    sub.add_parser("clear-attention")
    sub.add_parser("install-check")
    args = parser.parse_args(argv)

    if engine is None and os.geteuid() != 0:
        print("Run as root (sudo).", file=sys.stderr)
        return 2
    try:
        engine = engine or build(install_dir, state_dir)
        if args.command == "run":
            engine.run(dry_run=args.dry_run)
            return 0
        if args.command == "status":
            return status(engine)
        if args.command == "pause":
            engine.store.request_pause()

            def do_pause() -> int:
                if engine.state["paused"] is None:
                    engine._pause("operator", notify=False)
                engine.store.clear_pause_request()
                print("Paused.")
                if engine.state["attempt"] is not None:
                    print("An interrupted update is recorded and will not be finished while paused; the bot may "
                          "be stopped. Finish with the guide's rollback procedure, then resume.")
                return 0
            code = _locked_update(engine, args.wait, do_pause)
            if code == 3:
                print("Pause requested: it takes effect when the running attempt ends.")
            return code
        if args.command in ("resume", "clear-attention"):
            def do_resume() -> int:
                ok, detail = engine.adopt()
                if ok and args.command == "clear-attention":
                    # Cleared only together with a successful adopt (never on a refusal).
                    engine.state["manual_attention"] = None
                    engine._save()
                print(("Resumed from " if ok else "Not resumed: ") + detail + ".")
                return 0 if ok else 2
            return _locked_update(engine, 30, do_resume)
        if args.command == "clear":
            if Version.parse(args.version) is None:
                print("Not a release version.", file=sys.stderr)
                return 2

            def do_clear() -> int:
                for key in ("failed", "rejected", "fetch_failures", "interruptions"):
                    engine.state[key].pop(args.version, None)
                engine._save()
                print("Cleared " + args.version + ".")
                return 0
            return _locked_update(engine, 30, do_clear)
        if args.command == "install-check":
            return install_check(engine)
    except (ConfigError, StateError) as exc:
        print("openmedia-updater: " + str(exc), file=sys.stderr)
        return 2
    return 2


def install_check(engine: Engine) -> int:
    deployment = engine.deployment
    for path in (deployment.env_file, deployment.compose_file):
        if not path.is_file():
            print(f"Missing {path.name} in the deploy directory.", file=sys.stderr)
            return 2
    local = deployment.local_mode()
    if not local:  # local mode never reads the token file
        try:
            token_file = deployment.token_file()
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if not os.access(token_file, os.R_OK):
            print("The token file is not readable.", file=sys.stderr)
            return 2

    def check() -> int:
        engine.state["rejected"] = {}
        engine._save()
        ok, detail = engine.adopt()
        if not ok:
            print("Not ready: " + detail + ".", file=sys.stderr)
            return 2
        engine.state["manual_attention"] = None
        engine._save()
        try:
            engine.telegram.send(engine.chat_id, f"OpenMedia updater installed. Running {detail}. "
                                 "You will get a message after each update attempt.")
        except TelegramError as exc:
            if local:
                print("install-check: local mode needs the running bot (011 or later) to send messages",
                      file=sys.stderr)
                return 2
            print(f"The test message could not be sent ({exc.kind}). Start a chat with the bot "
                  "from the operator account, then run install-check again.", file=sys.stderr)
            return 2
        print(f"Ready. Running {detail}; the test message was sent.")
        return 0
    try:
        return _locked_update(engine, 30, check)
    except FetchError:
        print("Releases could not be fetched; try again.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
