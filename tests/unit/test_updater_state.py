"""The updater record: atomic, root-only, validated (data-model)."""
import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/updater"))
from openmedia_updater.state import Store, StateError  # noqa: E402

IMAGE = "ghcr.io/hman-pro/openmedia@sha256:" + "a" * 64


def test_a_missing_record_is_empty(tmp_path):
    state = Store(tmp_path / "s").load()
    assert state["left"] is None and state["attempt"] is None and state["outbox"] == []


def test_saving_is_private_and_round_trips(tmp_path):
    store = Store(tmp_path / "s")
    state = store.load()
    state["left"] = {"version": "v0.1.0-preview.9", "image": IMAGE}
    store.save(state)
    assert store.load()["left"] == state["left"]
    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(store.directory).st_mode) == 0o700
    assert [p.name for p in store.directory.iterdir()] == ["state.json"]


@pytest.mark.parametrize("change", [
    {"schema_version": 2},
    {"left": {"version": "v0.1.0-preview.9", "image": "ghcr.io/hman-pro/openmedia:latest"}},
    {"left": {"version": "latest", "image": IMAGE}},
    {"failed": {"not-a-version": {}}},
    {"attempt": {"phase": "dancing", "previous": None, "candidate": None}},
])
def test_an_unexpected_record_stops_the_updater(tmp_path, change):
    store = Store(tmp_path / "s")
    store.ensure()
    record = store.load()
    record.update(change)
    store.path.write_text(json.dumps(record))
    with pytest.raises(StateError):
        store.load()


def test_a_corrupt_record_stops_the_updater(tmp_path):
    store = Store(tmp_path / "s")
    store.ensure()
    store.path.write_text("{")
    with pytest.raises(StateError):
        store.load()


def test_only_one_holder_of_the_run_lock(tmp_path):
    store = Store(tmp_path / "s")
    with store.locked() as first:
        assert first
        with Store(tmp_path / "s").locked() as second:
            assert not second
    with store.locked() as again:
        assert again


def test_pause_request_flag(tmp_path):
    store = Store(tmp_path / "s")
    assert not store.pause_requested()
    store.request_pause()
    assert store.pause_requested()
    store.clear_pause_request()
    store.clear_pause_request()
    assert not store.pause_requested()
