"""Release version order (research R3)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/updater"))
from openmedia_updater.versions import Version  # noqa: E402


def v(text):
    parsed = Version.parse(text)
    assert parsed is not None, text
    return parsed


def test_numeric_prerelease_identifiers_compare_numerically():
    assert v("v0.1.0-preview.10") > v("v0.1.0-preview.9")


def test_a_stable_release_ranks_above_its_previews():
    assert v("v0.1.0") > v("v0.1.0-preview.99")
    assert v("v0.1.1-preview.1") > v("v0.1.0")


def test_semver_precedence_examples():
    order = ["v1.0.0-alpha", "v1.0.0-alpha.1", "v1.0.0-alpha.beta", "v1.0.0-beta", "v1.0.0-beta.2",
             "v1.0.0-beta.11", "v1.0.0-rc.1", "v1.0.0"]
    assert sorted((v(x) for x in reversed(order))) == [v(x) for x in order]


@pytest.mark.parametrize("text", ["0.1.0", "v0.1", "v01.1.0", "v0.1.0-preview.01", "v0.1.0+build",
                                  "sources-v0.1.0-preview.10", "v0.1.0-", "", None, 10])
def test_anything_else_is_not_a_version(text):
    assert Version.parse(text) is None


def test_equal_versions_are_equal_and_hashable():
    assert v("v0.1.0-preview.9") == v("v0.1.0-preview.9")
    assert len({v("v0.1.0"), v("v0.1.0")}) == 1
