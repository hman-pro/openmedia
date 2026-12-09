"""The updater's decisions end to end, with fake Docker, GitHub, verifier, Telegram and time."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures/updater"))
from fakes import (  # noqa: E402
    SENTINEL_CHAT, FakeContainer, FetchError, healthy_after, image, listing_entry, make_world,
    manifest_bytes, tag,
)

from openmedia_updater import engine as engine_module  # noqa: E402


def mutating(world) -> list[list[str]]:
    verbs = {"stop", "up", "pull", "run"}
    return [c for c in world.docker.calls if c[:2] == ["docker", "compose"] and c[8] in verbs]


# ---------------------------------------------------------------- US1: installs itself


def test_nothing_new_changes_nothing_and_sends_nothing(tmp_path):
    world = make_world(tmp_path, releases=[9, 8])
    assert world.engine.run() == "up_to_date"
    assert mutating(world) == []
    assert world.messages() == []
    assert world.verifier.calls == []


def test_newer_release_is_verified_installed_watched_saved_and_announced(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.images.add(image(7))
    start = world.clock.now()
    assert world.engine.run() == "updated"
    state = world.state()
    assert state["left"] == {"version": tag(10), "image": image(10)}
    assert state["attempt"] is None
    assert world.selected() == image(10)
    assert world.docker.container.image == image(10)
    assert world.messages() == ["OpenMedia updated from v0.1.0-preview.9 to v0.1.0-preview.10."]
    assert world.telegram.sent[0][0] == SENTINEL_CHAT
    assert world.clock.now() - start >= engine_module.WATCH
    assert world.verifier.calls == [tag(10)]
    # 008 order: verify, config, pull, check-config, then stop the previous before starting.
    verbs = [c[8] for c in mutating(world)]
    assert verbs == ["pull", "run", "stop", "up"]
    # The previous image stays for rollback; older ones are pruned.
    assert image(9) in world.docker.images and image(7) not in world.docker.images


def test_every_compose_call_uses_an_empty_environment_and_a_digest(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.engine.run()
    for argv, env in zip(world.docker.calls, world.docker.envs):
        assert set(env) <= {"PATH", "OPENMEDIA_IMAGE"}
        if argv[:2] == ["docker", "compose"]:
            assert argv[2:8] == ["--project-name", "openmedia", "--env-file", str(world.deploy_dir / "deploy.env"),
                                 "--file", str(world.deploy_dir / "compose.yaml")]


def test_only_the_newest_of_several_new_releases_is_installed(tmp_path):
    world = make_world(tmp_path, releases=[9, 10, 11])
    assert world.engine.run() == "updated"
    assert world.state()["left"]["version"] == tag(11)
    assert world.verifier.calls == [tag(11)]


@pytest.mark.parametrize("entry", [
    listing_entry(10, title="v0.1.0-preview.10 — incomplete preview"),
    listing_entry(10, title="v0.1.0-preview.10 — INCOMPLETE preview"),
    listing_entry(10, draft=True),
    listing_entry(10, immutable=False),
    {"tag_name": "sources-v0.1.0-preview.10", "name": "Matching sources", "draft": False, "immutable": True},
])
def test_unfinished_or_non_image_releases_are_ignored(tmp_path, entry):
    world = make_world(tmp_path, releases=[9])
    world.http.entries.append(entry)
    assert world.engine.run() == "up_to_date"
    assert world.messages() == []


def test_an_older_release_is_never_installed(tmp_path):
    world = make_world(tmp_path, running=10, releases=[9, 10])
    assert world.engine.run() == "up_to_date"


def test_a_bad_signature_is_rejected_once_and_never_installed(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.verifier.verdicts[tag(10)] = ["signature"]
    assert world.engine.run() == "rejected"
    assert mutating(world) == []
    assert tag(10) in world.state()["rejected"]
    assert world.messages() == ["OpenMedia rejected v0.1.0-preview.10: signature or identity check failed. "
                                "It will not be installed."]
    assert world.engine.run() == "up_to_date"
    assert world.verifier.calls == [tag(10)]
    assert len(world.messages()) == 1


def test_a_signature_failure_while_sigstore_is_unreachable_is_transient(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.http.tuf_reachable = False
    world.verifier.verdicts[tag(10)] = ["signature"] * 10
    for _ in range(7):
        assert world.engine.run() == "fetch_failed"
    assert world.state()["rejected"] == {}
    assert world.messages() == ["OpenMedia could not fetch or verify v0.1.0-preview.10 for 6 checks in a row. "
                                "It keeps trying."]


def test_a_damaged_download_is_fetched_again_once(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.verifier.verdicts[tag(10)] = ["content", "ok"]
    assert world.engine.run() == "updated"
    assert world.verifier.calls == [tag(10), tag(10)]


def test_content_mismatch_twice_is_a_rejection(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.verifier.verdicts[tag(10)] = ["content", "content"]
    assert world.engine.run() == "rejected"
    assert "content does not match the signed manifest" in world.messages()[0]


def test_a_manifest_naming_another_version_is_rejected(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.http.manifests[tag(10)] = manifest_bytes(10, version=tag(11))
    assert world.engine.run() == "rejected"
    assert mutating(world) == []


def test_network_failures_are_retried_and_reported_once_after_six(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.http.get_error[tag(10)] = FetchError("network")
    outcomes = [world.engine.run() for _ in range(8)]
    assert outcomes == ["fetch_failed"] * 8
    assert len(world.messages()) == 1
    del world.http.get_error[tag(10)]
    assert world.engine.run() == "updated"
    assert world.state()["fetch_failures"] == {}


def test_listing_failures_are_reported_once_after_six(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.http.listing_error = True
    for _ in range(8):
        assert world.engine.run() == "fetch_failed"
    assert world.messages() == ["OpenMedia could not check for releases for 6 checks in a row. It keeps trying."]


def test_telegram_unreachable_means_the_bot_is_not_stopped(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.telegram.reachable = lambda now: False
    assert world.engine.run() == "telegram_unreachable"
    assert [c[8] for c in mutating(world)] == ["pull", "run"]
    assert world.docker.container.image == image(9) and world.docker.container.running


@pytest.mark.parametrize("operation", ["config", "check"])
def test_a_failed_configuration_check_never_stops_the_bot(tmp_path, operation):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.fail[operation] = {image(10)}
    assert world.engine.run() == "failed_check"
    assert not any(c[8] in ("stop", "up") for c in mutating(world))
    assert tag(10) in world.state()["failed"]
    assert world.messages() == ["OpenMedia did not install v0.1.0-preview.10: configuration check failed. "
                                "The running version was not stopped."]
    assert world.engine.run() == "up_to_date"


def test_a_failed_pull_is_transient(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.fail["pull"] = {image(10)}
    assert world.engine.run() == "fetch_failed"
    assert world.state()["failed"] == {}


def test_dry_run_changes_nothing(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    before = world.store.path.read_text()
    assert world.engine.run(dry_run=True) == "would_update"
    assert mutating(world) == []
    assert world.store.path.read_text() == before
    assert world.messages() == []


# ---------------------------------------------------------------- US2: rollback


def test_a_candidate_never_healthy_is_rolled_back_and_marked_failed(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda elapsed: "starting"
    assert world.engine.run() == "rolled_back"
    state = world.state()
    assert state["left"]["version"] == tag(9)
    assert world.selected() == image(9)
    assert world.docker.container.image == image(9) and world.docker.container.running
    assert state["failed"][tag(10)]["reason"] == "not healthy within 180 seconds"
    assert world.messages() == [
        "OpenMedia rolled back from v0.1.0-preview.10 to v0.1.0-preview.9: not healthy within 180 seconds. "
        "v0.1.0-preview.10 will not be tried again."]
    assert world.engine.run() == "up_to_date"


def test_a_candidate_that_does_not_start_is_rolled_back(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.fail["start"] = {image(10)}
    assert world.engine.run() == "rolled_back"
    assert world.state()["failed"][tag(10)]["reason"] == "did not start"
    assert world.docker.container.image == image(9)


def test_an_outage_during_the_start_wait_is_not_blamed_on_the_release(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda elapsed: "starting"
    swap = {}

    def reachable(now):
        if "at" not in swap:
            # The pre-swap probe succeeds; the outage starts once the candidate starts.
            if world.docker.container and world.docker.container.image == image(10):
                swap["at"] = now
            else:
                return True
        return False
    world.telegram.reachable = reachable
    assert world.engine.run() == "rolled_back"
    assert world.state()["failed"] == {}
    assert world.messages()[0].endswith("Telegram was unreachable. v0.1.0-preview.10 will be tried again later.")


def test_unhealthy_during_the_watch_is_rolled_back(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda e: "healthy" if 30 <= e < 200 else ("starting" if e < 30 else "unhealthy")
    assert world.engine.run() == "rolled_back"
    assert world.state()["failed"][tag(10)]["reason"] == "unhealthy during the watch"


def test_a_restart_during_the_watch_is_rolled_back(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.restarts[image(10)] = lambda e: 1 if e > 300 else 0
    assert world.engine.run() == "rolled_back"
    assert world.state()["failed"][tag(10)]["reason"] == "restarted during the watch"


def test_an_outage_during_the_watch_pauses_it_instead_of_failing(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    started = {}

    def health(elapsed):
        started.setdefault("t", world.clock.now() - elapsed)
        if elapsed < 30:
            return "starting"
        # Telegram is down from 100 s to 400 s; the health check needs ~90 s to recover.
        return "unhealthy" if 160 <= elapsed < 490 else "healthy"

    def reachable(now):
        if "t" not in started:
            return True
        return not (100 <= now - started["t"] < 400)
    world.docker.health[image(10)] = health
    world.telegram.reachable = reachable
    begin = world.clock.now()
    assert world.engine.run() == "updated"
    assert world.clock.now() - begin >= engine_module.WATCH + 300


def test_a_watch_that_cannot_finish_within_two_hours_is_rolled_back_without_blame(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    started = {}

    def health(elapsed):
        started.setdefault("t", world.clock.now() - elapsed)
        return "healthy" if elapsed >= 30 else "starting"
    world.docker.health[image(10)] = health
    world.telegram.reachable = lambda now: "t" not in started or now - started["t"] < 60
    assert world.engine.run() == "rolled_back"
    assert world.state()["failed"] == {}
    assert "the watch did not finish within 2 hours" in world.messages()[0]


def test_a_rollback_leaves_an_unhealthy_previous_version_running(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda e: "starting"
    world.docker.health[image(9)] = lambda e: "unhealthy"
    assert world.engine.run() == "rolled_back"
    assert world.docker.container.image == image(9) and world.docker.container.running
    assert world.selected() == image(9)
    assert world.state()["manual_attention"] is None


def test_a_previous_version_that_keeps_crashing_needs_manual_attention(tmp_path):
    world = make_world(tmp_path, releases=[9, 10, 11])
    world.docker.health[image(11)] = lambda e: "starting"
    # The original container has run for an hour; only the restarted previous version crashes.
    world.docker.restarts[image(9)] = lambda e: int(e // 60) if e < 3000 else 0
    assert world.engine.run() == "manual_attention"
    assert world.state()["manual_attention"] is not None
    assert world.messages()[-1] == ("OpenMedia needs manual attention: v0.1.0-preview.9 did not stay running while "
                                    "rolling back from v0.1.0-preview.11 to v0.1.0-preview.9. Updates are stopped.")
    calls = len(world.docker.calls)
    assert world.engine.run() == "manual_attention"
    assert len(world.docker.calls) == calls


def test_a_previous_version_that_never_starts_needs_manual_attention(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda e: "starting"
    world.docker.running_fn[image(9)] = lambda e: e > 3000
    assert world.engine.run() == "manual_attention"


# ---------------------------------------------------------------- US3: operator control


def test_a_bot_stopped_by_the_operator_is_left_stopped_and_reported_once(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.container.running = False
    assert world.engine.run() == "paused"
    assert world.engine.run() == "paused"
    assert not world.docker.container.running
    assert mutating(world) == []
    assert world.messages() == ['OpenMedia updater paused: the bot was stopped outside the updater. '
                                'Run "openmedia-updater resume" when done.']


def test_a_manual_downgrade_is_not_undone(tmp_path):
    world = make_world(tmp_path, releases=[8, 9, 10])
    world.docker.images.add(image(8))
    world.docker.container = FakeContainer("c9", image(8), world.clock.now())
    world.engine.deployment.persist(image(8))
    assert world.engine.run() == "paused"
    assert world.state()["paused"]["reason"] == "a different version is running"
    assert world.docker.container.image == image(8)


def test_a_changed_selection_pauses(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.engine.deployment.persist(image(8))
    assert world.engine.run() == "paused"
    assert world.state()["paused"]["reason"] == "the saved selection changed outside the updater"


def test_resume_adopts_the_running_verified_release(tmp_path):
    world = make_world(tmp_path, releases=[8, 9, 10])
    world.docker.images.add(image(8))
    world.docker.container = FakeContainer("c9", image(8), world.clock.now())
    world.engine.deployment.persist(image(8))
    world.engine.run()
    world.engine.state = world.store.load()
    assert world.engine.adopt() == (True, tag(8))
    assert world.state()["paused"] is None
    assert world.engine.run() == "updated"
    assert world.state()["left"]["version"] == tag(10)


def test_resume_is_refused_while_the_bot_is_stopped(tmp_path):
    world = make_world(tmp_path, releases=[9])
    world.docker.container.running = False
    world.engine.run()
    world.engine.state = world.store.load()
    assert world.engine.adopt() == (False, "the bot is not running")


def test_resume_refuses_an_unverified_image(tmp_path):
    world = make_world(tmp_path, releases=[9], left=False)
    world.docker.container = FakeContainer("c9", image(5), world.clock.now())
    world.engine.deployment.persist(image(5))
    world.engine.state = world.store.load()
    assert world.engine.adopt() == (False, "the running image is not a verified release")


def test_without_a_starting_point_the_updater_stays_paused(tmp_path):
    world = make_world(tmp_path, releases=[9, 10], left=False)
    assert world.engine.run() == "paused"
    assert world.state()["paused"]["reason"] == "the running image is not a verified release"
    assert mutating(world) == []


def test_a_pause_request_is_honoured_before_anything_is_stopped(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.store.request_pause()
    assert world.engine.run() == "paused"
    assert not any(c[8] in ("stop", "up") for c in mutating(world))
    assert not world.store.pause_requested()


def test_a_pause_request_during_an_attempt_lets_it_finish_first(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])

    def on_call(argv):
        if argv[:2] == ["docker", "compose"] and argv[8] == "up":
            world.store.request_pause()
    world.docker.on_call = on_call
    assert world.engine.run() == "updated"
    assert world.state()["paused"]["reason"] == "operator"


def test_undelivered_messages_are_kept_and_sent_later_in_order(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    world.telegram.deliver = False
    world.docker.container.running = False
    world.engine.run()
    assert world.messages() == []
    assert len(world.state()["outbox"]) == 1
    world.telegram.deliver = True
    world.engine.run()
    assert len(world.messages()) == 1
    assert world.state()["outbox"] == []


def test_the_outbox_keeps_the_twenty_newest(tmp_path):
    world = make_world(tmp_path, releases=[9])
    state = world.store.load()
    state["outbox"] = [{"kind": "paused", "text": f"m{i}", "created_at": "x"} for i in range(25)]
    world.store.save(state)
    assert [m["text"] for m in world.store.load()["outbox"]] == [f"m{i}" for i in range(5, 25)]


def test_a_second_run_while_one_holds_the_lock_does_nothing(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    with world.store.locked() as held:
        assert held
        assert world.engine.run() == "busy"
    assert mutating(world) == []


def test_an_operator_change_while_preparing_is_respected(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])

    def on_call(argv):
        if argv[:2] == ["docker", "compose"] and argv[8] == "run":
            world.docker.container.running = False   # the operator stops the bot meanwhile
    world.docker.on_call = on_call
    assert world.engine.run() == "paused"
    assert not any(c[8] in ("stop", "up") for c in mutating(world))
    assert world.state()["attempt"] is None


def test_a_single_docker_hiccup_during_the_watch_is_not_a_failure(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])

    def on_call(argv):
        if argv[:2] == ["docker", "compose"] and argv[8] == "up":
            world.docker.inspect_failures = 0
            world.clock.sleep(0)
    world.docker.on_call = on_call
    original = world.engine._watch

    def watch(base):
        world.docker.inspect_failures = 2
        return original(base)
    world.engine._watch = watch
    assert world.engine.run() == "updated"


def test_a_crashing_candidate_stays_a_failure_after_repeated_unknown_answers(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    original = world.engine._watch

    def watch(base):
        world.docker.inspect_failures = 3
        return original(base)
    world.engine._watch = watch
    assert world.engine.run() == "rolled_back"
    assert world.state()["failed"][tag(10)]["reason"] == "stopped during the watch"


def test_a_previous_version_restarting_through_an_outage_is_left_to_recover(tmp_path):
    # The bot exits when Telegram is unreachable and Docker restarts it; that is not a crash.
    world = make_world(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda e: "starting"
    world.docker.health[image(9)] = lambda e: "unhealthy"
    world.docker.restarts[image(9)] = lambda e: int(e // 30) if e < 3000 else 0
    swapped = {}

    def reachable(now):
        if world.docker.container.image == image(10):
            swapped["yes"] = True
        return "yes" not in swapped
    world.telegram.reachable = reachable
    assert world.engine.run() == "rolled_back"
    state = world.state()
    assert state["manual_attention"] is None and state["failed"] == {}
    assert world.selected() == image(9) and world.docker.container.image == image(9)


def test_restarts_during_an_outage_in_the_watch_are_not_a_failure(tmp_path):
    world = make_world(tmp_path, releases=[9, 10])
    started = {}

    def restarts(elapsed):
        started.setdefault("t", world.clock.now() - elapsed)
        return 2 if elapsed >= 150 else 0

    def reachable(now):
        return "t" not in started or not (100 <= now - started["t"] < 300)
    world.docker.restarts[image(10)] = restarts
    world.telegram.reachable = reachable
    assert world.engine.run() == "updated"


def test_healthy_after_helper_is_monotonic():
    assert healthy_after(30)(29) == "starting" and healthy_after(30)(30) == "healthy"


# ---------------------------------------------------------------- local mode (011 T015)

def local(tmp_path, **kwargs):
    return make_world(tmp_path, local=True, **kwargs)


def test_local_mode_update_succeeds_and_announces_through_the_bot(tmp_path):
    world = local(tmp_path, releases=[9, 10])
    assert world.engine.run() == "updated"
    assert world.state()["left"]["version"] == tag(10)
    assert len(world.messages()) == 1
    argv, env, stdin, timeout = world.docker.notice_calls[0]
    assert argv[8:] == ["exec", "-T", "openmedia", "python", "-m", "openmedia", "--send-notice", str(SENTINEL_CHAT)]
    assert env == {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"} and timeout == 30 and stdin == world.messages()[0]


def test_local_mode_probes_are_tokenless_heads_at_every_call_site(tmp_path):
    world = local(tmp_path, releases=[9, 10])
    assert world.engine.run() == "updated"
    assert world.net.requests and all(r == ("HEAD", "https://api.telegram.org/") for r in world.net.requests)
    assert len(world.net.requests) > 3  # pre-swap gate, start wait, watch, ...
    assert world.net.tokens_seen == []


def test_local_mode_no_token_request_even_on_failing_paths(tmp_path):
    world = local(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda e: "starting"
    assert world.engine.run() == "rolled_back"
    assert world.net.tokens_seen == []
    assert all("/bot" not in url for _, url in world.net.requests)


def test_local_mode_telegram_unreachable_means_the_bot_is_not_stopped(tmp_path):
    world = local(tmp_path, releases=[9, 10])
    world.net.reachable = lambda now: False
    assert world.engine.run() == "telegram_unreachable"
    assert [c[8] for c in mutating(world)] == ["pull", "run"]
    assert world.docker.container.image == image(9) and world.docker.container.running


def test_local_mode_a_broken_release_still_ends_failed(tmp_path):
    world = local(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda elapsed: "starting"
    assert world.engine.run() == "rolled_back"
    state = world.state()
    assert state["failed"][tag(10)]["reason"] == "not healthy within 180 seconds"
    assert world.docker.container.image == image(9)
    assert len(world.messages()) == 1
    assert world.engine.run() == "up_to_date"


def test_local_mode_an_outage_is_still_not_blamed_on_the_release(tmp_path):
    world = local(tmp_path, releases=[9, 10])
    world.docker.health[image(10)] = lambda elapsed: "starting"
    swap = {}

    def reachable(now):
        if "at" not in swap:
            if world.docker.container and world.docker.container.image == image(10):
                swap["at"] = now
            else:
                return True
        return False
    world.net.reachable = reachable
    assert world.engine.run() == "rolled_back"
    assert world.state()["failed"] == {}
    assert world.messages()[0].endswith("Telegram was unreachable. v0.1.0-preview.10 will be tried again later.")


def test_local_mode_an_outage_during_the_watch_pauses_it_instead_of_failing(tmp_path):
    world = local(tmp_path, releases=[9, 10])
    started = {}

    def health(elapsed):
        started.setdefault("t", world.clock.now() - elapsed)
        if elapsed < 30:
            return "starting"
        return "unhealthy" if 160 <= elapsed < 490 else "healthy"

    def reachable(now):
        if "t" not in started:
            return True
        return not (100 <= now - started["t"] < 400)
    world.docker.health[image(10)] = health
    world.net.reachable = reachable
    begin = world.clock.now()
    assert world.engine.run() == "updated"
    assert world.clock.now() - begin >= engine_module.WATCH + 300
    assert world.net.tokens_seen == []


def test_local_mode_notices_due_while_the_bot_is_stopped_are_held_and_flushed_next_run(tmp_path):
    world = local(tmp_path, releases=[9])
    state = world.store.load()
    state["outbox"] = [{"kind": "paused", "text": "held", "created_at": "x"}]
    world.store.save(state)
    world.docker.container.running = False  # the bot is down: --send-notice has nothing to exec into
    world.engine.run()
    assert world.messages() == []
    queued = [m["text"] for m in world.state()["outbox"]]
    assert queued[0] == "held"  # a notice the run itself raised (operator stop) queues behind it
    world.docker.container.running = True
    world.engine.run()
    assert world.messages() == queued
    assert world.state()["outbox"] == []


def test_local_mode_a_notice_that_fails_stays_queued_and_does_not_block_the_update(tmp_path):
    world = local(tmp_path, releases=[9, 10])
    world.docker.notice_fails = True
    assert world.engine.run() == "updated"
    assert len(world.state()["outbox"]) == 1 and world.messages() == []
    world.docker.notice_fails = False
    world.engine.run()
    assert len(world.messages()) == 1 and world.state()["outbox"] == []


def test_local_mode_rollback_to_a_pre_011_container_keeps_the_notice_queued(tmp_path):
    world = local(tmp_path, releases=[9, 10])
    world.docker.notice_images = {image(10)}   # only the candidate is 011 or later
    world.docker.health[image(10)] = lambda elapsed: "starting"
    assert world.engine.run() == "rolled_back"
    assert world.docker.container.image == image(9)
    assert world.messages() == []
    assert len(world.state()["outbox"]) == 1
    world.engine.run()
    assert len(world.state()["outbox"]) == 1       # still pre-011: still queued
    world.docker.notice_images = None
    world.engine.run()
    assert len(world.messages()) == 1 and world.state()["outbox"] == []


def test_local_mode_never_reads_the_token_file(tmp_path):
    world = local(tmp_path, releases=[9, 10])
    assert not (world.deploy_dir / "token").exists()
    assert world.engine.run() == "updated"
