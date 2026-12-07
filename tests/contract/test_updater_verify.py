"""The installed verifier is run in image-only mode and its exit codes are classified (research R4)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/updater"))
from openmedia_updater.releases import Manifest  # noqa: E402
from openmedia_updater.verify import Verifier  # noqa: E402

MANIFEST = Manifest("v0.1.0-preview.10", "a" * 40, "sha256:" + "b" * 64)


@pytest.mark.parametrize("code,verdict", [(0, "ok"), (3, "content"), (4, "signature"), (1, "error"), (125, "error")])
def test_exit_codes_map_to_verdicts(tmp_path, code, verdict):
    assert Verifier(tmp_path, tmp_path / "home", runner=lambda a, e: code).verify(tmp_path, MANIFEST) == verdict


def test_the_installed_copy_runs_isolated_with_the_pinned_gh_and_no_inherited_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "SENTINEL-AUTH")
    seen = []
    Verifier(tmp_path / "install", tmp_path / "home", runner=lambda a, e: seen.append((a, e)) or 0,
             python="/usr/bin/python3").verify(tmp_path / "work", MANIFEST)
    argv, env = seen[0]
    assert argv == ["/usr/bin/python3", "-I", str(tmp_path / "install/verifier/validate_release.py"), "verify-image",
                    "--directory", str(tmp_path / "work"), "--image", "ghcr.io/hman-pro/openmedia@sha256:" + "b" * 64,
                    "--version", "v0.1.0-preview.10", "--source-revision", "a" * 40,
                    "--policy", str(tmp_path / "install/verifier/verification-policy.json")]
    assert env == {"PATH": str(tmp_path / "install/tools") + ":/usr/sbin:/usr/bin:/sbin:/bin", "HOME": str(tmp_path / "home")}
