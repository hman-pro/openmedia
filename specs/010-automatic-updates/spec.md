# Feature Specification: Automatic Server Updates with Rollback

**Feature Branch**: `010-automatic-updates`

**Created**: 2026-12-07

**Status**: Draft

**Input**: User description: "We need to adjust our deployment strategy: the home server gets updated automatically, and rolls back to the very last version on failure in the new release." The operator chose a Telegram message after every update attempt. Agreed design input: [proposal.md](proposal.md).

**Amends**: Feature 008. Its FR-012 ("Updates MUST be operator initiated"), its confirmed
"manual updates" constraint and its "automatic updates" exclusion change for an operator who
installs the updater. The manual update and rollback procedures stay documented and supported.
008's other rules still hold: one poller per token, `restart: unless-stopped`, deliberate stops
respected, no restart loops on unhealthy status, verified digests only, publication never
deploys.

## Clarifications

### Session 2026-12-07

Answered by the maintainer under the operator's working agreement. The two product questions
(respect the operator's own changes; outage-aware health) were answered by the operator.

- Q: How long may a watch run in total, counting outage pauses, before the attempt gives up? → A: 2 hours from candidate start. At the cap the candidate is rolled back as an interruption, not a failure.
- Q: After how many consecutive failed checks for the same release is the operator told about fetch failures? → A: 6 checks (about 3 hours at the 30-minute interval); one message, then again only if the release later succeeds or is rejected.
- Q: When does a previous version "keep crashing" during a rollback? → A: When it is not running 180 seconds after start, or exits or restarts 3 or more times within 10 minutes of start.
- Q: How many undelivered messages are kept? → A: The 20 most recent; older ones are dropped from the queue but stay in the server's outcome record.
- Q: What does "the server can reach Telegram" mean? → A: The server can complete an authenticated Bot API call with the deployment's credential that does not read updates (so it never competes with the bot's polling).
  **Amendment (2026-12-09, feature 011)**: when the host is in local mode (a `telegram-api/api_id`
  or `api_hash` file exists in the deploy directory), it means the token-less `HEAD
  https://api.telegram.org/` returns any HTTP status (no redirects, 10 s, proxies ignored), because
  the bot's local server holds the hosted session and a hosted call with the token must not be made.
  See `specs/011-local-bot-api-server/contracts/updater-local-mode.md`.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A new release installs itself, and the operator is told (Priority: P1)

The operator installs the updater on their server once, with administrator rights, while at
home, and gives it their Telegram chat. The install sends a test message to that chat. Later,
while the operator is away, a new release is published. Within the next check the server finds
it, verifies it, swaps the bot over with about 15 seconds of downtime, watches it, and the
operator receives a Telegram message: "Updated from v0.1.0-preview.9 to v0.1.0-preview.10."

**Why this priority**: This is the reason for the feature: releases reach the server without
the operator at a terminal on the home network.

**Independent Test**: On a test server running an older verified release with the updater
installed, make a newer verified release available. Confirm that within one check the newer
version runs, is healthy, is the saved selection, and that one "updated" message arrived.

**Acceptance Scenarios**:

1. **Given** the updater is installed and a newer accepted release is published, **When** the
   next check runs, **Then** the server verifies it, installs it, the new version passes the
   startup health check and the 10-minute watch, the saved selection names it, and the operator
   receives one "updated" message naming the old and the new version.
2. **Given** no newer accepted release exists, **When** a check runs, **Then** nothing changes on
   the server and no message is sent.
3. **Given** a newer release that is still a draft, is titled incomplete, or is a `sources-`
   release, **When** a check runs, **Then** it is not installed and no message is sent.
4. **Given** a release whose signature or identity does not verify against the verifier
   installed on the server, **When** a check runs, **Then** it is never installed, it is marked
   rejected, the running bot is untouched, and the operator receives one "rejected" message.
5. **Given** two newer releases are available at once, **When** a check runs, **Then** only the
   newest is installed.
6. **Given** the operator enters a chat at install time that the bot cannot message, **When** the
   install sends its test message, **Then** the install reports the failure and does not enable
   automatic checks.

---

### User Story 2 - A broken release is rolled back automatically (Priority: P2)

A new release is installed but fails: it does not start, does not become healthy, or turns
unhealthy during the watch. The server stops it, starts the version that was running before,
saves that as the selection again, and the operator receives "Rolled back v0.1.0-preview.11 to
v0.1.0-preview.10: not healthy after start." That release is never tried again on this server.

