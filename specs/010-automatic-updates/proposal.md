# Feature 010 input: automatic server updates with rollback

**Recorded**: 2026-12-07

**Branch**: `010-automatic-updates`

**Status**: Agreed design-conversation input for `$speckit-specify` and notes for `$speckit-plan`; not a generated specification. A cold review was folded in on 2026-12-07; the operator answered its two product questions (respect the operator's own changes; outage-aware health).

Two parts:
1. The text to pass to `/speckit-specify`: what is built and why, written for the operator.
2. Notes for `/speckit-plan`: how to build it, using what the repository already has.

---

## Part 1: `/speckit-specify` text

Keep the operator's own OpenMedia server on the newest accepted release without the operator
being present. Today an update is a manual, privileged procedure (feature 008,
`deploy/README.md` "Update a published deployment") that the operator runs at a terminal on
the home network. When they are away, a published release waits: v0.1.0-preview.10 was
released on 2026-12-07 and could not be installed because the operator was at work.

**What the operator gets.** They install an updater on the server once, with administrator
rights, while at home. From then on the server checks for a new release on its own, installs
it, and puts the previous version back if the new one does not work. After every update
attempt that reaches a decision, the bot sends the operator a Telegram message saying what
happened.

**When a new release is installed.** The server checks every 30 minutes, and shortly after
every boot. A release is a candidate when all of these hold:
- it is a published, immutable image release of the canonical repository, and its public
  distribution finished successfully (not a draft, not a `sources-` release, not titled
  incomplete);
- it is newer than the running version by version order (`v0.1.0-preview.10` is newer than
  `v0.1.0-preview.9`; a stable `v0.1.0` is newer than any `v0.1.0-preview.N`);
- it has not already failed or been rejected on this server;
- its signatures verify, using the verifier and verification policy installed on the server
  with the updater, never a copy supplied by the release itself.

A candidate is installed as soon as it is found, unless the server cannot reach Telegram at
that moment (then it waits for the next check). There are no quiet hours: an update costs
about 15 seconds of downtime, during which active requests are cancelled and users resend
their link (the behaviour feature 008 already accepted). An older version than the running
one is never installed, except as a rollback.

**What "works" means.** The new version must pass the existing container health check within
the existing 180-second startup window, then stay healthy for a 10-minute watch period. Watch
time counts only while the server itself can reach Telegram: a Telegram outage pauses the
watch instead of failing the new version. Real media delivery is not tested automatically;
the operator still checks it by hand when convenient.

**Rollback.** If the new version fails its configuration check, fails to start, fails health,
or turns unhealthy during the watch while Telegram is reachable, it is stopped and the version
that was running before the attempt is started again, with the current settings and
credential. That release is recorded as failed on this server and is not tried again; the
next newer release gets a fresh try. The selection on disk always ends naming the version
that is actually running.

**If rollback also fails.** The previous version is started once. A rollback is complete when
the previous version is running, even if an outage keeps it unhealthy: it recovers on its own
when the outage ends. Only if the previous version cannot start or keeps crashing does the
updater stop: no loop, no further attempts, and a message that manual attention is needed.
Attempts resume only after the operator clears that state.

**The operator's own changes are respected.** The updater remembers what it left running.
If at a check the bot is stopped and the updater did not stop it, or a different version is
running or selected than the one it left, the updater does nothing, pauses itself, and tells
the operator once. One command resumes it from whatever is running then. The operator can
also pause and resume it explicitly, for example before maintenance, and the manual
procedures in the deploy guide begin by pausing it.

**Before anything is stopped.** Finding, downloading, verifying, pulling and the offline
configuration check all happen while the current bot keeps running. A failure in any of these
leaves the running bot and its selection untouched.
- A release whose signature, identity or content does not match is rejected permanently and
  the operator is told. A damaged download is fetched again once before it counts as a
  mismatch.
- A network failure (GitHub, registry, signature roots) is retried on the next check. The
  operator is told only when the same release still cannot be fetched after several checks,
  not every 30 minutes.

**Messages to the operator.** One Telegram message per outcome: updated (old → new version,
sent once the watch passes), rolled back (version and short reason), rejected (version and
reason), paused because of an outside change, manual attention needed, or repeated fetch
failure. They are sent by the bot's own account to the operator's chat, set once at install
(the install sends a test message to prove the bot can reach that chat). A check that finds
nothing new sends nothing. A message that cannot be delivered is kept on the server and sent
at a later check.

**Interruptions.** A power cut, reboot or crash at any point of an update ends in a known
state at the first check after boot: either the new version is running, healthy and selected,
or the previous one is running and selected. An interruption is not a release failure; a
release interrupted twice counts as failed. Never two bots polling the same token; never no
bot when a working version exists, except after a deliberate stop by the operator.

**Starting state.** The updater acts only on a server running a published OpenMedia image
that it can match to a verified release. A local build, an unknown image or a stopped bot at
install time leaves it paused, with a message saying why.

**What stays manual.** Installing, upgrading and removing the updater; changing settings or
the token; choosing an older release deliberately; clearing a failed or rejected mark;
clearing "manual attention needed". The updater changes only which release image runs; it
never edits the Compose file, other settings or the credential, and never updates itself.
Reinstalling the updater (for example with a newer verifier) clears earlier rejections, so
those releases are checked again.

**Out of scope.** Updates pushed from GitHub or any inbound access to the server; GitHub
Actions deploying to the server (publication still never deploys); multiple servers;
zero-downtime handover; automatic real-delivery tests; choosing a stable-only channel.

**This amends feature 008.** Its spec says "Updates MUST be operator initiated" (FR-012),
lists "manual updates" as a confirmed constraint and "automatic updates" as out of scope, and
the deploy guide says no automatic rollback occurs and not to add a second process manager.
Feature 010 adds an opt-in automatic path for the operator's own server, scheduled by the
host's existing service manager; the manual procedure stays documented and supported, and
008's rules (one poller per token, `restart: unless-stopped`, deliberate stops respected, no
restart loops on unhealthy status) still hold.

