"""Interrupted attempts end in a known state at the next run (FR-017, research R6)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures/updater"))
from fakes import FakeContainer, image, make_world, tag  # noqa: E402


def interrupted(world, phase, *, reason=None, running=None):
    state = world.store.load()
    state["attempt"] = {
        "phase": phase,
        "previous": {"version": tag(9), "image": image(9)},
        "candidate": {"version": tag(10), "image": image(10)},
        "started_at": world.clock.now() - 100,
        "reason": reason,
    }
    world.store.save(state)
    world.docker.images.add(image(10))
    if running is None:
        world.docker.container.running = False
    else:
        world.docker.container = FakeContainer("cx", running, world.clock.now() - 60)


@pytest.mark.parametrize("phase,running", [
    ("swapping", None),          # power cut after the previous version was stopped
    ("swapping", image(10)),     # crash while the candidate was starting
    ("watching", image(10)),     # reboot during the watch: Docker restarted the candidate
])
def test_an_interrupted_swap_or_watch_restores_the_previous_version(tmp_path, phase, running):
    world = make_world(tmp_path, releases=[9, 10])
    interrupted(world, phase, running=running)
    assert world.engine.run() == "reconciled:rolled_back"
    state = world.state()
    assert state["attempt"] is None
    assert state["left"] == {"version": tag(9), "image": image(9)}
    assert world.docker.container.image == image(9) and world.docker.container.running
    assert world.selected() == image(9)
    assert state["interruptions"] == {tag(10): 1}
    assert state["failed"] == {} and state["paused"] is None
    assert world.messages() == [
        "OpenMedia rolled back from v0.1.0-preview.10 to v0.1.0-preview.9: the update was interrupted. "
        "v0.1.0-preview.10 will be tried again later."]
    # The candidate gets its next try at the following check.
    assert world.engine.run() == "updated"


def test_a_stopped_bot_after_an_interrupted_swap_is_not_taken_for_an_operator_stop(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    interrupted(world, "swapping")
    world.engine.run()
    assert world.state()["paused"] is None


def test_a_release_interrupted_twice_counts_as_failed(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    interrupted(world, "watching", running=image(10))
    world.engine.run()
    interrupted(world, "swapping")
    assert world.engine.run() == "reconciled:rolled_back"
    state = world.state()
    assert state["failed"][tag(10)]["reason"] == "the update was interrupted twice"
    assert world.messages()[-1].endswith("v0.1.0-preview.10 will not be tried again.")
    assert world.engine.run() == "up_to_date"


def test_an_interrupted_rollback_is_finished_with_its_original_verdict(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    interrupted(world, "rolling_back", reason="failed:unhealthy during the watch", running=image(10))
    assert world.engine.run() == "reconciled:rolled_back"
    state = world.state()
    assert state["failed"][tag(10)]["reason"] == "unhealthy during the watch"
    assert state["interruptions"] == {}
    assert world.docker.container.image == image(9)


def test_an_interrupted_persist_is_completed(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    interrupted(world, "persisting", running=image(10))
    assert world.engine.run() == "reconciled:updated"
    assert world.selected() == image(10)
    assert world.state()["left"]["version"] == tag(10)
    assert world.messages() == ["OpenMedia updated from v0.1.0-preview.9 to v0.1.0-preview.10."]


@pytest.mark.parametrize("phase,running", [("swapping", None), ("watching", image(10)), ("persisting", image(10))])
def test_reconciling_ends_with_exactly_one_running_bot(tmp_path, phase, running):
    # FakeDocker refuses any start while a service container runs (two pollers).
    world = make_world(tmp_path, releases=[9, 10])
    interrupted(world, phase, running=running)
    world.engine.run()
    assert world.docker.container is not None and world.docker._state()[0]
    assert world.docker.container.image == world.selected()


def test_an_interrupted_persist_with_the_candidate_down_rolls_back(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    interrupted(world, "persisting", running=image(10))
    world.docker.container.running = False
    assert world.engine.run() == "reconciled:rolled_back"
    assert world.selected() == image(9) and world.docker.container.image == image(9)
    assert world.state()["interruptions"] == {tag(10): 1}


def test_an_interrupted_attempt_is_not_finished_while_paused(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    interrupted(world, "swapping")
    state = world.store.load()
    state["paused"] = {"reason": "operator", "since": "x"}
    world.store.save(state)
    calls = len(world.docker.calls)
    assert world.engine.run() == "paused"
    assert len(world.docker.calls) == calls
    assert world.state()["attempt"] is not None