**Why this priority**: Automatic installs are only safe if a bad release cannot leave the bot
down while the operator is away.

**Independent Test**: On a test server, make a newer release available whose bot is made to
fail its health check (without publishing a broken release). Confirm the previous version is
running, healthy and selected afterwards, the release is marked failed, one "rolled back"
message arrived, and the next check does not try it again.

**Acceptance Scenarios**:

1. **Given** a candidate that fails its offline configuration check, **When** the update runs,
   **Then** the running bot is never stopped, the release is marked failed, and the operator is
   told.
2. **Given** a candidate that does not become healthy within 180 seconds while the server can
   reach Telegram, **When** the update runs, **Then** the candidate is stopped, the previous
   version is started with the current settings and credential, the selection names the
   previous version, the release is marked failed, and one "rolled back" message is sent.
3. **Given** a candidate that becomes healthy but turns unhealthy during the 10-minute watch
   while Telegram is reachable, **When** that happens, **Then** it is rolled back as in
   scenario 2.
4. **Given** a release marked failed, **When** later checks run, **Then** it is not tried again;
   a newer release is tried normally.
5. **Given** a rollback where the previous version starts and runs but stays unhealthy because
   Telegram is unreachable, **When** the rollback finishes, **Then** the previous version is
   left running and selected, and the rollback counts as complete.
6. **Given** a rollback where the previous version cannot start or keeps crashing, **When** that
   is detected, **Then** the updater stops acting, sets "manual attention needed", sends one
   message saying so, and makes no further attempts until the operator clears that state.
7. **Given** Telegram becomes unreachable from the server during the watch, **When** the watch
   continues, **Then** the outage time does not count toward the 10 minutes and the candidate
   is not rolled back for being unhealthy during it.

---

### User Story 3 - The operator stays in control (Priority: P3)

The operator can see what the updater is doing, pause it before maintenance, and resume it.
If they stop the bot or select another version by hand, the updater notices that the server is
not as it left it, does nothing, pauses itself, and tells them once. They can clear a failed or
rejected mark so a release is tried again, and clear "manual attention needed".

**Why this priority**: The updater must never undo the operator's deliberate work. 008 requires
deliberate stops to be respected.

**Independent Test**: With the updater installed, stop the bot by hand and run a check; confirm
nothing restarts, the updater is paused and one message arrived. Resume it; confirm the next
check acts again from the version then running.

**Acceptance Scenarios**:

1. **Given** the operator stopped the bot and no update attempt is in progress, **When** a check
   runs, **Then** the bot is not started, the updater pauses itself, and the operator receives
   one "paused" message giving the reason.
2. **Given** the operator rolled back by hand to an older release, **When** a check runs,
   **Then** the newer release is not reinstalled, the updater pauses itself and says so once.
3. **Given** the updater is paused, **When** the operator resumes it, **Then** it records the
   version running at that moment as its starting point and acts normally at the next check.
4. **Given** the operator pauses the updater while an attempt is running, **When** the pause
   command returns, **Then** the attempt has finished or reached a safe point, and no further
   step runs until resume.
5. **Given** the operator asks for the updater's status, **When** it answers, **Then** it shows
   the running and selected version, whether it is paused or needs manual attention and why,
   the last check time and outcome, any attempt in progress, and the failed and rejected
   releases.
6. **Given** a server running a local build or an image that matches no verified release,
   **When** the updater is installed or a check runs, **Then** it stays paused and says why.

---

### Edge Cases

- **Power cut or reboot mid-update.** The first check after boot (within minutes of boot, not
  up to 30 minutes later) ends in a known state: either the candidate is running, healthy and
  selected after a fresh watch, or the previous version is running and selected. A container
  the updater stopped mid-attempt is not mistaken for a deliberate operator stop.
- **Interrupted twice.** An interruption is not a failure; the release is tried again. A release
  whose attempts are interrupted twice counts as failed.
- **Network failure before anything is stopped.** GitHub, the registry or the signature roots are
  unreachable: the bot is untouched, the release is retried at the next check, and the operator
  is told once after 6 consecutive checks fail for the same release.
- **Damaged download.** A file that fails its checksum is fetched again once before the release
  counts as rejected.
- **Telegram unreachable when a candidate is found.** The update waits for a later check; the
  running bot is not stopped.
- **Telegram unreachable during the 180-second startup wait.** The attempt is treated as an
  interruption: roll back without marking the release failed.
- **Watch spans long outages.** The watch may continue over several checks; if 10 minutes of
  watch time have not accumulated 2 hours after the candidate started, the candidate is rolled
  back as an interruption.
