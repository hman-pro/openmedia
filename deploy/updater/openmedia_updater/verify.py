"""Run the verifier installed with the updater and classify its outcome (research R4)."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from openmedia_updater.releases import Manifest

OK, CONTENT, SIGNATURE, ERROR = "ok", "content", "signature", "error"
Runner = Callable[[list[str], dict[str, str]], int]


def subprocess_runner(argv: list[str], env: dict[str, str]) -> int:
    try:
        return subprocess.run(
            argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=900, check=False,
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return 125


class Verifier:
    """``validate_release.py verify-image`` from the installed copy, never from a release."""

    def __init__(self, install_dir: Path, home: Path, runner: Runner = subprocess_runner,
                 python: str = sys.executable) -> None:
        self.script = Path(install_dir) / "verifier" / "validate_release.py"
        self.policy = Path(install_dir) / "verifier" / "verification-policy.json"
        self.tools = Path(install_dir) / "tools"
        self.home = Path(home)
        self.runner = runner
        self.python = python

    def verify(self, directory: Path, manifest: Manifest) -> str:
        argv = [
            self.python, "-I", str(self.script), "verify-image", "--directory", str(directory),
            "--image", manifest.image, "--version", manifest.version,
            "--source-revision", manifest.source_revision, "--policy", str(self.policy),
        ]
        env = {"PATH": str(self.tools) + ":/usr/sbin:/usr/bin:/sbin:/bin", "HOME": str(self.home)}
        code = self.runner(argv, env)
        if code == 0:
            return OK
        if code == 3:
            return CONTENT
        if code == 4:
            return SIGNATURE
        # 5 (local verifier setup unusable) and anything unexpected: retried at the next check.
        return ERROR
