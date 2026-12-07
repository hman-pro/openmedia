"""The updater drives Compose exactly like the 008 guide's dc() helpers."""
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/updater"))
from openmedia_updater.compose import Deployment  # noqa: E402

IMAGE = "ghcr.io/hman-pro/openmedia@sha256:" + "b" * 64
OTHER = "ghcr.io/hman-pro/openmedia@sha256:" + "c" * 64


@pytest.fixture
def deploy(tmp_path):
    (tmp_path / "deploy.env").write_text(f"# comment\nOPENMEDIA_IMAGE={IMAGE}\nOPENMEDIA_TOKEN_FILE=/opt/openmedia/secrets/t\nOPENMEDIA_MAX_WORKERS=2\n")
    (tmp_path / "compose.yaml").write_text("name: openmedia\n")
    calls = []

    def runner(argv, env):
        calls.append((argv, env))
        return 0, ""
    return Deployment(tmp_path, runner=runner), calls, tmp_path


def test_compose_calls_use_the_fixed_project_files_and_a_clean_environment(deploy):
    deployment, calls, root = deploy
    deployment.check_config(OTHER)
    argv, env = calls[-1]
    assert argv == ["docker", "compose", "--project-name", "openmedia", "--env-file", str(root / "deploy.env"),
                    "--file", str(root / "compose.yaml"), "run", "--rm", "--no-deps", "-T", "--pull", "never",
                    "openmedia", "python", "-m", "openmedia", "--check-config"]
    assert env == {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "OPENMEDIA_IMAGE": OTHER}


@pytest.mark.parametrize("bad", ["ghcr.io/hman-pro/openmedia:latest", "ghcr.io/other/openmedia@sha256:" + "b" * 64,
                                 "ghcr.io/hman-pro/openmedia@sha256:" + "B" * 64, ""])
def test_only_digest_references_reach_compose(deploy, bad):
    deployment, calls, _ = deploy
    with pytest.raises(ValueError):
        deployment.pull(bad)
    with pytest.raises(ValueError):
        deployment.persist(bad)
    assert calls == []


def test_start_never_builds_or_pulls_and_recreates(deploy):
    deployment, calls, _ = deploy
    deployment.start(IMAGE)
    assert calls[-1][0][8:] == ["up", "--detach", "--no-build", "--pull", "never", "--force-recreate", "openmedia"]


def test_stop_confirms_no_running_container(tmp_path):
    (tmp_path / "deploy.env").write_text(f"OPENMEDIA_IMAGE={IMAGE}\n")
    answers = iter([(0, ""), (0, "abc\n")])
    deployment = Deployment(tmp_path, runner=lambda argv, env: next(answers))
    assert deployment.stop(IMAGE) is False


def test_persist_replaces_only_the_image_line_atomically(deploy):
    deployment, _, root = deploy
    assert deployment.persist(OTHER)
    text = (root / "deploy.env").read_text()
    assert text == f"# comment\nOPENMEDIA_IMAGE={OTHER}\nOPENMEDIA_TOKEN_FILE=/opt/openmedia/secrets/t\nOPENMEDIA_MAX_WORKERS=2\n"
    assert stat.S_IMODE(os.stat(root / "deploy.env").st_mode) == 0o600
    assert sorted(p.name for p in root.iterdir()) == ["compose.yaml", "deploy.env"]


@pytest.mark.parametrize("content", ["OPENMEDIA_TOKEN_FILE=/x\n", f"OPENMEDIA_IMAGE={IMAGE}\nOPENMEDIA_IMAGE={IMAGE}\n"])
def test_persist_refuses_a_missing_or_duplicate_image_line(tmp_path, content):
    (tmp_path / "deploy.env").write_text(content)
    assert Deployment(tmp_path, runner=lambda a, e: (0, "")).persist(OTHER) is False
    assert (tmp_path / "deploy.env").read_text() == content


def test_token_file_comes_from_the_settings_and_must_be_absolute(tmp_path):
    (tmp_path / "deploy.env").write_text("OPENMEDIA_TOKEN_FILE=relative/token\n")
    with pytest.raises(ValueError):
        Deployment(tmp_path).token_file()
    (tmp_path / "deploy.env").write_text("OPENMEDIA_TOKEN_FILE=/srv/token\n")
    assert Deployment(tmp_path).token_file() == Path("/srv/token")


def test_inspect_parses_state_and_survives_garbage(tmp_path):
    record = '[{"Id":"x","RestartCount":2,"Config":{"Image":"%s"},"State":{"Running":true,"Health":{"Status":"healthy"}}}]' % IMAGE
    deployment = Deployment(tmp_path, runner=lambda a, e: (0, record))
    container = deployment.inspect("x")
    assert (container.running, container.health, container.restart_count, container.image) == (True, "healthy", 2, IMAGE)
    assert Deployment(tmp_path, runner=lambda a, e: (0, "nonsense")).inspect("x") is None
    assert Deployment(tmp_path, runner=lambda a, e: (1, "")).inspect("x") is None


def test_prune_keeps_the_running_previous_and_used_images(tmp_path):
    images = [IMAGE, OTHER, "ghcr.io/hman-pro/openmedia@sha256:" + "d" * 64, "ghcr.io/hman-pro/openmedia@<none>"]
    removed = []

    def runner(argv, env):
        if argv[:3] == ["docker", "image", "ls"]:
            return 0, "\n".join(images)
        if argv[:2] == ["docker", "ps"]:
            return 0, OTHER + "\n"
        if argv[:3] == ["docker", "image", "rm"]:
            removed.append(argv[3])
            return 0, ""
        raise AssertionError(argv)
    assert Deployment(tmp_path, runner=runner).prune({IMAGE}) == ["ghcr.io/hman-pro/openmedia@sha256:" + "d" * 64]
    assert removed == ["ghcr.io/hman-pro/openmedia@sha256:" + "d" * 64]