- **A release needing a newer verifier.** It fails verification and is rejected; the message says
  to reinstall the updater from a reviewed checkout, which clears rejections.
- **Message cannot be delivered.** It is kept on the server and sent at a later check, oldest
  first; the 20 most recent are kept.
- **Manual procedure while the updater runs.** The guide's manual procedures pause the updater
  first; the updater never runs a step while paused.
- **Disk space.** Images other than the running and the previous release are removed after a
  successful update; images in use by any container are never removed.

## Requirements *(mandatory)*

### Functional Requirements

**Finding and accepting a release**

- **FR-001**: The updater MUST check for releases at least every 30 minutes and within a few
  minutes after boot, at a randomized offset, using anonymous access only.
- **FR-002**: A release MUST be considered only if it is a published, immutable image release of
  the canonical repository whose public distribution finished successfully; drafts, `sources-`
  releases and releases titled incomplete MUST be ignored.
- **FR-003**: A release MUST be installed only if it is newer than the running version by
  semantic-version order (numeric prerelease comparison; a stable version is newer than its
  previews), has not failed or been rejected on this server, and is the newest such release.
- **FR-004**: Before anything is stopped, the updater MUST verify the release's signatures,
  signer identity, image index and child manifests, and its expected version, source revision
  and image digest, using the verifier, policy and tools installed with the updater, never any
  supplied by the release.
- **FR-005**: Verification MUST NOT require downloading the release's source-archive parts;
  the full verification stays available for manual acceptance.
- **FR-006**: A release failing signature, identity or content checks MUST be marked rejected
  permanently and never installed. A checksum failure MUST be retried with one fresh download
  before counting. Network failures MUST NOT reject a release.

**Installing**

- **FR-007**: Download, verification, image pull and the offline configuration check MUST
  complete while the current bot keeps running; any failure there MUST leave the running bot
  and its saved selection unchanged.
- **FR-008**: The updater MUST NOT stop the running bot while the server cannot reach Telegram,
  meaning it cannot complete an authenticated Bot API call that does not read updates.
  (Amended 2026-12-09 by 011: in local mode, meaning the token-less reachability check above fails.)
- **FR-009**: The swap MUST follow 008's order: record the previous version, stop it and confirm
  it stopped, then start the candidate. At no point may two bots poll the same token.
