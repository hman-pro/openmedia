"""Operator commands (contracts/updater-cli.md) and the redaction guarantee (FR-026, SC-007)."""
from __future__ import annotations

import configparser
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/fixtures/updater"))
from fakes import SENTINEL_CHAT, SENTINEL_TOKEN, FakeContainer, image, make_world, tag  # noqa: E402

from openmedia_updater.__main__ import load_config, main  # noqa: E402


def cli(world, *argv):
    return main(list(argv), engine=world.engine)


def test_status_reports_without_secrets(tmp_path, capsys):
    world = make_world(tmp_path, releases=[9, 10])
    world.verifier.verdicts[tag(10)] = ["signature"]
    world.engine.run()
    assert cli(world, "status") == 0
    out = capsys.readouterr().out
    assert "left: v0.1.0-preview.9" in out
    assert "rejected: v0.1.0-preview.10 (signature or identity check failed)" in out
    assert "last check:" in out and "rejected" in out
    assert SENTINEL_TOKEN not in out and str(SENTINEL_CHAT) not in out


def test_pause_then_resume(tmp_path, capsys):
    world = make_world(tmp_path, releases=[9, 10])
    assert cli(world, "pause") == 0
    assert world.state()["paused"]["reason"] == "operator"
    assert world.engine.run() == "paused"
    assert cli(world, "resume") == 0
    assert "Resumed from v0.1.0-preview.9." in capsys.readouterr().out
    assert world.engine.run() == "updated"


def test_pause_while_an_attempt_holds_the_lock_waits_then_reports(tmp_path, capsys):
    world = make_world(tmp_path, releases=[9])
    with world.store.locked() as held:
        assert held
        assert cli(world, "pause", "--wait", "0") == 3
    assert world.store.pause_requested()
    assert "takes effect when the running attempt ends" in capsys.readouterr().out