Success looks like: a release published while the operator is away is running on the server
within an hour, the operator learns of it from a Telegram message, and a deliberately broken
release ends with the previous version running and a message saying so.

---

## Part 2: notes for `/speckit-plan`

**Where it runs.** A host-side updater under systemd: a `Type=oneshot` service plus a timer
(`OnBootSec=` a few minutes, `OnUnitActiveSec=30min`, `RandomizedDelaySec=`, `Persistent=`).
Root, because it drives Docker, which is root-equivalent; it adds no capability the manual
procedure does not already use. Host Python 3.11+ standard library only (Ubuntu 24.04 ships
3.12), like the guide's `persist_selected`. Code, units and the install/remove procedure live
in the repository (for example `deploy/updater/`), installed root-owned under `/opt/openmedia/`
with state under `/var/lib/` (exact layout is a plan call). A small CLI covers `status`,
`pause`, `resume`, `clear <version>` and a `--dry-run` check. Constitution III: record the
requirement-based justification for this host component in the plan (operator absence; no
container service is added).

Rejected:
- Updater inside the bot container: it would need the Docker socket, breaking the 008
  hardening (read-only root, no capabilities, UID 10001).
- Watchtower or similar: an extra service, follows tags instead of verified digests, no
  rollback to the last version, no signature check.
- GitHub pushing to the server: needs inbound access and stored credentials, and 008 says
  publication never deploys.

**Reuse the 008 steps, with one deliberate difference.** The update block (verify,
`config --quiet`, `pull`, `run --rm … --check-config`, record previous, `stop_selected`,
`start_checked`, `persist_selected`, `confirm_selection`) is the reference, with the same
`env -i` Compose wrapper, digest grammar and 180 s wait. The difference is rollback: 008's
`start_checked` stops a container that fails health (`deploy/README.md:284`, `:455`); the
automatic rollback must instead leave the previous version running when it is running but
unhealthy, and stop only on crash or failure to start. Selection is persisted after the watch
passes; a state record lets a run after reboot reconcile.

**Reconcile rules (plan must make these a state table).** `restart: unless-stopped` leaves a
container stopped by the updater stopped after reboot, so the boot-time run must:
- interrupted before the candidate started, or while it was starting: make sure no candidate
  runs, start the previous version, count one interruption;
- interrupted during the watch: Docker has restarted the candidate while `deploy.env` still
  names the previous version; restart the watch from zero if the candidate is running, else
  roll back;
- interrupted during rollback: finish the rollback.

Distinguish "stopped by the updater mid-attempt" (from the state record) from "stopped by the
operator" (no attempt in progress) for the pause rule.

