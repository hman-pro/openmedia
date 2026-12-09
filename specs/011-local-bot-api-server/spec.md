# Feature Specification: Files up to 512 MiB through a Local Bot API Server

**Feature Branch**: `011-local-bot-api-server`

**Created**: 2026-12-09

**Status**: Draft

**Input**: User description: "Local Bot API Server" — the operator chose it as the long-term
fix after a 3-hour YouTube video arrived as a silent video because every stream with sound was
over the 50 MB limit. Agreed design input:
[2026-12-09-local-bot-api-server-design.md](../../docs/superpowers/specs/2026-12-09-local-bot-api-server-design.md).
Operator decisions: ceiling 512 MiB; the server ships inside the existing image and the bot runs
it as a child process; opt-in by credential; workspace on disk; accept the return-to-hosted gap
(up to 10 minutes); the updater learns the new mode in this feature.

**Amends**: Feature 001 (the 50,000,000-byte delivery cap is the hosted-mode cap; a local-mode
cap is added), feature 003 (the limit stated in texts follows the effective cap), feature 008
(the image carries one more native component; the deployment gains an optional credential and
a workspace volume), feature 010 (on a host in local mode the updater never calls the hosted Bot
API; it judges reachability and sends notices another way). Everything else in those features
still holds.

## Clarifications

### Session 2026-12-09

Answered by the maintainer under the operator's working agreement; the operator decided the
ceiling, packaging, opt-in, workspace, rollback gap and updater approach during brainstorming.

- Q: How large is the local-mode workspace by default? → A: Twice the cap per worker: 2 × 536,870,912 × `max_workers` (2 GiB with the default 2 workers). The guide sizes the volume to match.
- Q: How does the updater know a host is in local mode? → A: Both credential files are present at the host path the deployment guide names (the directory the container mounts read-only). Exactly one present is treated as local mode by the updater (no hosted calls) and reported once in the updater log; the bot itself refuses to start (FR-001).
- Q: How long is a notice held when no local server is running? → A: Under 010's existing queue rules (the 20 most recent); held notices go out at the first updater run whose send through the running bot succeeds (amended in planning, research R9).
- Q: What does "not faster than about once a minute" mean for server restarts? → A: When the server exits, the bot waits until at least 60 s have passed since that server started before exiting with failure.
- Q: What makes local-mode health mean "Telegram reachable"? → A: A successful poll through the bot's server counts only if the plan's live test (outbound traffic to Telegram blocked) shows the poll then fails or the health goes stale within the existing 90 s; otherwise health also requires a fresh signal from the server that its link to Telegram is up. Either way the live test is part of validation.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A long video's audio arrives (Priority: P1)

A person sends the bot a link to a 3-hour YouTube video. Every stream with sound is between
66 and 184 MB. On a deployment with the feature on, the card offers `Audio only` (and any other
choice up to 512 MiB). The person taps it and receives the audio file, unchanged, a minute or
two later.

**Why this priority**: This is the reason for the feature. Today the same link can only offer
a silent 240p video.

**Independent Test**: On a deployment with the feature on, send a link whose best audio is
between 50,000,001 and 536,870,912 bytes. Confirm the card offers it, and that after a tap the
received file has the same bytes as the source stream, within the download-and-send deadline.

**Acceptance Scenarios**:

1. **Given** the feature is on, **When** a person sends a link whose audio is 184 MB, **Then**
   the card offers `Audio only` and, after a tap, the person receives that audio byte-for-byte.
2. **Given** the feature is on, **When** a choice of any kind (video with sound, silent video,
   audio, picture, document) is between 50,000,001 and 536,870,912 bytes, **Then** it is
   offered and delivered like a smaller one, with the same delivery form as today (playable
   video, music player for music audio, document otherwise).
3. **Given** the feature is on, **When** every version of a kind is over 536,870,912 bytes,
   **Then** that kind is reported as too large to send, exactly as today with the lower cap.
4. **Given** the feature is on, **When** a person asks for help, **Then** the stated limit is
   512 MiB.

---

### User Story 2 - The operator turns the feature on and off (Priority: P2)

The operator creates an app at my.telegram.org, puts its two values in two files on the server,
adds the workspace volume, and restarts the bot. The bot now sends files up to 512 MiB. A
deployment that never adds the files keeps working exactly as before, through every update and
rollback. Removing the files and restarting returns the bot to Telegram's hosted service.

**Why this priority**: Turning it on must be safe and deliberate. The updater installs releases
by itself, so a release must never require something the host does not have.

**Independent Test**: Install the release on a host without the credential: confirm behavior
and limits are unchanged. Add the credential and restart: confirm local mode and the 512 MiB
limit. Remove it and restart: confirm the hosted service is used again.

