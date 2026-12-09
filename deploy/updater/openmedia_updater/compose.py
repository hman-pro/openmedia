"""The 008 Compose deployment, driven exactly as the deploy guide's ``dc()`` helpers do.

Every Compose call runs with an empty environment plus a fixed ``PATH`` and, when an image is
named, a digest-shaped ``OPENMEDIA_IMAGE`` override. Output from Docker is never logged: it can
contain environment values. Callers get booleans and parsed fields only.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from openmedia_updater import IMAGE
from openmedia_updater.state import valid_image

PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
SERVICE = "openmedia"
PROJECT = "openmedia"

# Runners take ``(argv, env)``; the local-mode notice also passes ``stdin=`` and ``timeout=`` keywords.
Runner = Callable[..., tuple[int, str]]
TELEGRAM_API_DIR = "telegram-api"
LOCAL_MODE_FILES = ("api_id", "api_hash")
NOTICE_TIMEOUT = 30


def subprocess_runner(argv: list[str], env: dict[str, str], *, stdin: str | None = None,
                      timeout: float = 900) -> tuple[int, str]:
    """Run one command. ``stdin`` text (local-mode notices) is piped in; otherwise stdin is empty."""
    try:
        completed = subprocess.run(
            argv, env=env, input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return 125, ""
    return completed.returncode, completed.stdout


@dataclass(frozen=True)
class Container:
    id: str
    running: bool
    health: str
    restart_count: int
    image: str


class Deployment:
    def __init__(self, deploy_dir: Path, runner: Runner = subprocess_runner) -> None:
        self.deploy_dir = Path(deploy_dir)
        self.env_file = self.deploy_dir / "deploy.env"
        self.compose_file = self.deploy_dir / "compose.yaml"
        self.runner = runner

    # -- plumbing -------------------------------------------------------------------------

    def _compose(self, image: str | None, *args: str, stdin: str | None = None,
                 timeout: float | None = None) -> tuple[int, str]:
        env = {"PATH": PATH}
        if image is not None:
            if not valid_image(image):
                raise ValueError("refusing a non-digest image reference")
            env["OPENMEDIA_IMAGE"] = image
        argv = [
            "docker", "compose", "--project-name", PROJECT, "--env-file", str(self.env_file),
            "--file", str(self.compose_file), *args,
        ]
        if stdin is None and timeout is None:
            return self.runner(argv, env)
        return self.runner(argv, env, stdin=stdin, timeout=timeout)

    def _docker(self, *args: str) -> tuple[int, str]:
        return self.runner(["docker", *args], {"PATH": PATH})

    # -- local mode (011) -----------------------------------------------------------------

    def local_mode(self) -> bool:
        """True when either credential file exists; the files are only tested for, never opened."""
        base = self.deploy_dir / TELEGRAM_API_DIR
        return any(os.path.lexists(base / name) for name in LOCAL_MODE_FILES)

    def send_notice(self, chat_id: int, text: str) -> bool:
        """Ask the running bot to send ``text`` through its own server; True on exit 0."""
        code, _ = self._compose(
            None, "exec", "-T", SERVICE, "python", "-m", "openmedia", "--send-notice", str(chat_id),
            stdin=text, timeout=NOTICE_TIMEOUT,
        )
        return code == 0

    # -- settings -------------------------------------------------------------------------

    def settings(self) -> dict[str, str]:
        """The nonsecret ``KEY=value`` lines of ``deploy.env`` the updater needs."""
        result: dict[str, str] = {}
        for line in self.env_file.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key in ("OPENMEDIA_IMAGE", "OPENMEDIA_TOKEN_FILE"):
                result[key] = value.strip()
        return result

    def token_file(self) -> Path:
        value = self.settings().get("OPENMEDIA_TOKEN_FILE", "")
        path = Path(value)
        if not value or not path.is_absolute():
            raise ValueError("OPENMEDIA_TOKEN_FILE must be an absolute path")
        return path

    def selected(self) -> str | None:
        """The image Compose resolves from the saved settings alone (no override)."""
        code, out = self._compose(None, "config", "--images")
        if code != 0:
            return None
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        return lines[0] if len(lines) == 1 else None

    def persist(self, image: str) -> bool:
        """008 ``persist_selected``: atomically replace the single ``OPENMEDIA_IMAGE=`` line."""
        if not valid_image(image):
            raise ValueError("refusing a non-digest image reference")
        lines = self.env_file.read_text().splitlines(keepends=True)
        indices = [i for i, line in enumerate(lines) if line.startswith("OPENMEDIA_IMAGE=")]
        if len(indices) != 1:
            return False
        lines[indices[0]] = "OPENMEDIA_IMAGE=" + image + "\n"
        fd, name = tempfile.mkstemp(prefix=".deploy.env.", dir=self.env_file.parent)
        try:
            with os.fdopen(fd, "w") as output:
                os.fchmod(output.fileno(), 0o600)
                if os.geteuid() == 0:
                    os.fchown(output.fileno(), 0, 0)
                output.writelines(lines)
                output.flush()
                os.fsync(output.fileno())
            os.replace(name, self.env_file)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        return True

    # -- containers -----------------------------------------------------------------------

    def running_container(self) -> str | None:
        code, out = self._compose(None, "ps", "--status", "running", "-q", SERVICE)
        ids = out.split() if code == 0 else []
        return ids[0] if len(ids) == 1 else None

    def any_running(self) -> bool | None:
        """True or False, or None when Docker could not answer."""
        code, out = self._compose(None, "ps", "--status", "running", "-q", SERVICE)
        return None if code != 0 else bool(out.split())

    def service_container(self) -> str | None:
        code, out = self._compose(None, "ps", "-a", "-q", SERVICE)
        ids = out.split() if code == 0 else []
        return ids[0] if len(ids) == 1 else None

    def inspect(self, container: str) -> Container | None:
        code, out = self._docker("inspect", container)
        if code != 0:
            return None
        try:
            record = json.loads(out)[0]
            state = record["State"]
            return Container(
                id=record["Id"],
                running=bool(state.get("Running")),
                health=str((state.get("Health") or {}).get("Status", "none")),
                restart_count=int(record.get("RestartCount", 0)),
                image=str(record["Config"]["Image"]),
            )
        except (ValueError, KeyError, IndexError, TypeError):
            return None

    def current(self) -> Container | None:
        """The service's container, running or not."""
        container = self.service_container()
        return self.inspect(container) if container else None

    # -- 008 steps ------------------------------------------------------------------------

    def config_ok(self, image: str) -> bool:
        return self._compose(image, "config", "--quiet")[0] == 0

    def pull(self, image: str) -> bool:
        return self._compose(image, "pull", SERVICE)[0] == 0

    def check_config(self, image: str) -> bool:
        return self._compose(
            image, "run", "--rm", "--no-deps", "-T", "--pull", "never",
            SERVICE, "python", "-m", "openmedia", "--check-config",
        )[0] == 0

    def stop(self, image: str) -> bool:
        """008 ``stop_selected``: stop, then confirm no running service container remains."""
        if self._compose(image, "stop", "--timeout", "30", SERVICE)[0] != 0:
            return False
        return self.any_running() is False

    def start(self, image: str) -> bool:
        """Create and start the service on ``image``; health is judged by the caller."""
        return self._compose(
            image, "up", "--detach", "--no-build", "--pull", "never", "--force-recreate", SERVICE,
        )[0] == 0

    def confirm(self, image: str, *, healthy: bool) -> bool:
        """008 ``confirm_selection``; a rollback confirms running rather than healthy."""
        if self.selected() != image:
            return False
        container = self.current()
        if container is None or container.image != image or not container.running:
            return False
        return container.health == "healthy" or not healthy

    def image_present(self, image: str) -> bool:
        return self._docker("image", "inspect", "--format", "{{.Id}}", image)[0] == 0

    def prune(self, keep: set[str]) -> list[str]:
        """Remove local OpenMedia release images other than ``keep`` that no container uses."""
        code, out = self._docker("image", "ls", "--digests", "--format", "{{.Repository}}@{{.Digest}}", IMAGE)
        if code != 0:
            return []
        code, used_out = self._docker("ps", "-a", "--no-trunc", "--format", "{{.Image}}")
        if code != 0:
            return []
        used = set(used_out.split())
        removed = []
        for ref in sorted(set(out.split())):
            if valid_image(ref) and ref not in keep and ref not in used:
                if self._docker("image", "rm", ref)[0] == 0:
                    removed.append(ref)
        return removed