**Finding releases and the running version.** Anonymous GitHub REST
(`/repos/hman-pro/openmedia/releases`), no token. Candidate filter: `draft == false`,
`immutable == true`, tag matches `v` + semver, title exactly `<tag> preview` (the accepted
title set by `publish.py:337`; `— incomplete preview` and `— INCOMPLETE preview` excluded).
The title is unsigned and mutable; it only gates. Trust comes from the signatures. Version
order is semver with numeric prerelease comparison. Expected version, source revision and
index digest are read from the release's `release-manifest.json` (`version`,
`source_revision`, `index_digest`); verification proves `release.yml` signed them for that
tag. This replaces the manual guide's "choose them independently"; the trust root becomes the
pinned verifier, policy and `gh` version on the server. The running version is found by
matching the running container's image digest to a verified release's `index_digest`
(image labels are unsigned and only a hint); the result is remembered in state.

**Verification cost.** `validate_release.py verify` hashes every manifest artifact, including
the `sources-VERSION` archives, about 2 GB per release (`validate_bundle`,
`validate_release.py:294-297`). Add an image-only verify mode that checks both signatures, the
index and child manifests, the config joins and the SBOMs, and keeps `source-manifest.json`
(about 9 MB, needed for the inventory join at `:308-317`), but skips the source and notice
archive parts. The full verify stays for manual acceptance and release evidence. Classify
failures: network and download errors (including `gh attestation verify` fetching signature
roots) are transient; checksum mismatch after one re-download, signature and identity
failures are permanent rejections.

**Verifier pinning.** The verifier, policy and checksum-pinned `gh`
(`scripts/release/install_tools.py`) are copied at install time and never replaced by the
updater. A release that needs a newer verifier is rejected, and the message tells the
operator to reinstall the updater from a reviewed checkout (which clears rejections).

**Outage detection.** "Telegram reachable" is checked from the host (for example Bot API
`getMe` with the bot's token, which does not conflict with `getUpdates`). Used before
stopping the old version, during the 180 s wait (unreachable there = interruption, not
failure) and during the watch (pauses the clock). The watch may span several timer runs;
cap its total wall time (plan picks the cap and what happens at it).

**Notifications.** `sendMessage` through the Bot API using the token file named by
`OPENMEDIA_TOKEN_FILE` in `deploy.env` (default `/opt/openmedia/secrets/telegram_bot_token`).
No new credential is created. The operator chat ID is nonsecret configuration in a root-owned
updater config file, never logged. The token never appears in logs, process arguments,
exceptions or the journal: build the request without echoing the URL. Plain text, no links.
Undelivered messages are queued in state (bounded) and retried.

**Coordination with manual work.** The updater holds a lock for its whole run. The deploy
guide's manual procedures (update, rollback, rotation, migration, removal) gain a first step
`pause` and a last step `resume`; `pause` waits for a running attempt to finish or reach a
safe point.

**State.** A small root-owned JSON record written atomically: current attempt (phase,
previous and candidate references, timestamps, interruption count), the version and digest
last left running, failed and rejected versions, consecutive fetch failures per release,
pause reason, manual-attention flag, and the outbound message queue.

**Bounds.** Downloads per release are the small manifest assets plus `source-manifest.json`
(tens of MB) and the image pull. The oneshot has a systemd timeout that covers pull, start,
watch and rollback.

**Images on disk.** Keep the previous image until the next successful update; prune only
`ghcr.io/hman-pro/openmedia` digests older than the previous one that no container uses.

**Tests.** Controlled tests with a fake Docker/Compose runner, fake GitHub responses and a
fake Telegram endpoint, covering every transition and the reconcile table: no release, newer
release, older release, draft/incomplete title, rejected signature, transient network error
and retry counting, damaged download, failed preflight, failed start, failed watch, outage
during wait and watch, rollback success, rollback running-but-unhealthy, rollback crash,
operator stop, operator downgrade, interruption at each phase, message queueing, and token
redaction. A VM acceptance on one supported host (the Lima tooling from 008) with a real
release, then a fault-injected failure. A broken release must never be published to inject
it; the plan decides how (for example a VM-only fault hook that makes the candidate's health
check fail).

**Docs.** `deploy/README.md` gains an "Automatic updates" section (install, configure and test
the chat, status, pause/resume, clear marks, journal, remove), the pause/resume steps in the
manual procedures, and corrected statements at `:23` and `:417`. The 008 spec (FR-012,
Assumptions) and `follow-up.md` are amended to point at 010.

**Server specifics (not in Git).** The production host is the operator's home server on
Ubuntu 26.04 amd64, currently running v0.1.0-preview.9 by digest. The operator installs the
updater once with sudo; preview.10 (or newer) then installs itself on the first run.