**Acceptance Scenarios**:

1. **Given** a host with no credential files, **When** this release is installed (by hand or
   by the updater), **Then** the bot starts in hosted mode with today's limit, texts and
   behavior.
2. **Given** both credential files are present and valid, **When** the bot starts, **Then** it
   uses its own Bot API server and the 512 MiB limit.
3. **Given** only one credential file is present, or a value is malformed, **When** the bot
   starts, **Then** it refuses to start with a message naming the problem and never showing a
   value.
4. **Given** the feature was on, **When** the operator removes both files and restarts,
   **Then** the bot returns to the hosted service; it may be unable to reach Telegram for up to
   10 minutes and recovers without operator action.
5. **Given** a host in local mode, **When** a rollback starts a version released before this
   feature, **Then** that version starts with the host's settings (no setting it rejects) and
   reaches Telegram again within 10 minutes.

---

### User Story 3 - Automatic updates keep working in local mode (Priority: P3)

The operator's server runs with the feature on and the updater installed. A new release is
published. The updater installs it, watches it, keeps or rolls it back, and the operator
receives the usual message — without the updater ever calling Telegram's hosted service with
the bot's credential.

**Why this priority**: Prod is the operator's only deployment and it needs both long audio and
automatic updates.

**Independent Test**: On a local-mode test host with the updater installed, publish a newer
release; confirm it is installed and kept and one "updated" message arrives. Publish a broken
one; confirm the rollback and its message. In both runs, confirm no hosted Bot API call was made
with the bot's credential.

**Acceptance Scenarios**:

1. **Given** a local-mode host, **When** a newer release is installed and healthy for the watch,
   **Then** it is kept and the operator receives one "updated" message.
2. **Given** a local-mode host, **When** a new release fails its watch, **Then** it is rolled
   back as today and the operator receives the rollback message once a way to send it exists.
3. **Given** a local-mode host, **When** the updater checks reachability or sends a notice at
   any point (before a swap, during the start wait, during the watch, after a rollback),
   **Then** it makes no call to the hosted Bot API with the bot's credential.
4. **Given** a host without the credential, **When** the updater runs, **Then** it behaves
   exactly as feature 010 specifies.

---

### Edge Cases

- The bot's own Bot API server exits while the bot runs: the bot stops and the container is
  restarted; repeated failures do not retry the server's login more than about once a minute.
- The server answers but cannot reach Telegram (network outage): health goes stale as it does
  today when Telegram is unreachable, so the updater's outage rules apply unchanged.
- A container starts on a workspace volume left by an earlier container: no earlier health or
  request state is taken as current.
- Two people each start a 512 MiB job at once (two workers): the workspace budget holds both, or
  the second waits or is refused as today when the workspace is full.
- A choice whose listed size is unknown grows past 512 MiB while downloading: it is stopped and
  reported as too large, as today with the lower cap.
- A notice is due while no local server is running (mid-swap, or after a rollback to an older
  version): it is held and sent once one is running, never through the hosted service.
- The workspace volume's disk is full or read-only: the job fails with today's error, the bot
  keeps running.

## Requirements *(mandatory)*

### Functional Requirements

**Mode and limits**

- **FR-001**: The bot MUST run in **local mode** when both credential files (Telegram
  `api_id` and `api_hash`) are present and valid, and in **hosted mode** when neither is
  present. Exactly one present, or a malformed value, MUST stop startup with an error that
  names the problem and never contains a value.
- **FR-002**: In hosted mode, behavior, limits, texts and settings MUST be identical to the
  release before this feature.
- **FR-003**: In local mode the delivery cap MUST be 536,870,912 bytes and MUST apply to every
  kind of choice and every platform, including checks that today use 50,000,000 directly. An
  operator MAY set a lower local cap; never a higher one.
- **FR-004**: Settings that hold local-mode values MUST be ones a version released before this
  feature ignores, so a rollback on a local-mode host never fails on a setting.
- **FR-005**: Texts that state the delivery limit (help and profile texts) MUST state the
  effective cap.

**The local server**

- **FR-006**: The bot's own Bot API server MUST ship inside the existing image and run as a
  child of the bot, reachable only from inside the container.
- **FR-007**: The credential MUST reach only the server process, never its command line, and
  MUST NOT appear in any log, console line, error text or `repr`. The server's own output MUST
  never reach the console or the diagnostic log.
- **FR-008**: The bot MUST start polling only after its server answers, MUST stop the server on
  shutdown, and MUST exit with failure if the server dies, no sooner than 60 s after that
  server started.
- **FR-009**: Before using its own server, the bot MUST log out from the hosted service, and
  MUST treat "already logged out" as success. It MUST never be logged in on both at once.
