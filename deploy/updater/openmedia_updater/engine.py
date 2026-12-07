"""One update check: reconcile, decide, verify, swap, watch, persist or roll back, notify.

The order and the Compose calls follow the 008 deploy guide's update and rollback blocks; the
differences are deliberate and specified in ``specs/010-automatic-updates``:

- the candidate is watched for 10 minutes of Telegram-reachable time before the selection is
  saved (FR-010, FR-011);
- a rollback leaves the previous version running even while it is unhealthy, and stops only
  on a crash (FR-015, FR-016);
- an attempt record is written before anything is stopped, so a run after an interruption can
  always restore a known state (FR-017, research R6).
"""

from __future__ import annotations

import datetime
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from openmedia_updater import releases
from openmedia_updater.compose import Deployment
from openmedia_updater.releases import FetchError, Http, ReleaseRejected
from openmedia_updater.state import OUTBOX_LIMIT, Store
from openmedia_updater.telegram import Telegram, TelegramError
from openmedia_updater.verify import CONTENT, OK, SIGNATURE, Verifier
from openmedia_updater.versions import Version

START_WAIT = 180
WATCH = 600
WATCH_CAP = 7200
POLL = 15
REACHABLE_BEFORE_UNHEALTHY = 120
PREVIOUS_STABLE = 600
RESTART_LIMIT = 3
NOT_RUNNING_POLLS = 3
FETCH_NOTIFY = 6
INTERRUPTION_LIMIT = 2

# Fixed reason phrases (contracts/updater-cli.md); no exception text reaches a message.
NOT_HEALTHY = "not healthy within 180 seconds"
DID_NOT_START = "did not start"
STOPPED_WATCH = "stopped during the watch"
RESTARTED_WATCH = "restarted during the watch"
UNHEALTHY_WATCH = "unhealthy during the watch"
CONFIG_FAILED = "configuration check failed"
SIGNATURE_FAILED = "signature or identity check failed"
CONTENT_FAILED = "content does not match the signed manifest"
STOPPED_OUTSIDE = "the bot was stopped outside the updater"
OTHER_VERSION = "a different version is running"
SELECTION_CHANGED = "the saved selection changed outside the updater"
UNVERIFIED = "the running image is not a verified release"
OUTAGE = "Telegram was unreachable"
CAP = "the watch did not finish within 2 hours"
INTERRUPTED = "the update was interrupted"
PREVIOUS_DID_NOT_STOP = "the previous version did not stop"


@dataclass
class Clock:
    now: Callable[[], float]
    sleep: Callable[[float], None]