- **FR-010**: A candidate is healthy when it passes the existing container health check within
  180 seconds of start and stays healthy for 10 minutes of watch time; watch time MUST count
  only while the server can reach Telegram, and a watch not passed 2 hours after candidate
  start MUST end in rollback as an interruption. (Amended 2026-12-09 by 011: in local mode "can reach
  Telegram" is the token-less reachability check; container health still judges the release.)
- **FR-011**: The saved selection MUST be changed to the candidate only after its watch passes,
  and the updater MUST confirm that the running and the saved version agree.
- **FR-012**: The updater MUST change only which release image runs. It MUST NOT edit the
  Compose file, other settings or the credential, and MUST NOT update itself.

**Rollback**

- **FR-013**: A candidate that fails its configuration check, fails to start, misses the
  180-second health window, or turns unhealthy during the watch while Telegram is reachable
  MUST be stopped, and the previous version MUST be started with the current settings and
  credential and saved as the selection.
- **FR-014**: A release rolled back under FR-013 MUST be marked failed and not tried again.
- **FR-015**: A rollback MUST count as complete when the previous version is running, even if it
  is unhealthy. The previous version MUST NOT be stopped for being unhealthy.
- **FR-016**: If the previous version is not running 180 seconds after start, or exits or
  restarts 3 or more times within 10 minutes of start, the updater MUST set
  "manual attention needed", make no further attempts, and not loop. Unhealthy status alone
  MUST NOT cause repeated restarts.
- **FR-017**: After any interruption (power loss, reboot, crash, timeout) the first check MUST
  bring the server to a known state: candidate running, healthy and selected, or previous
  version running and selected. Interruptions MUST NOT mark a release failed, except that a
  release interrupted twice MUST count as failed.

**Operator control**

- **FR-018**: The updater MUST record the version it left running. If at a check the bot is
  stopped with no attempt in progress, or the running or saved version differs from what it
  left, it MUST take no action, pause itself and tell the operator once.
- **FR-019**: The operator MUST be able to show status, pause, resume, clear a failed or
  rejected mark for a version, and clear "manual attention needed". Resume MUST adopt the
  version running at that moment as the starting point.
- **FR-020**: Pause MUST wait for a running attempt to finish or reach a safe point. One
  attempt runs at a time.
- **FR-021**: The updater MUST act only when the running image is a published release it can
  match to a verified release by image digest; otherwise it MUST stay paused and say why.
- **FR-022**: Installing, upgrading and removing the updater MUST be documented manual
  procedures. Reinstalling MUST clear rejections. Removing it MUST leave the running bot and
  its selection unchanged.

**Messages**

- **FR-023**: The operator MUST receive exactly one Telegram message per outcome: updated (old
  and new version, after the watch passes), rolled back (version and short reason), rejected
  (version and reason), paused (reason), manual attention needed, or repeated fetch failure
  (once, after 6 consecutive failed checks for the same release).
  A check with nothing new MUST send nothing.
- **FR-024**: Messages MUST be sent from the bot's own account using the deployment's existing
  credential, to one operator chat set at install. Install MUST send a test message and refuse
  to enable checks if it fails.
- **FR-025**: An undelivered message MUST be kept and retried at later checks, oldest first,
  keeping the 20 most recent; every outcome MUST also be recorded on the server.

**Safety and privacy**

- **FR-026**: The bot token MUST NOT appear in any log, journal entry, process argument, error
  text or state file. The operator chat identifier MUST NOT be logged.
- **FR-027**: The updater MUST NOT accept inbound connections, create new credentials, or store
  credentials of its own.
- **FR-028**: The previous release's image MUST be kept until the next successful update;
  cleanup MUST remove only OpenMedia release images other than the running and previous ones,
  and never an image in use.
- **FR-029**: The deploy guide MUST gain an automatic-updates section (install, chat test,
  status, pause and resume, clearing marks, where outcomes are recorded, removal), and the
  manual update, rollback, rotation, migration and removal procedures MUST begin by pausing the
  updater and end by resuming it.
- **FR-030**: Feature 008's spec, deploy guide and follow-up list MUST be amended so no document
  still says that updates are only operator initiated or that no automatic rollback exists.

### Key Entities

- **Release candidate**: a published image release considered for install: version, source
  revision, image digest, publication state, and verification result.
- **Update attempt**: one try at installing a candidate: previous and candidate versions and
  digests, current phase, start time, watch time counted, interruption count, outcome.
- **Updater record**: the version it last left running and selected, failed and rejected
  releases, consecutive fetch failures per release, pause reason, manual-attention flag, last
  check time and outcome, the attempt in progress, and queued messages.
- **Operator message**: one outcome notice: kind, versions, short reason, creation time,
  delivery state.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A release published while the operator is away is running, healthy and selected on
  the server within 60 minutes of publication, with no operator action.
- **SC-002**: The operator receives the outcome message within 2 minutes of each decision when
  Telegram is reachable.
- **SC-003**: In acceptance testing, a candidate made to fail its health check ends with the
  previous version running and selected and a "rolled back" message, in 100% of runs.
- **SC-004**: In acceptance testing, interrupting an update at each phase (power off or kill)
  ends, after boot, with exactly one bot running a known version and selection, in 100% of
  cases, and never two pollers.
- **SC-005**: Each update costs at most 30 seconds of bot downtime when the candidate is healthy.
- **SC-006**: After the operator stops the bot or selects another version by hand, the updater
  never restarts or replaces it until resumed.
- **SC-007**: No token-shaped string appears in the updater's logs, journal, state or messages
  across the full controlled and acceptance runs.

## Assumptions

- One server, one bot token, one operator, as in feature 008. The production server is the
  operator's home server on a supported Ubuntu LTS, installed per the 008 guide and running a
  published release by digest.
- The host's existing service manager schedules the updater; no container, database, queue or
  inbound service is added. Constitution III's justification (operator absence) is recorded in
  the plan.
- Every release so far is a preview; the updater follows previews and stables alike. A
  stable-only channel is out of scope.
- The release title set by the publication workflow marks a finished distribution. It is not
  trusted; trust comes only from signature verification.
- "Healthy" is the existing container health check. Automatic real-delivery tests are out of
  scope; the operator checks delivery by hand.
- Active requests are cancelled at each swap and users resend, as 008 accepted. A release that
  needs changes to the Compose file or settings fails its checks and is rolled back; such
  releases need the manual procedure.
- The bot can send a message to the operator's chat only after the operator has started a chat
  with it.
- Out of scope: updates pushed from GitHub or any inbound access; CI deploying to the server;
  several servers; zero-downtime handover; the updater updating itself.