- **FR-010**: In local mode, media MUST reach the server by file location inside the container,
  not by reading the file into the bot's memory. Delivered bytes MUST equal the downloaded file.
- **FR-011**: The configuration check MUST verify, in local mode, that the server is present in
  the image, without starting it or logging out.

**Workspace and health**

- **FR-012**: The download workspace MUST live on a disk-backed volume sized for the local
  cap: by default 2 × cap × workers (2 GiB with 2 workers); a configured workspace below twice
  the cap MUST stop startup, as today.
- **FR-013**: Health MUST keep meaning "Telegram is reachable": in local mode a healthy status
  MUST imply the bot's server reaches Telegram, not only that it answers. No health or request
  state from an earlier container MUST be read as current.

**Updater (amends 010)**

- **FR-014**: On a host where either credential file is present, the updater MUST NOT call the
  hosted Bot API with the bot's credential, for any purpose.
- **FR-015**: On such a host the updater MUST judge "the server can reach Telegram" by a request
  to Telegram's hosted service that carries no credential, keep judging the release by the
  container's health exactly as feature 010 does, and send notices through the running bot (which
  uses its own server). A notice that cannot be sent (bot not running, or a version released
  before this feature) MUST be held within 010's queue limits and sent at a later run.
  *(Amended during planning, research R9: judging reachability from the bot's own health would
  erase 010's outage-versus-broken-release distinction.)*
- **FR-016**: On a host without the credential, the updater MUST behave as feature 010
  specifies.

**Release and deployment**

- **FR-017**: The server binary MUST be built from pinned sources for both supported
  architectures, its sources and licenses (including code it vendors) MUST pass the release
  source policy and ship in the sources release, and normal pull-request checks MUST NOT
  compile it.
- **FR-018**: The deployment files MUST start a host with no credential files without errors,
  and the deployment guide MUST describe turning the feature on and off (pausing the updater
  first), the credential files, the volume and its size, and the up-to-10-minute gap when
  turning it off or rolling back.
- **FR-019**: Deadlines MUST stay as fixed today: 60 s inspect, 900 s selection expiry, 600 s
  download-and-send, 900 s cleanup.

### Key Entities

- **Delivery mode**: hosted or local, decided at startup from the credential files; fixes the
  effective cap and the Bot API endpoint for the life of the process.
- **API credential**: the operator's `api_id` and `api_hash`, two files on the host, read-only
  to the container; held only by the server process.
- **Effective cap**: 50,000,000 bytes in hosted mode, 536,870,912 bytes (or the operator's lower
  value) in local mode.
- **Workspace volume**: disk-backed storage for downloads; holds no state that outlives one
  container.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: With the feature on, the audio of the 3-hour test video (`js6zXgxk0cQ`) is
  offered and arrives byte-identical in under 3 minutes from the tap on the operator's server.
- **SC-002**: A 512 MiB file of each kind (audio, video with sound, silent video) arrives within
  the 600 s download-and-send deadline on the operator's network (spike: about 1 minute).
- **SC-003**: On a host without the credential, 100% of today's controlled tests pass
  unchanged in meaning, and the updater installs and keeps this release.
- **SC-004**: Across install, update, rollback and switch-off on a local-mode test host, zero
  hosted Bot API calls with the bot's credential are made by the updater, and zero occurrences
  of the token, `api_id` or `api_hash` appear in console output, logs or process command
  lines.
- **SC-005**: After switching off or rolling back to a pre-feature version, the bot reaches
  Telegram again within 10 minutes without operator action.
- **SC-006**: The bot's memory during a 512 MiB delivery stays within the container's limit
  with two concurrent jobs.

## Out of Scope

- Files over 512 MiB; splitting a file into parts.
- Downloading files from Telegram through the server (`getFile`), webhooks, or any other use of
  the server beyond being the bot's Bot API endpoint.
- Changes to ranking, the choice policy, the card layout or deadlines.
- A second container or image, or a community-built server image.
- Keeping the server's login session across container restarts.

## Assumptions

- Telegram's local Bot API server (`tdlib/telegram-bot-api`) in `--local` mode accepts uploads
  up to 2000 MB and reads files by local path; verified for 536,870,000 bytes on 2026-12-09.
- After a hosted `logOut`, returning to the hosted service can take up to Telegram's documented
  10 minutes; the spike saw messages flowing at +432 s. The operator accepted up to 10 minutes.
- The dev bot used by `scripts/dev.sh` is a different bot from production, so local-mode
  development never logs production out.
- The container's memory limit (2 GB) is enough once media is sent by file location; the
  server itself uses about 100–200 MB.
- Telegram's servers, the host's network and the disk are as reliable as today; no new
  monitoring is added.
- The credential is the operator's own; anonymous access to sources is unchanged (it is a
  Telegram client credential, not a source credential).