def _iso(timestamp: float) -> str:
    return datetime.datetime.fromtimestamp(timestamp, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Engine:
    def __init__(self, *, store: Store, deployment: Deployment, http: Http, verifier: Verifier,
                 telegram: Telegram, chat_id: int, clock: Clock, out: Callable[[str], None]) -> None:
        self.store = store
        self.deployment = deployment
        self.http = http
        self.verifier = verifier
        self.telegram = telegram
        self.chat_id = chat_id
        self.clock = clock
        self.out = out
        self.state: dict = {}
        self.dry = False

    # ------------------------------------------------------------------ bookkeeping

    def _save(self) -> None:
        if self.dry:
            return
        self.store.save(self.state)
        # Keep working on the same dict (callers hold references into it); mirror the trim.
        self.state["outbox"] = self.state["outbox"][-OUTBOX_LIMIT:]

    def _log(self, event: str, **fields: object) -> None:
        self.out(" ".join([event, *(f"{k}={v}" for k, v in fields.items())]))

    def _notify(self, kind: str, text: str) -> None:
        if self.dry:
            self._log("message", outcome="dry_run", kind=kind)
            return
        self.state["outbox"].append({"kind": kind, "text": text, "created_at": _iso(self.clock.now())})
        self._save()
        self._flush()

    def _flush(self) -> None:
        while self.state["outbox"]:
            message = self.state["outbox"][0]
            try:
                self.telegram.send(self.chat_id, message["text"])
            except TelegramError as exc:
                self._log("message", outcome="queued", kind=message["kind"], reason=exc.kind)
                return
            self.state["outbox"].pop(0)
            self._save()
            self._log("message", outcome="sent", kind=message["kind"])

    def _pause(self, reason: str, *, notify: bool = True) -> str:
        self.state["paused"] = {"reason": reason, "since": _iso(self.clock.now())}
        self._save()
        self._log("paused", reason=repr(reason))
        if notify:
            self._notify("paused", f'OpenMedia updater paused: {reason}. Run "openmedia-updater resume" when done.')
        return "paused"

    def _take_pause_request(self) -> bool:
        if not self.store.pause_requested():
            return False
        self.store.clear_pause_request()
        if self.state["paused"] is None:
            self._pause("operator", notify=False)
        return True

    def _transient(self, version: str) -> str:
        record = self.state["fetch_failures"].setdefault(version, {"count": 0, "notified": False})
        record["count"] += 1
        self._save()
        self._log("fetch", outcome="failed", version=version, count=record["count"])
        if record["count"] >= FETCH_NOTIFY and not record["notified"]:
            record["notified"] = True
            self._save()
            self._notify("fetch_failing", f"OpenMedia could not fetch or verify {version} for "
                         f"{FETCH_NOTIFY} checks in a row. It keeps trying.")
        return "fetch_failed"

    def _reject(self, version: str, reason: str) -> str:
        self.state["rejected"][version] = {"reason": reason, "at": _iso(self.clock.now())}
        self.state["fetch_failures"].pop(version, None)
        self._save()
        self._log("rejected", version=version, reason=repr(reason))
        self._notify("rejected", f"OpenMedia rejected {version}: {reason}. It will not be installed.")
        return "rejected"

    def _fail_check(self, version: str, reason: str) -> str:
        self.state["failed"][version] = {"reason": reason, "at": _iso(self.clock.now())}
        self.state["fetch_failures"].pop(version, None)
        self._save()
        self._log("failed_check", version=version, reason=repr(reason))
        self._notify("failed_check", f"OpenMedia did not install {version}: {reason}. "
                     "The running version was not stopped.")
        return "failed_check"

    # ------------------------------------------------------------------ entry points

    def run(self, *, dry_run: bool = False) -> str:
        with self.store.locked() as acquired:
            if not acquired:
                self._log("check", outcome="busy")
                return "busy"
            self.state = self.store.load()
            self.dry = dry_run
            if not dry_run:
                self._flush()
            if self.state["manual_attention"] is not None:
                # Nothing runs until the operator clears it, not even reconciliation (FR-016).
                outcome = "manual_attention"
            elif self.state["attempt"] is not None and self.state["paused"] is not None:
                # The operator paused after an interruption and is finishing by hand (FR-018).
                outcome = "paused"
            elif self.state["attempt"] is not None and not dry_run:
                # Restore a known state first; the candidate gets its next try at the next check.
                outcome = "reconciled:" + self._reconcile()
            else:
                outcome = self._check(dry_run=dry_run)
            if not dry_run:
                self._take_pause_request()
                self.state["last_check"] = {"at": _iso(self.clock.now()), "outcome": outcome}
                self._save()
            self._log("check", outcome=outcome)
            self.dry = False
            return outcome

    def _check(self, *, dry_run: bool) -> str:
        if self.state["manual_attention"] is not None:
            return "manual_attention"
        if self.state["paused"] is not None:
            return "paused"
        if not dry_run and self._take_pause_request():
            return "paused"
        left = self.state["left"]
        ownership = UNVERIFIED if left is None else self._ownership(left["image"])
        if ownership is not None:
            if dry_run:
                self._log("dry_run", would_pause=repr(ownership))
                return "would_pause"
            return self._pause(ownership)
        try:
            listing = self.http.listing()
        except FetchError:
            self.state["listing_failures"] += 1
            self._save()
            if self.state["listing_failures"] == FETCH_NOTIFY:
                self._notify("fetch_failing", f"OpenMedia could not check for releases for "
                             f"{FETCH_NOTIFY} checks in a row. It keeps trying.")
            return "fetch_failed"
        self.state["listing_failures"] = 0
        excluded = set(self.state["failed"]) | set(self.state["rejected"])
        candidate = releases.newest_candidate(listing, Version.parse(left["version"]), excluded)
        if candidate is None:
            return "up_to_date"
        prepared = self._prepare(candidate.tag, dry_run=dry_run)
        if not isinstance(prepared, releases.Manifest):
            return prepared
        if dry_run:
            self._log("dry_run", would_install=candidate.tag)
            return "would_update"
        if self._take_pause_request():
            return "paused"
        if not self.telegram.probe():
            return "telegram_unreachable"
        # Preparing can take minutes; the operator may have changed the server meanwhile.
        ownership = self._ownership(left["image"])
        if ownership is not None:
            return self._pause(ownership)
        self.state["attempt"] = {
            "phase": "swapping",
            "previous": dict(left),
            "candidate": {"version": candidate.tag, "image": prepared.image},
            "started_at": None,
            "reason": None,
        }
        self._save()
        return self._swap()

    def _ownership(self, image: str) -> str | None:
        """FR-018: None when the server is as the updater left it, else the pause reason."""
        container = self.deployment.current()
        if container is None or not container.running:
            return STOPPED_OUTSIDE
        if container.image != image:
            return OTHER_VERSION
        if self.deployment.selected() != image:
            return SELECTION_CHANGED
        return None

    # ------------------------------------------------------------------ prepare

    def _prepare(self, version: str, *, dry_run: bool) -> releases.Manifest | str:
        work = self.store.directory / "work"
        work.mkdir(mode=0o700, parents=True, exist_ok=True)
        manifest = None
        for attempt in (1, 2):
            directory = Path(tempfile.mkdtemp(prefix="release-", dir=work))
            try:
                try:
                    manifest = releases.fetch(self.http, version, directory)
                except FetchError:
                    return self._transient(version)
                except ReleaseRejected as exc:
                    return self._reject(version, exc.reason)
                verdict = self.verifier.verify(directory, manifest)
            finally:
                shutil.rmtree(directory, ignore_errors=True)
            if verdict == OK:
                break
            if verdict == CONTENT:
                if attempt == 1:
                    continue
                return self._reject(version, CONTENT_FAILED)
            if verdict == SIGNATURE:
                if self.http.reachable(releases.TUF_CDN):
                    return self._reject(version, SIGNATURE_FAILED)
                return self._transient(version)
            return self._transient(version)
        assert manifest is not None
        self.state["fetch_failures"].pop(version, None)
        self._save()
        self._log("verified", version=version)
        if dry_run:
            return manifest
        image = manifest.image
        if not self.deployment.config_ok(image):
            return self._fail_check(version, CONFIG_FAILED)
        if not self.deployment.pull(image):
            return self._transient(version)
        if not self.deployment.check_config(image):
            return self._fail_check(version, CONFIG_FAILED)
        return manifest

    # ------------------------------------------------------------------ swap and watch

    def _swap(self) -> str:
        attempt = self.state["attempt"]
        previous, candidate = attempt["previous"]["image"], attempt["candidate"]["image"]
        self._log("swap", phase="stopping", previous=attempt["previous"]["version"],
                  candidate=attempt["candidate"]["version"])
        if not self.deployment.stop(previous):
            return self._rollback(PREVIOUS_DID_NOT_STOP, kind="stop")
        attempt["started_at"] = self.clock.now()
        self._save()
        if not self.deployment.start(candidate):
            return self._rollback(DID_NOT_START, kind="failed")
        deadline = attempt["started_at"] + START_WAIT
        outage = False
        while True:
            if not self.telegram.probe():
                outage = True
            container = self.deployment.current()
            if container and container.running and container.image == candidate and container.health == "healthy":
                break
            if self.clock.now() >= deadline:
                if outage:
                    return self._rollback(OUTAGE, kind="outage")
                return self._rollback(NOT_HEALTHY, kind="failed")
            self.clock.sleep(5)
        attempt = self.state["attempt"]
        attempt["phase"] = "watching"
        self._save()
        self._log("swap", phase="watching", candidate=attempt["candidate"]["version"])
        return self._watch(container.restart_count)

    def _watch(self, base_restarts: int) -> str:
        attempt = self.state["attempt"]
        candidate = attempt["candidate"]["image"]
        accrued = 0.0
        reachable_since: float | None = None
        last: float | None = None
        not_running = 0
        unknown = 0
        while True:
            now = self.clock.now()
            if now - attempt["started_at"] >= WATCH_CAP:
                return self._rollback(CAP, kind="cap")
            reachable = self.telegram.probe()
            container = self.deployment.current()
            if container is None:
                # Docker did not answer or the container is gone; decide only on repetition.
                unknown += 1
                if unknown >= NOT_RUNNING_POLLS:
                    return self._rollback(STOPPED_WATCH, kind="failed")
                self.clock.sleep(POLL)
                continue
            unknown = 0
            if container.image != candidate:
                return self._rollback(STOPPED_WATCH, kind="failed")
            if reachable:
                if reachable_since is None:
                    reachable_since = now
                elif last is not None:
                    accrued += now - last
                last = now
            else:
                reachable_since = None
                last = None
            settled = reachable_since is not None and now - reachable_since >= REACHABLE_BEFORE_UNHEALTHY
            if not settled:
                # The bot exits when it cannot reach Telegram and Docker restarts it; during an
                # outage and shortly after, restarts and stops are not the release's fault.
                base_restarts = max(base_restarts, container.restart_count)
                not_running = 0
            elif container.restart_count > base_restarts:
                return self._rollback(RESTARTED_WATCH, kind="failed")
            elif not container.running:
                not_running += 1
                if not_running >= 2:
                    return self._rollback(STOPPED_WATCH, kind="failed")
            else:
                not_running = 0
            if container.health == "unhealthy" and settled:
                return self._rollback(UNHEALTHY_WATCH, kind="failed")
            if accrued >= WATCH and container.health == "healthy" and container.running:
                return self._persist()
            self.clock.sleep(POLL)

    def _persist(self) -> str:
        attempt = self.state["attempt"]
        attempt["phase"] = "persisting"
        self._save()
        candidate = attempt["candidate"]
        container = self.deployment.current()
        if container is None or container.image != candidate["image"] or not container.running \
                or container.health != "healthy":
            # Only reachable after an interruption: the watched candidate is no longer healthy.
            return self._rollback(INTERRUPTED, kind="interrupted")
        if not (self.deployment.persist(candidate["image"])
                and self.deployment.confirm(candidate["image"], healthy=False)):
            return self._attention(f"the selection of {candidate['version']} could not be saved")
        previous = attempt["previous"]
        version = candidate["version"]
        self.state["left"] = dict(candidate)
        self.state["attempt"] = None
        self.state["fetch_failures"].pop(version, None)
        self.state["interruptions"].pop(version, None)
        self._save()
        removed = self.deployment.prune({candidate["image"], previous["image"]})
        self._log("updated", previous=previous["version"], version=version, pruned=len(removed))
        self._notify("updated", f"OpenMedia updated from {previous['version']} to {version}.")
        return "updated"

    # ------------------------------------------------------------------ rollback

    def _attention(self, reason: str) -> str:
        self.state["manual_attention"] = {"reason": reason, "since": _iso(self.clock.now())}
        self._save()
        self._log("manual_attention", reason=repr(reason))
        attempt = self.state["attempt"]
        text = f"OpenMedia needs manual attention: {reason}"
        if attempt is not None and attempt["phase"] == "rolling_back":
            text += (f" while rolling back from {attempt['candidate']['version']} to "
                     f"{attempt['previous']['version']}")
        self._notify("manual_attention", text + ". Updates are stopped.")
        return "manual_attention"

    def _rollback(self, reason: str, *, kind: str) -> str:
        """Stop the candidate, run the previous version, save it as the selection."""
        attempt = self.state["attempt"]
        attempt["phase"] = "rolling_back"
        attempt["reason"] = kind + ":" + reason
        self._save()
        previous, candidate = attempt["previous"], attempt["candidate"]
        self._log("rollback", candidate=candidate["version"], previous=previous["version"], reason=repr(reason))
        if not self.deployment.stop(candidate["image"]):
            return self._attention(f"{candidate['version']} could not be stopped")
        image = previous["image"]
        if not self.deployment.image_present(image) and not self.deployment.pull(image):
            return self._attention(f"{previous['version']} is not available")
        if not (self.deployment.config_ok(image) and self.deployment.check_config(image)):
            return self._attention(f"{previous['version']} fails the configuration check")
        if not self.deployment.start(image):
            return self._attention(f"{previous['version']} did not start")
        if not self._previous_stays_running(image):
            return self._attention(f"{previous['version']} did not stay running")
        if not (self.deployment.persist(image) and self.deployment.confirm(image, healthy=False)):
            return self._attention(f"the selection of {previous['version']} could not be saved")
        return self._finish_rollback(reason, kind)

    def _previous_stays_running(self, image: str) -> bool:
        """FR-015/FR-016: the previous version must keep running; health is not required.

        Crashes count only while the server has reached Telegram for 120 s: the bot exits when
        Telegram is unreachable, so during an outage restarts are expected and the restart
        policy recovers it when the outage ends.
        """
        start = self.clock.now()
        base: int | None = None
        not_running = 0
        reachable_since: float | None = None
        while True:
            now = self.clock.now()
            if self.telegram.probe():
                reachable_since = now if reachable_since is None else reachable_since
            else:
                reachable_since = None
            settled = reachable_since is not None and now - reachable_since >= REACHABLE_BEFORE_UNHEALTHY
            container = self.deployment.current()
            if container is not None and container.image != image:
                return False
            running = container is not None and container.running
            if base is None or not settled:
                if container is not None:
                    base = container.restart_count if base is None else max(base, container.restart_count)
                not_running = 0
                if base is None and settled and now - start >= START_WAIT:
                    return False
            else:
                if container is not None and container.restart_count - base >= RESTART_LIMIT:
                    return False
                not_running = 0 if running else not_running + 1
                if not_running >= NOT_RUNNING_POLLS:
                    return False
            if now - start >= PREVIOUS_STABLE:
                return base is not None
            self.clock.sleep(POLL if base is not None else 5)

    def _finish_rollback(self, reason: str, kind: str) -> str:
        attempt = self.state["attempt"]
        previous, candidate = attempt["previous"], attempt["candidate"]
        version = candidate["version"]
        retry = True
        if kind == "failed":
            self.state["failed"][version] = {"reason": reason, "at": _iso(self.clock.now())}
            retry = False
        elif kind == "interrupted":
            count = self.state["interruptions"].get(version, 0) + 1
            self.state["interruptions"][version] = count
            if count >= INTERRUPTION_LIMIT:
                reason = "the update was interrupted twice"
                self.state["failed"][version] = {"reason": reason, "at": _iso(self.clock.now())}
                retry = False
        self.state["left"] = dict(previous)
        self.state["attempt"] = None
        self._save()
        self._log("rolled_back", candidate=version, previous=previous["version"], reason=repr(reason))
        tail = f"{version} will be tried again later." if retry else f"{version} will not be tried again."
        if kind == "stop":
            text = f"OpenMedia did not install {version}: {reason}. {previous['version']} is running."
        else:
            text = f"OpenMedia rolled back from {version} to {previous['version']}: {reason}. {tail}"
        self._notify("rolled_back", text)
        return "rolled_back"

    # ------------------------------------------------------------------ reconcile

    def _reconcile(self) -> str:
        """Bring an interrupted attempt to a known state (research R6)."""
        attempt = self.state["attempt"]
        self._log("reconcile", phase=attempt["phase"], candidate=attempt["candidate"]["version"])
        if attempt["phase"] == "persisting":
            return self._persist()
        if attempt["phase"] == "rolling_back" and attempt.get("reason"):
            kind, _, reason = attempt["reason"].partition(":")
            return self._rollback(reason, kind=kind)
        return self._rollback(INTERRUPTED, kind="interrupted")

    # ------------------------------------------------------------------ operator

    def identify(self, image: str) -> dict | None:
        """The verified release whose index digest is ``image`` (FR-021), or None."""
        for release in releases.accepted(self.http.listing()):
            try:
                raw = self.http.get(releases.DOWNLOAD + release.tag + "/release-manifest.json", releases.SMALL_LIMIT)
                manifest, _ = releases.parse_manifest(raw, release.tag)
            except (FetchError, ReleaseRejected):
                continue
            if manifest.image != image:
                continue
            dry, self.dry = self.dry, True
            try:
                prepared = self._prepare(release.tag, dry_run=True)
            finally:
                self.dry = dry
            if isinstance(prepared, releases.Manifest) and prepared.image == image:
                return {"version": release.tag, "image": image}
            return None
        return None

    def adopt(self) -> tuple[bool, str]:
        """Resume from whatever runs now: it must be running, selected and a verified release."""
        container = self.deployment.current()
        if container is None or not container.running:
            return False, "the bot is not running"
        if self.deployment.selected() != container.image:
            return False, "the running version is not the saved selection"
        left = self.state["left"]
        if left is not None and left["image"] == container.image:
            found = left
        else:
            try:
                found = self.identify(container.image)
            except FetchError:
                return False, "releases could not be fetched; try again"
            if found is None:
                return False, UNVERIFIED
        self.state["left"] = dict(found)
        self.state["paused"] = None
        # The operator has settled the server by hand; an unfinished attempt is obsolete.
        self.state["attempt"] = None
        self.store.clear_pause_request()
        self._save()
        return True, found["version"]