def test_clear_lets_a_failed_release_be_tried_again(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.fail["check"] = {image(10)}
    world.engine.run()
    world.docker.fail.clear()
    assert world.engine.run() == "up_to_date"
    assert cli(world, "clear", tag(10)) == 0
    assert world.engine.run() == "updated"
    assert cli(world, "clear", "not-a-version") == 2


def test_clear_attention_resumes_from_what_runs(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda e: "starting"
    world.docker.running_fn[image(9)] = lambda e: e > 3000
    assert world.engine.run() == "manual_attention"
    # The operator repairs the server by hand: preview.9 runs again and is selected.
    world.docker.running_fn.clear()
    world.docker.container = FakeContainer("fixed", image(9), world.clock.now())
    assert cli(world, "clear-attention") == 0
    state = world.state()
    assert state["manual_attention"] is None and state["attempt"] is None and state["paused"] is None


def test_a_refused_clear_attention_keeps_the_flag(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda e: "starting"
    world.docker.running_fn[image(9)] = lambda e: e > 3000
    assert world.engine.run() == "manual_attention"
    assert cli(world, "clear-attention") == 2
    assert world.state()["manual_attention"] is not None
    calls = len(world.docker.calls)
    assert world.engine.run() == "manual_attention"
    assert len(world.docker.calls) == calls


def test_resume_never_sends_messages_or_marks_the_running_release(tmp_path):
    world = make_world(tmp_path, releases=[8, 9], left=False)
    world.verifier.verdicts[tag(9)] = ["signature"]
    assert cli(world, "resume") == 2
    assert world.messages() == [] and world.state()["rejected"] == {}


def test_install_check_adopts_the_running_release_and_sends_the_test_message(tmp_path, capsys):
    world = make_world(tmp_path, releases=[9, 10], left=False)
    state = world.store.load()
    state["rejected"] = {tag(10): {"reason": "old verifier", "at": "x"}}
    world.store.save(state)
    assert cli(world, "install-check") == 0
    state = world.state()
    assert state["left"] == {"version": tag(9), "image": image(9)}
    assert state["rejected"] == {}
    assert world.telegram.sent == [(SENTINEL_CHAT, "OpenMedia updater installed. Running v0.1.0-preview.9. "
                                    "You will get a message after each update attempt.")]
    assert "Ready." in capsys.readouterr().out


def test_install_check_fails_when_the_chat_cannot_be_reached(tmp_path, capsys):
    world = make_world(tmp_path, releases=[9], left=False)
    world.telegram.deliver = False
    assert cli(world, "install-check") == 2
    assert "Start a chat with the bot" in capsys.readouterr().err


def test_install_check_refuses_an_unverified_running_image(tmp_path):
    world = make_world(tmp_path, releases=[9], left=False)
    world.docker.container = FakeContainer("x", image(5), world.clock.now())
    world.engine.deployment.persist(image(5))
    assert cli(world, "install-check") == 2
    assert world.telegram.sent == []


@pytest.mark.parametrize("config,ok", [
    ('{"chat_id": 5}', True), ('{"chat_id": "5"}', False), ('{"chat_id": 5, "deploy_dir": "rel"}', False),
    ('{"chat_id": 5, "repository": "someone/else"}', False), ("{", False),
])
def test_config_validation(tmp_path, config, ok):
    path = tmp_path / "config.json"
    path.write_text(config)
    if ok:
        assert load_config(path)["chat_id"] == 5
    else:
        with pytest.raises(Exception):
            load_config(path)


# ------------------------------------------------------------------ redaction sweep (T015)


def scenario_outputs(tmp_path) -> list[str]:
    texts = []
    setups = [
        lambda w: None,
        lambda w: w.docker.health.__setitem__(image(10), lambda e: "starting"),
        lambda w: w.verifier.verdicts.__setitem__(tag(10), ["signature"]),
        lambda w: setattr(w.docker.container, "running", False),
        lambda w: setattr(w.telegram, "deliver", False),
    ]
    for index, setup in enumerate(setups):
        world = make_world(tmp_path / str(index), releases=[9, 10])
        setup(world)
        world.engine.run()
        world.engine.run()
        texts.extend(world.log)
        texts.append(world.store.path.read_text())
        texts.extend(world.messages())
    return texts


def test_no_token_or_chat_id_in_logs_state_or_messages(tmp_path):
    (tmp_path).mkdir(exist_ok=True)
    for text in scenario_outputs(tmp_path):
        assert SENTINEL_TOKEN not in text
        assert SENTINEL_TOKEN.split(":")[1] not in text
        assert str(SENTINEL_CHAT) not in text
        assert not re.search(r"[0-9]{6,}:[A-Za-z0-9_-]{30,}", text)


# ------------------------------------------------------------------ units and installer (T014)


def test_the_timer_checks_after_boot_and_every_thirty_minutes():
    timer = configparser.ConfigParser()
    timer.read(ROOT / "deploy/updater/openmedia-updater.timer")
    assert timer["Timer"]["OnBootSec"] == "3min"
    assert timer["Timer"]["OnUnitActiveSec"] == "30min"
    assert "Persistent" not in timer["Timer"]  # only meaningful with OnCalendar=
    assert timer["Install"]["WantedBy"] == "timers.target"


def test_the_service_is_a_long_enough_isolated_oneshot():
    service = configparser.ConfigParser()
    service.read(ROOT / "deploy/updater/openmedia-updater.service")
    section = service["Service"]
    assert section["Type"] == "oneshot"
    assert section["TimeoutStartSec"] == "6h"
    assert "Requires" not in service["Unit"] and "docker.service" in service["Unit"]["Wants"]
    assert section["ExecStart"] == "/usr/bin/python3 -I /opt/openmedia/updater/run.py run"
    assert section["Environment"] == "HOME=/var/lib/openmedia-updater/home"
    assert section["NoNewPrivileges"] == "yes" and section["UMask"] == "0077"


def test_install_script_is_valid_bash_and_never_handles_the_token():
    script = ROOT / "deploy/updater/install.sh"
    subprocess.run(["bash", "-n", str(script)], check=True)
    text = script.read_text()
    assert "set -euo pipefail" in text
    assert "set -x" not in text and "telegram_bot_token" not in text and "TELEGRAM_BOT_TOKEN" not in text
    assert "install-check" in text and "pause --wait" in text


def test_launcher_runs_under_isolated_mode(tmp_path):
    result = subprocess.run([sys.executable, "-I", str(ROOT / "deploy/updater/run.py"), "--help"],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0 and "install-check" in result.stdout


# ------------------------------------------------------------------ local mode (011 T015)

def test_status_names_the_telegram_mode(tmp_path, capsys):
    hosted = make_world(tmp_path / "a", releases=[9])
    assert cli(hosted, "status") == 0
    assert "telegram: hosted" in capsys.readouterr().out
    local = make_world(tmp_path / "b", releases=[9], local=True)
    assert cli(local, "status") == 0
    out = capsys.readouterr().out
    assert "telegram: local" in out and "telegram: hosted" not in out


def test_status_mode_follows_either_credential_file(tmp_path, capsys):
    world = make_world(tmp_path, releases=[9])
    (world.deploy_dir / "telegram-api").mkdir()
    (world.deploy_dir / "telegram-api" / "api_hash").write_text("x")
    cli(world, "status")
    assert "telegram: local" in capsys.readouterr().out


def test_local_install_check_sends_through_the_bot_without_a_token_file(tmp_path, capsys):
    world = make_world(tmp_path, releases=[9, 10], left=False, local=True)
    assert cli(world, "install-check") == 0
    assert world.messages() == ["OpenMedia updater installed. Running v0.1.0-preview.9. "
                                "You will get a message after each update attempt."]
    assert "Ready." in capsys.readouterr().out
    assert world.net.tokens_seen == []


@pytest.mark.parametrize("pre_011", [False, True])
def test_local_install_check_fails_with_the_contract_message(tmp_path, capsys, pre_011):
    world = make_world(tmp_path, releases=[9], left=False, local=True)
    if pre_011:
        world.docker.notice_images = set()
    else:
        world.docker.notice_fails = True
    assert cli(world, "install-check") == 2
    err = capsys.readouterr().err
    assert "install-check: local mode needs the running bot (011 or later) to send messages" in err
    assert "Start a chat with the bot" not in err
