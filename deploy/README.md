# Public release distribution

[v0.1.0-preview.7](https://github.com/hman-pro/openmedia/releases/tag/v0.1.0-preview.7)
passed the full public distribution pipeline, including anonymous image/source retrieval
and real signed index/manifest verification, and server acceptance on Ubuntu 26.04 amd64
(installation, update, rollback, maintenance and real delivery). Open stable-release gates
are listed in [feature 008 validation](../specs/008-public-docker-deployment/validation.md).
Follow this guide from the repository, not the copy in the preview.7 source release: it
adds two later fixes (the OP-EXIT command and the empty-input rotation guard).
The existing root Compose file remains the local-build entry point.

## Install on a single server

Use Bash on **Ubuntu 24.04 or 26.04 LTS, amd64 or arm64**, with standard rootful
Docker Engine. Rootless Docker and user-namespace remapping require a separate design.
These are supported targets; actual host acceptance for each combination is tracked in
[validation](../specs/008-public-docker-deployment/validation.md): Ubuntu 26.04 amd64 passed
(T063–T065); Ubuntu 24.04 amd64, 24.04 arm64 and 26.04 arm64 passed the same
installation, update, rollback, shutdown and maintenance cases in VMs (2026-12-05).
Use one operator/change session. The bot needs outbound HTTPS to Telegram and the media
sources, DNS, and HTTPS to GHCR/GitHub for release acquisition; it opens no inbound ports.
Do not add a second process manager or another polling service. The optional
[automatic updater](#automatic-updates) is a scheduled update check, not a restart agent.

### Install Docker and check capabilities

On a clean supported host, follow Docker's [official Ubuntu APT instructions](https://docs.docker.com/engine/install/ubuntu/).
Review conflicting distribution packages there before using an existing Docker host;
do not remove packages used by unrelated services. The clean-host installation below
uses Docker's signed stable APT repository and stops at the first failure.

On an existing Ubuntu-packaged installation, review Docker's conflicting-package list
before running the block. In particular, `docker-compose-v2` must be removed before
installing `docker-compose-plugin`: both own
`/usr/libexec/docker/cli-plugins/docker-compose`. If installation already stopped with
that exact overwrite error, remove the old Compose package and finish the interrupted
installation:

```bash
sudo dpkg --remove docker-compose-v2
sudo apt-get --fix-broken install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

Then continue with `systemctl enable --now docker` and the capability checks below.
Record the resulting Engine/Compose versions and existing-container status.

For the clean-host installation:

```bash
(
set -euo pipefail
. /etc/os-release
test "$ID" = ubuntu
case "$VERSION_ID" in 24.04|26.04) ;; *) exit 1 ;; esac
arch=$(dpkg --print-architecture)
case "$arch" in amd64|arm64) ;; *) exit 1 ;; esac
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -d -m 0755 /etc/apt/keyrings
sudo curl --fail --silent --show-error --location \
  https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
printf '%s\n' 'Types: deb' 'URIs: https://download.docker.com/linux/ubuntu' \
  "Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}" 'Components: stable' \
  "Architectures: $arch" 'Signed-By: /etc/apt/keyrings/docker.asc' |
  sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker version
sudo docker compose version
up_help=$(sudo docker compose up --help)
run_help=$(sudo docker compose run --help)
for flag in --wait --wait-timeout --force-recreate --no-build --pull; do
  grep -F -- "$flag" <<< "$up_help" >/dev/null
done
for flag in --rm --no-deps --no-tty --pull; do
  grep -F -- "$flag" <<< "$run_help" >/dev/null
done
sudo docker info --format '{{json .SecurityOptions}}'
)
```

Record OS/architecture, client/server Engine and Compose versions and flag results in
your sanitized acceptance notes. Check the security options for unexpected rootless or
userns operation and stop if present. This guide requires the flags above, rather than
assuming an installed version supports them. The [run](https://docs.docker.com/reference/cli/docker/compose/run/)
and [up](https://docs.docker.com/reference/cli/docker/compose/up/) references define their behavior.

### Provision protected configuration and credential

From a separately reviewed checkout, verify the selected release with the
[account-free verification procedure](#account-free-verification) before selecting its
literal index digest. Preview.7's accepted public index is
`sha256:8c27c75f1808ca97de8aeb0b0ab726d0b008f918ec43b1a1c979247f0b578cc6`;
verify it before use. Install the reviewed files, then replace the image placeholder
in `deploy.env` with that exact verified digest:

```bash
(
set -euo pipefail
sudo install -d --mode=0750 --owner=root --group=root /opt/openmedia
sudo install --mode=0640 --owner=root --group=root deploy/compose.yaml /opt/openmedia/compose.yaml
sudo install --mode=0600 --owner=root --group=root deploy/deploy.env.example /opt/openmedia/deploy.env
sudoedit /opt/openmedia/deploy.env
sudo install -d --mode=0700 --owner=root --group=root /opt/openmedia/secrets
sudo install -d --mode=0750 --owner=root --group=10001 /opt/openmedia/telegram-api
sudoedit /opt/openmedia/secrets/telegram_bot_token
sudo chown root:10001 /opt/openmedia/secrets/telegram_bot_token
sudo chmod 0640 /opt/openmedia/secrets/telegram_bot_token
sudo stat -c '%U:%g %a %n' /opt/openmedia/secrets /opt/openmedia/secrets/telegram_bot_token
getent group 10001 || test "$?" -eq 2
getent passwd | awk -F: '$4 == 10001 {print $1 ": primary GID 10001"}'
)
```

Review both the group's supplementary members and users with primary GID 10001. Resolve
any unrelated membership before proceeding. Use a protected editor/input, never a token
literal in shell history, process arguments, `deploy.env`, the repository or evidence.
The secret contains ASCII `[0-9]+:[A-Za-z0-9_-]+` and optionally one final LF/CRLF.
Parent directory mode 0700 protects host traversal; the privileged daemon mounts the
file, and container UID/GID 10001 reads its `root:10001` mode 0640 inode. Compose's
file-backed secret `uid`, `gid`, `mode` fields do not change host inode permissions.
These secrets do not encrypt host storage; protect host access and credential backups.

Keep `OPENMEDIA_TOKEN_FILE` absolute. Only the listed nonsecret settings are mapped;
`deploy.env` is interpolation input, not a wholesale service `env_file`.
Never add a direct `TELEGRAM_BOT_TOKEN` mapping to this Compose service. The existing
root `compose.yaml` and `.env.example` remain available for direct-token local builds.
`scripts/dev.sh` continues to obtain its direct token from the keyring/exported environment;
remove both token keys from its nonsecret `.env` when using that workflow.

The container retains UID/GID 10001, init, read-only root, all capabilities dropped,
no-new-privileges, 2 CPUs, 2 GiB memory, 30-second stop grace and console rotation
10 MiB × 3. Its separate 512 MiB `/tmp` tmpfs consumes the same 2 GiB memory budget;
media and request state disappear on recreation. No persistent media/work volume exists.
Diagnostics default off. Enabling them requires explicitly provisioning a protected
writable log mount outside the work directory under the
[feature 002 contract](../specs/002-file-logging/contracts/diagnostic-log.md);
merely changing the flag fails local validation on the read-only root. Diagnostic files
contain submitted links and Telegram identifiers; keep them private with bounded retention.

### Select, pull and preflight without polling

Use a fresh Bash session. Set `CANDIDATE_IMAGE` to the same **verified literal index
digest** entered in `/opt/openmedia/deploy.env`, then define the function below. A normal
exported shell variable overrides Compose env-file interpolation. This wrapper clears
inherited environment settings and supplies only a command-scoped image selection;
no lingering image, token-path, limits or diagnostic override can affect these commands.
Compose's `${OPENMEDIA_IMAGE:?…}` tests presence only; this function enforces the shape.
It does not establish signature trust. The env file remains the selected configuration.

```bash
CANDIDATE_IMAGE=ghcr.io/hman-pro/openmedia@sha256:REPLACE_WITH_VERIFIED_64_HEX_INDEX_DIGEST
dc() {
  local image_ref="$1"
  shift
  if [[ ! "$image_ref" =~ ^ghcr\.io/hman-pro/openmedia@sha256:[0-9a-fA-F]{64}$ ]]; then
    echo 'Select a verified digest-qualified OpenMedia image first' >&2
    return 2
  fi
  sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin OPENMEDIA_IMAGE="$image_ref" \
    docker compose --project-name openmedia --env-file /opt/openmedia/deploy.env \
    --file /opt/openmedia/compose.yaml "$@"
}
```

Require this entire block to return zero before activation. It validates the selected
file without an override too, pulls only the verified candidate, and runs the bundled
CLI as UID/GID 10001 with the actual mounted secret:

```bash
(
set -euo pipefail
[[ "$CANDIDATE_IMAGE" =~ ^ghcr\.io/hman-pro/openmedia@sha256:[0-9a-fA-F]{64}$ ]]
selected=$(sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin docker compose \
  --project-name openmedia --env-file /opt/openmedia/deploy.env \
  --file /opt/openmedia/compose.yaml config --images)
test "$selected" = "$CANDIDATE_IMAGE"
dc "$CANDIDATE_IMAGE" config --quiet
dc "$CANDIDATE_IMAGE" pull openmedia
dc "$CANDIDATE_IMAGE" run --rm --no-deps -T --pull never \
  openmedia python -m openmedia --check-config
)
```

`run` overrides the polling command; it uses its own bounded tmpfs and no shared work
mount. The CLI checks only local settings, tools and writable scratch/optional logs.
The pull requires registry connectivity; the subsequent preflight performs no network
requests or polling. A missing/unreadable/malformed credential returns 2 with redacted
output. A failed verification/pull/config/preflight aborts activation and leaves any
existing bot untouched. A shape-valid token is not proof of Telegram authentication.
Do not use `up` for validation. Do not publish full environment or diagnostic dumps.

### First activation and failed-start cleanup

Only continue after verification and the complete preflight block succeed. Check all
other projects, hosts and development sessions using this bot, and stop their poller
before activation. Inventory local containers with `sudo docker ps` and project labels
without printing their environments. The operator must establish token ownership across
hosts; container discovery cannot prove that a remote poller is absent. This first-install
block refuses an existing running `openmedia` service; update/migration procedures are
covered below. At most one polling container per token is permitted.

```bash
(
set -euo pipefail
running=$(dc "$CANDIDATE_IMAGE" ps --status running -q openmedia)
test -z "$running"
cleanup_candidate() {
  dc "$CANDIDATE_IMAGE" stop --timeout 30 openmedia || return 1
  local running
  running=$(dc "$CANDIDATE_IMAGE" ps --status running -q openmedia) || return 1
  test -z "$running"
}
# Even a failed wait may leave a running container. Cleanup on errors and signals.
trap 'status=$?; trap - EXIT; if ! cleanup_candidate; then echo "Cleanup failed: inspect and stop candidate before recovery" >&2; fi; exit "$status"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
dc "$CANDIDATE_IMAGE" up --no-build --pull never --force-recreate \
  --wait --wait-timeout 180 openmedia
container=$(dc "$CANDIDATE_IMAGE" ps -q openmedia)
test -n "$container"
test "$(sudo docker inspect --format '{{.State.Health.Status}}' "$container")" = healthy
test "$(sudo docker inspect --format '{{.Config.Image}}' "$container")" = "$CANDIDATE_IMAGE"
trap - EXIT INT TERM
printf '%s\n' 'Startup health passed; record identity and perform real delivery acceptance.'
)
```

Keep this recovery block beside startup. After terminal loss or uncertain interruption,
run it and require success before attempting another startup or recovery:

```bash
(
set -euo pipefail
dc "$CANDIDATE_IMAGE" stop --timeout 30 openmedia
running=$(dc "$CANDIDATE_IMAGE" ps --status running -q openmedia)
test -z "$running"
dc "$CANDIDATE_IMAGE" ps -a openmedia
)
```

Health wait is bounded at 180 seconds. It reads the existing local heartbeat and successful
poll history; `--healthcheck` never creates a second poller (0 healthy, 1 unhealthy,
2 invalid settings). Health degradation alone triggers no restart agent. Successful
preflight is not real-token acceptance. Record actual OS/architecture, Engine/Compose,
verified source/index identity, health outcome and representative real Telegram delivery
for **T063** before claiming installation acceptance. T063 passed on Ubuntu 26.04 amd64,
and installation passed on Ubuntu 24.04 amd64, 24.04 arm64 and 26.04 arm64 (VMs,
2026-12-05).

## Update, rollback, and migration

Use one operator/change session. Establish that no other host, development process or
Compose project polls this token. **At most one polling container per token across
projects.** Keep the previous image locally until real delivery acceptance; do not prune
it during recovery. Shutdown cancels active requests/uploads, reaps source child groups
and removes scratch/heartbeat state within the inherited 20-second application budget
and 30-second deployment grace. Users resubmit after restart; selections do not resume,
and an uncertain send is never automatically repeated. Check the chat before resubmitting.

If the [automatic updater](#automatic-updates) is installed, start every procedure in this
section and under [Maintenance](#maintenance) (update, rollback, migration, credential
rotation, restore, removal) with `sudo openmedia-updater pause`, and end it with
`sudo openmedia-updater resume` once the bot is running and selected. Pause waits for an
update attempt in progress to finish; resume refuses while the bot is stopped or runs a
version other than the saved selection.

### Operator record and shared commands

Keep a protected, nonsecret change record outside the repository. Copy actual inspected
values and UTC outcomes into this template; use a reviewed configuration revision or
nonsecret settings diff as identity. **Do not hash/log credential contents as an identity
mechanism.** Never record tokens, full container environments or diagnostic contents.

```text
UTC / operator / host OS / architecture / Engine / Compose:
settings identity (nonsecret config revision/diff; current credential, no value/hash):
previous reference / actual container ID / .Image content ID:
candidate version / source commit / verified index reference:
candidate actual container ID / .Image content ID:
verify / pull / isolated preflight result and UTC:
previous stop result / confirmed stopped UTC:
startup UTC / 180-second health deadline / health outcome UTC:
failed-start or interruption cleanup / confirmed stopped UTC:
healthy image persistence / running-selected agreement:
rollback availability / preflight / stop / startup / health / persistence outcomes:
migration old project / absolute compose+env paths / preserved local image ID+tag:
real delivery acceptance / canceled-work observation / limitations / next action:
```

In Bash, define `dc()` from [Select, pull and preflight without polling](#select-pull-and-preflight-without-polling).
It validates digest shape and supplies the fixed project/files in a clean environment.
Define these additional functions in the same session. Each function propagates errors;
call them only as standalone commands under `set -e`, as the complete blocks below do.
Do not wrap a whole procedure in `if`, `!`, `&&` or `||`, which can disable Bash errexit
inside functions. `stop_selected` confirms project-wide absence of a running service.

```bash
stop_selected() {
  local ref=$1 running
  dc "$ref" stop --timeout 30 openmedia || return 1
  running=$(dc "$ref" ps --status running -q openmedia) || return 1
  test -z "$running" || return 1
}
start_checked() (
  set -euo pipefail
  local_ref=$1
  running=$(dc "$local_ref" ps --status running -q openmedia)
  test -z "$running"
  trap 'status=$?; trap - EXIT; if ! stop_selected "$local_ref"; then echo "Cleanup unconfirmed: stop and inspect before recovery" >&2; fi; exit "$status"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  dc "$local_ref" up --no-build --pull never --force-recreate \
    --wait --wait-timeout 180 openmedia
  container=$(dc "$local_ref" ps -q openmedia)
  test -n "$container"
  test "$(sudo docker inspect --format '{{.State.Running}}' "$container")" = true
  test "$(sudo docker inspect --format '{{.State.Health.Status}}' "$container")" = healthy
  test "$(sudo docker inspect --format '{{.Config.Image}}' "$container")" = "$local_ref"
  sudo docker inspect --format '{{.Id}} {{.Config.Image}} {{.Image}}' "$container"
  trap - EXIT INT TERM
)
persist_selected() {
  sudo python3 - "$1" <<'PY'
import os
from pathlib import Path
import re
import sys
import tempfile
image = sys.argv[1]
if not re.fullmatch(r"ghcr\.io/hman-pro/openmedia@sha256:[0-9a-fA-F]{64}", image):
    raise SystemExit("Invalid image selection")
path = Path('/opt/openmedia/deploy.env')
lines = path.read_text().splitlines(keepends=True)
indices = [i for i, line in enumerate(lines) if line.startswith('OPENMEDIA_IMAGE=')]
if len(indices) != 1:
    raise SystemExit("Expected exactly one OPENMEDIA_IMAGE setting; selection not persisted")
lines[indices[0]] = 'OPENMEDIA_IMAGE=' + image + '\n'
fd, name = tempfile.mkstemp(prefix='.deploy.env.', dir=path.parent)
try:
    with os.fdopen(fd, 'w') as output:
        os.fchmod(output.fileno(), 0o600)
        os.fchown(output.fileno(), 0, 0)
        output.writelines(lines)
        output.flush()
        os.fsync(output.fileno())
    os.replace(name, path)
finally:
    if os.path.exists(name):
        os.unlink(name)
PY
}
confirm_selection() {
  local ref=$1 selected container
  selected=$(sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin docker compose \
    --project-name openmedia --env-file /opt/openmedia/deploy.env \
    --file /opt/openmedia/compose.yaml config --images) || return 1
  test "$selected" = "$ref" || return 1
  container=$(dc "$ref" ps -q openmedia) || return 1
  test -n "$container" || return 1
  test "$(sudo docker inspect --format '{{.Config.Image}}' "$container")" = "$ref" || return 1
  test "$(sudo docker inspect --format '{{.State.Health.Status}}' "$container")" = healthy || return 1
}
```

Persistence atomically replaces only the image line on the same filesystem, preserving
all other current settings and enforcing root:root 0600. A duplicate/missing image line
aborts. A persistence or final confirmation failure is an **incomplete operation**, even
if the new bot is healthy. Inspect running/selected identities, correct the protected
settings and rerun `persist_selected` and `confirm_selection` with the actually healthy
reference, or explicitly roll back. Never report success merely because `up` succeeded.

### Update a published deployment

Choose `CANDIDATE_IMAGE`, `version`, `revision` and downloaded `release-assets` as in
[Account-free verification](#account-free-verification). Use independently reviewed
identity/evidence and the current trusted verifier/policy. Replace placeholders before
running; digest validation rejects them. The complete block below aborts on any failed
prerequisite. Candidate override never edits selected settings during pull/preflight.
Record the printed previous identity before proceeding past its stop (retain this output
privately). The actual running reference must be a published digest; local images use
the migration path instead. Do not alter settings or credentials concurrently.

```bash
(
set -euo pipefail
python3 scripts/release/validate_release.py verify --directory release-assets \
  --image "$CANDIDATE_IMAGE" --version "$version" --source-revision "$revision" \
  --policy release/verification-policy.json
dc "$CANDIDATE_IMAGE" config --quiet
dc "$CANDIDATE_IMAGE" pull openmedia
dc "$CANDIDATE_IMAGE" run --rm --no-deps -T --pull never \
  openmedia python -m openmedia --check-config
current=$(dc "$CANDIDATE_IMAGE" ps --status running -q openmedia)
test -n "$current"
previous=$(sudo docker inspect --format '{{.Config.Image}}' "$current")
[[ "$previous" =~ ^ghcr\.io/hman-pro/openmedia@sha256:[0-9a-fA-F]{64}$ ]]
test "$(sudo docker inspect --format '{{.State.Running}}' "$current")" = true
sudo docker image inspect "$previous" --format '{{.Id}}'
date -u +%FT%TZ
sudo docker inspect --format 'previous: {{.Id}} {{.Config.Image}} {{.Image}}' "$current"
stop_selected "$previous"
test "$(sudo docker inspect --format '{{.State.Running}}' "$current")" = false
start_checked "$CANDIDATE_IMAGE"
# From here, a persistence failure leaves a healthy but incompletely selected candidate.
persist_selected "$CANDIDATE_IMAGE"
confirm_selection "$CANDIDATE_IMAGE"
printf '%s\n' 'Healthy selection persisted; perform real delivery acceptance and complete record.'
)
```

State progression is `running(previous) -> candidate_downloaded -> candidate_validated
-> previous_recorded -> previous_stopped -> candidate_starting -> candidate_healthy
-> selection_persisted`. Verify/pull/preflight failure leaves the old bot and selection
unchanged. Stop failure prevents startup. Failed/timed-out/interrupted startup goes to
`candidate_stopped -> rollback_available` only after cleanup is confirmed. This manual
procedure performs no automatic rollback (the optional [automatic updater](#automatic-updates)
rolls back its own updates); a later upstream outage does not cause automatic rollback/restart.

Keep this cleanup block next to startup. After terminal loss, uncertain interruption or
failed cleanup, run it successfully before **any** recovery startup; examine the service
list and record the stop result. If Docker is unavailable, recovery is blocked until
absence of the candidate can be established. SIGKILL/host loss cannot run shell traps.

```bash
(
set -euo pipefail
stop_selected "$CANDIDATE_IMAGE"
dc "$CANDIDATE_IMAGE" ps -a openmedia
)
```

### Explicit rollback

Set `PREVIOUS_IMAGE` to the literal reference from the protected update record, never
from a potentially stale env file. Use its previously verified evidence. Rollback uses
**current settings and current credentials**; it does not resurrect old settings or a
revoked token. Confirm candidate stop before validation or startup. Inspect local image
availability first, pulling only if absent. If missing remotely, incompatible with current
settings/token, or unable to reach health, abort and leave the failed attempt stopped.
Repair current configuration or select another verified compatible release deliberately.

```bash
(
set -euo pipefail
[[ "$PREVIOUS_IMAGE" =~ ^ghcr\.io/hman-pro/openmedia@sha256:[0-9a-fA-F]{64}$ ]]
stop_selected "$CANDIDATE_IMAGE"
if ! sudo docker image inspect "$PREVIOUS_IMAGE" --format '{{.Id}}'; then
  dc "$PREVIOUS_IMAGE" pull openmedia
fi
dc "$PREVIOUS_IMAGE" config --quiet
dc "$PREVIOUS_IMAGE" run --rm --no-deps -T --pull never \
  openmedia python -m openmedia --check-config
start_checked "$PREVIOUS_IMAGE"
persist_selected "$PREVIOUS_IMAGE"
confirm_selection "$PREVIOUS_IMAGE"
printf '%s\n' 'Previous release healthy and selected; record real delivery recovery.'
)
```

Recovery transitions are `rollback_available -> previous_validated -> previous_starting
-> previous_healthy`, then restored selection persistence. Failed validation leaves service
stopped; failed health invokes `start_checked` cleanup, including signals, and is a
reported rollback failure. Use `stop_selected "$PREVIOUS_IMAGE"` after terminal loss
in rollback before any further attempt. A persistence failure remains incomplete.

### Migrate from root Compose and return to it

This uses the existing root `compose.yaml`; it neither changes nor merges the separate
`007-local-server-deploy` branch. Inventory actual containers/project labels first:

```bash
sudo docker ps --format '{{.ID}} {{.Names}} {{.Label "com.docker.compose.project"}} {{.Label "com.docker.compose.service"}}'
```

Record the actual old project, absolute root Compose and env paths, and configuration
revision. Preserve protected copies of those files and any credential files under a
root-only backup directory chosen by the operator; treat direct-token `.env` as a secret.
Do not print or put it in the nonsecret update record. Keep the original files protected
and unchanged throughout migration; require another backup of any deliberate settings
change. Recovery uses their **current** valid credentials/settings, not restored revoked
credentials. Set the variables below to the actual paths/project. `OLD_PROJECT` may
already be `openmedia`, as it is when the root checkout directory has that name.
In that case activation replaces the stopped service in the same Compose project;
the preserved local image and old files provide recovery. Identify the running
container by its recorded ID before stopping it, rather than treating a project name
as proof of which deployment is running. The old project wrapper clears inherited
environment overrides.

```bash
OLD_PROJECT=REPLACE_ACTUAL_PROJECT
OLD_COMPOSE=/absolute/path/to/compose.yaml
OLD_ENV=/absolute/path/to/.env
old_dc() {
  sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin docker compose \
    --project-name "$OLD_PROJECT" --env-file "$OLD_ENV" --file "$OLD_COMPOSE" "$@"
}
```

Run this discovery/preservation block in the same Bash session. If any command fails,
stop; do not run the activation block. Save the actual printed `OLD_CONTENT` and
`OLD_PIN` in the protected record for a later session. The local tag retains the old
content even when the original local tag changes. No registry digest is fabricated.
The override is a protected host-only file, not a repository edit.

```bash
set -euo pipefail
[[ "$OLD_COMPOSE" = /* && "$OLD_ENV" = /* ]]
old_container=$(old_dc ps --status running -q openmedia)
test -n "$old_container"
# This directory contains credentials: protect it and include it only in encrypted backups.
sudo install -d --mode=0700 --owner=root --group=root /opt/openmedia/migration
sudo install --mode=0600 --owner=root --group=root "$OLD_COMPOSE" /opt/openmedia/migration/old-compose.yaml
sudo install --mode=0600 --owner=root --group=root "$OLD_ENV" /opt/openmedia/migration/old.env
OLD_CONTENT=$(sudo docker inspect --format '{{.Image}}' "$old_container")
[[ "$OLD_CONTENT" =~ ^sha256:[0-9a-f]{64}$ ]]
OLD_PIN="openmedia-recovery:${OLD_CONTENT#sha256:}"
sudo docker image tag "$OLD_CONTENT" "$OLD_PIN"
sudo docker image inspect "$OLD_PIN" --format '{{.Id}}'
printf 'old project=%s container=%s content=%s recovery=%s\n' \
  "$OLD_PROJECT" "$old_container" "$OLD_CONTENT" "$OLD_PIN"
sudo install -d --mode=0700 --owner=root --group=root /opt/openmedia/migration
printf 'services:\n  openmedia:\n    image: %s\n' "$OLD_PIN" | \
  sudo tee /opt/openmedia/migration/recovery.yaml >/dev/null
sudo chmod 0600 /opt/openmedia/migration/recovery.yaml
old_recovery() {
  old_dc --file /opt/openmedia/migration/recovery.yaml "$@"
}
test "$(old_recovery config --images)" = "$OLD_PIN"
```

Before stopping the old poller, complete verification, pull and isolated preflight for
the new service. If these fail, the old project continues running. Project discovery
must succeed: a separate project must have no running service; a shared `openmedia`
project must contain exactly the recorded old container. Retain the old configuration
and pinned image.

```bash
(
set -euo pipefail
python3 scripts/release/validate_release.py verify --directory release-assets \
  --image "$CANDIDATE_IMAGE" --version "$version" --source-revision "$revision" \
  --policy release/verification-policy.json
dc "$CANDIDATE_IMAGE" config --quiet
dc "$CANDIDATE_IMAGE" pull openmedia
dc "$CANDIDATE_IMAGE" run --rm --no-deps -T --pull never \
  openmedia python -m openmedia --check-config
running=$(dc "$CANDIDATE_IMAGE" ps --status running -q openmedia)
if test "$OLD_PROJECT" = openmedia; then
  test "$running" = "$old_container"
else
  test -z "$running"
fi
test "$(sudo docker inspect --format '{{.State.Running}}' "$old_container")" = true
old_dc stop --timeout 30 openmedia
test "$(sudo docker inspect --format '{{.State.Running}}' "$old_container")" = false
old_running=$(old_dc ps --status running -q openmedia)
test -z "$old_running"
start_checked "$CANDIDATE_IMAGE"
persist_selected "$CANDIDATE_IMAGE"
confirm_selection "$CANDIDATE_IMAGE"
printf '%s\n' 'Migration selection persisted; verify real delivery before acceptance.'
)
```

If migration fails after old stop, or the operator chooses to return, first stop/confirm
the new candidate. Then use preserved **local content**, current old-project settings and
current credentials. Missing local content or incompatible settings blocks recovery;
never substitute a freshly built image or an assumed registry digest. The override and
`--no-build --pull never` prevent accidental rebuild/pull. After interruption, run
`old_recovery stop --timeout 30 openmedia`, confirm no running old service, and also
confirm the new candidate stopped before retrying. Keep using the recovery override for
future old-project operations until deliberately reconciling its image configuration.

```bash
(
set -euo pipefail
stop_selected "$CANDIDATE_IMAGE"
test "$(sudo docker image inspect "$OLD_PIN" --format '{{.Id}}')" = "$OLD_CONTENT"
test "$(old_recovery config --images)" = "$OLD_PIN"
old_recovery run --rm --no-deps -T --pull never openmedia python -m openmedia --check-config
old_recovery stop --timeout 30 openmedia
running=$(old_recovery ps --status running -q openmedia)
test -z "$running"
cleanup_old() {
  old_recovery stop --timeout 30 openmedia || return 1
  local running
  running=$(old_recovery ps --status running -q openmedia) || return 1
  test -z "$running"
}
trap 'status=$?; trap - EXIT; if ! cleanup_old; then echo "Old-project cleanup unconfirmed; inspect before recovery" >&2; fi; exit "$status"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
old_recovery up --no-build --pull never --force-recreate --wait --wait-timeout 180 openmedia
restored=$(old_recovery ps -q openmedia)
test -n "$restored"
test "$(sudo docker inspect --format '{{.Image}}' "$restored")" = "$OLD_CONTENT"
test "$(sudo docker inspect --format '{{.State.Health.Status}}' "$restored")" = healthy
trap - EXIT INT TERM
printf '%s\n' 'Old project recovered from pinned local content; verify delivery and record return.'
)
```

On return with separate projects, the published project stays stopped. With a shared
project name, that project now runs the recovered local image using the old files.
The published env is retained for a future deliberate migration and does not describe
the recovered local image. Record the actual image and configuration explicitly;
use the old recovery wrapper until remigrating. Real update/rollback/migration timing,
active-work cleanup and actual Telegram recovery remain **T064**, separate from
controlled shell/lifecycle checks.

## Automatic updates

Optional (feature 010). A host updater checks for a new accepted release every 30 minutes
and a few minutes after every boot, installs it, rolls back to the previous digest if it
does not stay healthy, and sends the operator a Telegram message from the bot after every
attempt. It is meant for a server the operator cannot always reach. The manual procedures
above stay supported; pause the updater while using them.

**What one check does.** It lists releases anonymously, takes the newest accepted
(`vX preview`/`vX` title, published, immutable) release newer than the running one that has
not failed or been rejected on this server, and verifies it with the verifier, policy and
pinned `gh` installed with the updater (`validate_release.py verify-image`: both signatures,
index, child manifests, configs, inventories and SBOMs; the ~2 GB source archives are not
downloaded). It then runs the update block's steps with the same Compose wrapper: config,
pull, offline `--check-config`, record the previous digest, stop it, start the candidate.
The candidate must be healthy within 180 seconds and stay healthy for 10 minutes of time in
which the host can reach Telegram; only then is `OPENMEDIA_IMAGE` saved. Otherwise the
candidate is stopped and the previous digest is started and saved again; that release is
never tried again. A Telegram outage pauses the watch instead of failing the release. A
rolled-back previous version is left running even while an outage keeps it unhealthy; if
it cannot start or keeps restarting, the updater stops and asks for manual attention.

**Trust.** Without a reviewer choosing the identity, the expected version, revision and
digest come from the release's own `release-manifest.json`, and the signature check proves
the canonical `release.yml` signed them for that tag. The installed verifier and policy are
never replaced by a release; a release that needs a newer verifier is rejected until you
reinstall the updater from a reviewed checkout.

**What it changes.** Only the `OPENMEDIA_IMAGE=` line, with the `persist_selected`
algorithm, the containers of the `openmedia` project, and its local images: after a saved
update it removes OpenMedia release images other than the running and previous ones that no
container uses, so older manual rollback targets are gone. Never `compose.yaml`, other
settings or the credential; it does not update itself. It reads the token file named by
`OPENMEDIA_TOKEN_FILE` to call `getMe` (reachability; it never reads updates, so it does not
compete with the bot's poller) and `sendMessage`. A release needing settings or Compose
changes fails its checks and is rolled back: install it manually.

**Respecting your changes.** The updater remembers the digest it left running. If the bot
is stopped while no attempt is in progress, or another digest runs or is selected, it does
nothing, pauses itself and tells you once.

### Install the updater

Prerequisites: a working 008 deployment in `/opt/openmedia` running a published release by
digest; host Python 3.11+; outbound HTTPS to GitHub, GHCR, Telegram and
`tuf-repo-cdn.sigstore.dev`. From the operator account, open a private chat with the bot
and send it any message, then find that account's numeric chat ID. The ID is nonsecret but
private: it goes only into the root-only updater config.

From a separately reviewed checkout of the canonical repository:

```bash
sudo deploy/updater/install.sh install
```

It copies the updater, the verifier and policy, installs the pinned `gh`, asks for the chat
ID, installs the systemd units and the `openmedia-updater` command, then runs
`install-check`: deployment files present, token file readable, the running digest matched
to a verified release, and a test message delivered. Only then is the timer enabled.
`install.sh upgrade` replaces the updater and verifier and keeps config and state;
installing again clears earlier rejections.

| Path | Content |
|---|---|
| `/opt/openmedia/updater/` | updater, `verifier/`, `tools/gh`, `config.json` (root 0600) |
| `/var/lib/openmedia-updater/state.json` | record of what runs, attempts, failed and rejected releases, queued messages |
| `/etc/systemd/system/openmedia-updater.{service,timer}` | oneshot service and timer |

### Operate it

```bash
sudo openmedia-updater status            # versions, paused or manual attention, last check, failed/rejected
sudo openmedia-updater pause             # before manual work; waits for an attempt to finish
sudo openmedia-updater resume            # after manual work, from the running, selected, verified release
sudo openmedia-updater clear VERSION     # allow a failed or rejected release to be tried again
sudo openmedia-updater clear-attention   # after repairing a failed rollback by hand
sudo openmedia-updater run --dry-run     # show what the next check would install; changes nothing
sudo systemctl start openmedia-updater.service   # run a check now
journalctl -u openmedia-updater          # one line per check and step; no token or chat ID
```

Messages are plain text: updated, rolled back (with the reason and whether the release will
be retried), rejected, did not install (configuration check failed; the bot was not
stopped), paused, manual attention needed, and repeated fetch failure (after 6 failed
checks). A message that cannot be delivered is kept (newest 20) and sent at a later check.

After a power cut or crash during an update, the check a few minutes after boot puts the
previous version back and saves it; the release is tried again later, and counts as failed
after a second interruption.

### Remove the updater

```bash
sudo deploy/updater/install.sh remove
```

It pauses (waiting for an attempt to finish), disables the timer and deletes the updater
files and state. The bot keeps running on its saved selection.

## Sending files up to 512 MB (local Bot API server)

Optional (feature 011). Telegram's hosted Bot API accepts uploads of at most 50 MB. The image
also carries Telegram's own Bot API server; when it has your Telegram application
credentials the bot starts it inside the container on 127.0.0.1 and sends files up to
512 MB through it. Without them nothing changes: delivery stays hosted with the 50 MB cap.
Local mode is chosen only by the two credential files below; there is no on/off setting
in `deploy.env`.

**Turn it on.** Use the same operator session and shell functions as the update and
maintenance procedures (`dc`, `stop_selected`, `start_checked`, `confirm_selection`).

1. Pause the updater, if installed: `sudo openmedia-updater pause`.
2. Sign in at [my.telegram.org](https://my.telegram.org) with a Telegram account, open
   "API development tools" and create an application. Keep its `api_id` (digits) and
   `api_hash` (32 hexadecimal characters) private; they identify the application, not the bot.
3. Write them as root-owned files readable by the container's group. Typing into `read`
   keeps the values out of shell history and out of any process's arguments (`printf` is a
   shell builtin), and `-s` hides the hash while you paste it:

```bash
(
set -euo pipefail
sudo install -d --mode=0750 --owner=root --group=10001 /opt/openmedia/telegram-api
read -r -p 'api_id: ' api_id
read -r -s -p 'api_hash: ' api_hash; echo
[[ "$api_id" =~ ^[0-9]{1,10}$ && "$api_hash" =~ ^[0-9a-f]{32}$ ]] || { echo 'Malformed value; nothing written.' >&2; exit 1; }
printf '%s' "$api_id" | sudo install --mode=0640 --owner=root --group=10001 /dev/stdin /opt/openmedia/telegram-api/api_id
printf '%s' "$api_hash" | sudo install --mode=0640 --owner=root --group=10001 /dev/stdin /opt/openmedia/telegram-api/api_hash
unset api_id api_hash
sudo stat -c '%U:%g %a %n' /opt/openmedia/telegram-api /opt/openmedia/telegram-api/api_id /opt/openmedia/telegram-api/api_hash
)
```

   Alternatively create each file with `sudoedit` and then set the same owner and mode.
4. Make sure the installed `/opt/openmedia/compose.yaml` is this repository's current copy:
   it must declare the `openmedia-work` volume and mount `/opt/openmedia/telegram-api`
   read-only. Compose creates the volume on first start (owned by UID 10001, from the image);
   check it afterwards with `sudo docker volume ls --filter name=openmedia-work`. Re-install
   the file with the `sudo install` line from the provisioning block if it is older.
5. Restart on the running digest and confirm it is healthy:

```bash
(
set -euo pipefail
confirm_selection "$ACTIVE_IMAGE"
stop_selected "$ACTIVE_IMAGE"
dc "$ACTIVE_IMAGE" run --rm --no-deps -T --pull never \
  openmedia python -m openmedia --check-config
start_checked "$ACTIVE_IMAGE"
confirm_selection "$ACTIVE_IMAGE"
)
```

   `--check-config` prints `delivery=local (max 536870912 bytes)` when the files were read
   (`delivery=hosted` otherwise) and names a malformed file without printing its value.
6. Resume the updater: `sudo openmedia-updater resume`. The installed updater must be
   upgraded once for this feature (`sudo deploy/updater/install.sh upgrade` from a reviewed
   checkout of a release that includes feature 011) before it can update a bot running in
   local mode; do that before resuming.

On every start in local mode the bot first tells Telegram's hosted service to release the
bot (`logOut`), then talks only to its own server. The first Telegram-visible effect of
switching can take a moment; a failing `logOut` is retried with a growing delay while health
stays not-ready. Because the bot then works only through the local server, **the move is
not instant to reverse**: see below.

**Turn it off.** Pause the updater, remove both files, restart as in step 5, resume:

```bash
sudo rm -f /opt/openmedia/telegram-api/api_id /opt/openmedia/telegram-api/api_hash
```

Telegram's hosted service refuses a bot that was recently logged out through a local server
until about 10 minutes have passed, so expect up to 10 minutes before the bot answers again
in hosted mode; health stays not-ready meanwhile. A process with only one of the two files
refuses to start (exit 2, no value printed): remove or complete the pair.

**Disk.** Local mode keeps downloads in the `openmedia-work` volume (`/var/lib/openmedia/work`),
swept at every start. Size it for 2 x the per-file cap x `OPENMEDIA_MAX_WORKERS`: the default
2 GiB (2 x 512 MiB x 2 workers) must be free on the Docker data disk. `deploy.env` may lower
`OPENMEDIA_LOCAL_MAX_FILE_BYTES` (at most 536870912) and set
`OPENMEDIA_LOCAL_WORKSPACE_BYTES` (at least twice the cap); both are commented out in the
example. The 50 MB `OPENMEDIA_MAX_FILE_BYTES` and `OPENMEDIA_WORKSPACE_BYTES` keep their
meaning for hosted mode only. The root filesystem stays read-only and the 512 MiB `/tmp`
tmpfs is unchanged.

## Maintenance

Use one operator/change session and the `dc`, `stop_selected`, `start_checked` and
`confirm_selection` functions above. Set `ACTIVE_IMAGE` to the verified digest currently
selected in `/opt/openmedia/deploy.env`, including after rollback. Confirm it agrees
with the running image before maintenance:

```bash
confirm_selection "$ACTIVE_IMAGE"
```

With the [automatic updater](#automatic-updates) installed, run `sudo openmedia-updater pause`
first and `sudo openmedia-updater resume` when the bot is running and selected again.

Keep the operator record private. Capture selected fields only: never run a full
`docker inspect`, `compose config`, environment dump or HTTP debug trace for public
evidence. Tokens, submitted links and Telegram identifiers must stay out of console
output and published records. Canceled work is not resumed after any restart; users
check for an uncertain delivery before submitting again.

### Inspect health, logs and resources

```bash
(
set -euo pipefail
dc "$ACTIVE_IMAGE" ps -a openmedia
container=$(dc "$ACTIVE_IMAGE" ps -q openmedia)
test -n "$container"
sudo docker inspect --format 'running={{.State.Running}} health={{.State.Health.Status}} restarts={{.RestartCount}} started={{.State.StartedAt}}' "$container"
dc "$ACTIVE_IMAGE" logs --no-color --tail 100 --since 10m openmedia
sudo docker stats --no-stream --format 'name={{.Name}} cpu={{.CPUPerc}} memory={{.MemUsage}} pids={{.PIDs}}' "$container"
)
```

The parent writes a heartbeat every 15 seconds; readiness also requires a successful
Telegram poll within 90 seconds. The image healthcheck reads local freshness state,
starts no poller and makes no network request. Its interval is 30 seconds, timeout
5 seconds, three retries, with a 120-second startup grace. Status can therefore lag an
outage or recovery; the startup procedure separately limits its wait to 180 seconds.
A media-source outage can fail downloads while Telegram polling remains healthy.
Unhealthy status alone never restarts the service. Inspect bounded console logs and
the affected upstream before deciding on an operator-initiated stop or update.
The 512 MiB tmpfs counts against the 2 GiB memory limit; one-shot stats is an observation,
not a guarantee of space for a particular delivery.

Diagnostics remain **off by default**. If required for a private investigation, provision
storage explicitly before setting `OPENMEDIA_DIAGNOSTIC_LOG=1` in `deploy.env`:

```bash
sudo install -d --mode=0700 --owner=10001 --group=10001 /opt/openmedia/diagnostics
sudoedit /opt/openmedia/compose.yaml
sudoedit /opt/openmedia/deploy.env
```

Add this mount to the existing `services.openmedia` mapping in the installed Compose
file (do not replace the other restrictions), and keep the log directory setting at
`/var/log/openmedia`:

```yaml
    volumes:
      - type: bind
        source: /opt/openmedia/diagnostics
        target: /var/log/openmedia
        bind:
          create_host_path: false
```

Run `dc "$ACTIVE_IMAGE" config --quiet`, then the isolated `--check-config` command
from installation. After both succeed, use `stop_selected "$ACTIVE_IMAGE"`,
`start_checked "$ACTIVE_IMAGE"`, and `confirm_selection "$ACTIVE_IMAGE"` in that order
under `set -euo pipefail`. A failure stops the sequence. The mount is writable only
for the application identity and privileged host administrators. Files are mode 0600
in the 0700 directory, named by UTC date; retention is at most 14 day files and
50,000,000 bytes total, with entries capped at 65,536 bytes. They contain submitted
links and Telegram identifiers, including refused requests; never publish their raw
contents. They exclude tokens, signed media URLs and media bytes. Use only the
[feature 002 privacy/retention contract](../specs/002-file-logging/contracts/diagnostic-log.md).
Turning diagnostics off and recreating the service leaves existing files on the host;
retain or delete them explicitly under the same privacy policy. They are not restoration
data and are excluded from the backup below.

### Rotate the runtime credential

This block assumes the default host secret path. If `OPENMEDIA_TOKEN_FILE` selects
another path, use that exact absolute path and a temporary file in its protected parent
directory instead. Confirm the GID 10001 membership checks from installation still hold.
Prepare a replacement through a protected editor, never a token literal in a command.
If issuance revokes the current credential immediately, expect downtime from issuance.
Stop every poller using this token before replacement. The following block stops on any
failure; `start_checked` force-recreates the single-file mount and cleans failed startup:

```bash
(
set -euo pipefail
confirm_selection "$ACTIVE_IMAGE"
replacement=$(sudo mktemp /opt/openmedia/secrets/.telegram_bot_token.XXXXXX)
trap 'sudo rm -f -- "$replacement"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
sudo chmod 0600 "$replacement"
sudoedit "$replacement"
sudo test -s "$replacement" || {
  printf '%s\n' 'Replacement is empty; the running service was not touched.' >&2; exit 1; }
sudo chown root:10001 "$replacement"
sudo chmod 0640 "$replacement"
stop_selected "$ACTIVE_IMAGE"
sudo mv -fT -- "$replacement" /opt/openmedia/secrets/telegram_bot_token
dc "$ACTIVE_IMAGE" run --rm --no-deps -T --pull never \
  openmedia python -m openmedia --check-config
start_checked "$ACTIVE_IMAGE"
confirm_selection "$ACTIVE_IMAGE"
printf '%s\n' 'Replacement polling health passed; verify real use and complete rotation record.'
)
```

The rename is atomic on the same filesystem. An existing file bind mount can retain the
old inode; `restart` alone is insufficient. Local validation proves readability and shape,
not remote authentication. An empty replacement (for example an editor quit without
saving, or a paste that did not land) ends the block before anything is stopped: the
service keeps running on the current credential. Paste only the token itself. Confirm
fresh healthy polling and a real private-chat request with the replacement credential before accepting rotation. Do not record its value/hash.
If local validation fails, the old service stays stopped. If authentication, health or
startup fails, `start_checked` stops the attempt. After terminal loss, run
`stop_selected "$ACTIVE_IMAGE"` and confirm absence before retrying. Prepare a corrected
current credential and repeat the replacement/preflight/start steps (omit the initial
`confirm_selection` when already stopped). Never restore a revoked token. Software
rollback also uses the current credential. Remove any abandoned `.telegram_bot_token.*`
file by its exact recorded path and clean protected editor temporary/backup files;
do not print them. File unlinking is not guaranteed secure erasure on SSDs or snapshots;
apply host encrypted-storage, snapshot and backup retention practices to secret copies.

### Back up and restore configuration

Back up the reviewed Compose file, `deploy.env`, the current credential and the private
operator record containing the verified version/source/index identity. Include any
deliberately retained migration files separately: `old.env` contains a credential.
No media, tmpfs, heartbeat or request state is restoration data. Optional diagnostics
are private investigation data with their own retention, not part of this backup.

Use an operator-provisioned **encrypted backup filesystem** mounted at
`/mnt/openmedia-encrypted-backup`, with root-only access and separately protected recovery
keys. Verify encryption and access controls through your host backup system first;
`mountpoint` only checks that a mount exists, not encryption. Keep a consistent snapshot
in one change session, with no concurrent rotation/configuration update:

```bash
(
set -euo pipefail
sudo mountpoint -q /mnt/openmedia-encrypted-backup
backup=$(sudo mktemp -d /mnt/openmedia-encrypted-backup/openmedia.XXXXXX)
sudo chmod 0700 "$backup"
sudo install -m 0600 -o root -g root /opt/openmedia/compose.yaml "$backup/compose.yaml"
sudo install -m 0600 -o root -g root /opt/openmedia/deploy.env "$backup/deploy.env"
sudo install -m 0600 -o root -g root /opt/openmedia/secrets/telegram_bot_token "$backup/telegram_bot_token"
printf 'Protected backup directory: %s\n' "$backup"
)
```

For a custom secret path substitute it explicitly. Copy the operator record with the
backup tool's protected-file facility, then verify recoverability privately. Treat the
entire backup as a credential, restrict readers and expire obsolete copies after rotation.
Do not upload it as release or validation evidence.

Restore on a supported host after installing Docker and checking capabilities. First
stop and confirm the old host/project poller; do not boot a restored copy while the old
one can still poll. Select one protected backup, review its Compose/settings privately,
and verify the intended release against trusted evidence again. If the saved token is
revoked or superseded, provision the **current valid credential**, not the saved one.
The following file restore is for a stopped destination, using the default secret path:

```bash
(
set -euo pipefail
sudo install -d -m 0750 -o root -g root /opt/openmedia
sudo install -d -m 0700 -o root -g root /opt/openmedia/secrets
sudo install -m 0640 -o root -g root "$BACKUP_DIR/compose.yaml" /opt/openmedia/compose.yaml
sudo install -m 0600 -o root -g root "$BACKUP_DIR/deploy.env" /opt/openmedia/deploy.env
# CURRENT_TOKEN_INPUT is an absolute protected file containing the current valid token.
sudo install -m 0640 -o root -g 10001 "$CURRENT_TOKEN_INPUT" /opt/openmedia/secrets/telegram_bot_token
)
```

Set `BACKUP_DIR` and `CURRENT_TOKEN_INPUT` to actual protected paths before execution.
Review any restored custom secret path or diagnostic mount: provision its permissions
or deliberately disable diagnostics before preflight. Repeat GID membership checks,
set `CANDIDATE_IMAGE` to the verified restored selection, and run the **complete**
installation pull/preflight and first-activation blocks. Require selected/running digest
agreement, real polling health and real delivery. If any prerequisite fails, keep the
restored service stopped and correct it before activation. Clean temporary credential
inputs under host storage practices. Users submit fresh requests; restoration resumes
no old selections, downloads or uncertain sends.

### Remove this deployment

Inventory the fixed project's containers first, and retain a protected backup if recovery
is intended. Run only against the reviewed `/opt/openmedia/compose.yaml` and env file:

```bash
(
set -euo pipefail
dc "$ACTIVE_IMAGE" ps -a
stop_selected "$ACTIVE_IMAGE"
dc "$ACTIVE_IMAGE" down --timeout 30
remaining=$(sudo docker ps -aq --filter label=com.docker.compose.project=openmedia)
test -z "$remaining"
)
```

This removes the identified Compose containers/default network and their ephemeral work
and console logs. It leaves `/opt/openmedia/compose.yaml`, `deploy.env`, `secrets/`,
optional `diagnostics/`, migration/recovery files, private change records, encrypted
backups and local images. Decide explicitly which to retain or delete, using exact
owned paths and host credential/privacy practices. Remove an image by its exact reference
only after confirming no deployment/recovery needs it. Do not use host-wide prune,
`--remove-orphans`, `--volumes` or broad recursive deletion. Other projects are untouched.
Restoration requires reviewed config, current credentials, a retrievable verified digest,
correct host ownership and no other poller, followed by the restore/preflight/activation
procedure above; retained files alone do not restart the bot.

### Recovery and outage acceptance cases

Run these **separately on an isolated acceptance host**, after installation acceptance.
Use a real dedicated bot and record UTC, exact release/host/tool identities and actual
outcomes in T065. These steps are acceptance procedures, not evidence that they ran.
After reconnecting, redefine the runbook functions and `ACTIVE_IMAGE` from the protected
record. Docker's [`unless-stopped` policy](https://docs.docker.com/engine/containers/start-containers-automatically/)
recovers unexpected exits and running services across reboot, while preserving intentional
stops. Keep it as the sole restart mechanism; add no autoheal agent or second process manager.
The automatic updater never starts a container the operator stopped.

**Unexpected process exit:** start healthy, let the service run for at least 10 seconds
(Docker's restart-monitoring threshold), and record identity/restart count with the
inspection block. Trigger an exit **inside** the container rather than an operator
`docker stop`/`kill`, which is unsuitable for proving unexpected-exit recovery:

```bash
(
set -euo pipefail
confirm_selection "$ACTIVE_IMAGE"
container=$(dc "$ACTIVE_IMAGE" ps -q openmedia)
test -n "$container"
sudo docker exec "$container" python -c 'import os, signal; os.kill(-1, signal.SIGKILL)'
)
```

PID 1 is Compose's init (`init: true`), and the kernel ignores SIGKILL sent to a
namespace's init from inside it, so the command kills every other process instead
(`-1`): the application dies abruptly, the init exits with its status and the container
stops. The exec call can return nonzero because its container exits; record that result.
Observe with the inspection block without running `up`/`start`: within an acceptance
deadline of 180 seconds, require automatic restart, increased restart count, healthy
polling and real delivery, with only one poller. If it does not recover, record failure
and explicitly stop before manual repair. This forced-exit test does not prove graceful
active-work shutdown (T064 covers that separately).

**Running service across reboot:** start with `confirm_selection "$ACTIVE_IMAGE"`,
record container/image identity, then execute:

```bash
sudo reboot
```

After reconnecting and Docker becoming available, inspect without running `up`/`start`.
Require automatic recovery of the selected digest and fresh polling health within
180 seconds of Engine availability, then real delivery and one poller. Record boot ID
(`cat /proc/sys/kernel/random/boot_id`), observed recovery timing and any failure.

**Intentional stop across reboot:** run the following as a separate case:

```bash
(
set -euo pipefail
stop_selected "$ACTIVE_IMAGE"
dc "$ACTIVE_IMAGE" ps -a openmedia
sudo reboot
)
```

After reconnecting, `dc "$ACTIVE_IMAGE" ps --status running -q openmedia` must succeed
with empty output; `ps -a` must show the retained stopped service. Observe for at least
180 seconds after Engine availability without starting it, and confirm no polling.
Only after recording the case, deliberately use `start_checked "$ACTIVE_IMAGE"` and
`confirm_selection "$ACTIVE_IMAGE"` under `set -euo pipefail` to restore service.

**Temporary upstream outage:** start healthy and record container ID, `StartedAt` and
restart count. Disconnect only this service from its actual Compose network, preserving
host SSH and unrelated services. First discover and record the single network:

```bash
(
set -euo pipefail
confirm_selection "$ACTIVE_IMAGE"
container=$(dc "$ACTIVE_IMAGE" ps -q openmedia)
network=$(sudo docker inspect --format '{{range $name, $settings := .NetworkSettings.Networks}}{{$name}}{{"\n"}}{{end}}' "$container")
test -n "$network"
[[ "$network" != *$'\n'* ]]
printf 'Reconnect record: container=%s network=%s\n' "$container" "$network"
restore_network() { sudo docker network connect "$network" "$container"; }
trap restore_network EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
sudo docker network disconnect "$network" "$container"
read -r -p 'Observe outage in a second session; press Enter to reconnect: ' _
)
```

In the second session use only the inspection block. After poll freshness and health
retry windows expire, require unhealthy status, unchanged restart count/StartedAt and
the same single running container. Do not restart solely for unhealthy status. Press
Enter to restore connectivity, then observe healthy polling within 180 seconds and
successful delivery, without restart or a second poller. After terminal loss or a failed
trap, execute `sudo docker network connect "$network" "$container"` using the exact
recorded values; inspect attached networks before retrying a reported connect failure.
Keep the record until reconnection is confirmed. A real source-only outage is a separate
media limitation: it need not make Telegram health unhealthy. Record it in T066 without
claiming a successful media capability or widening anonymous access.

## Maintainer release procedure

Release from the canonical public repository `hman-pro/openmedia`, numeric GitHub
repository ID **1380348601**. Tag creation must be restricted to maintainers, and tag
updates/deletion restricted, through active repository rulesets. Enable immutable
releases in repository settings before staging sources. The workflow validates the
actual effective rules and later requires the published sources release's `immutable`
flag; a tag prefix or public repository alone is insufficient authority.

Complete all story implementation and the final candidate gates before creating a
public preview (T059–T062). On the reviewed, committed candidate, choose a new exact
version. Existing image versions are never overwritten. For example:

```bash
set -euo pipefail
version=v0.1.0-preview.1
revision=$(git rev-parse HEAD)
git tag --annotate "sources-$version" "$revision" --message "Matching sources for $version"
git push origin "refs/tags/sources-$version"
git tag --annotate "$version" "$revision" --message "$version preview"
git push origin "refs/tags/$version"
```

Both tags must point to the same full commit. Source tags do not trigger image pushes.
The release workflow serializes publication without cancellation, reruns controlled
checks and both **native** architectures, and checks complete inventories, matching
sources/notices, pins, source availability, and both imported archive/config identities
before the first image push. Publishing jobs do not rebuild application images.

The completed `sources-VERSION` release is published first with all its assets. Its
public assets must download anonymously and match every recorded hash. The image release
remains a draft. Only matching existing immutable source assets may be reused; nothing
is appended to a published release. The final release contains the exact OCI index,
raw child manifests, per-platform SPDX inventories, signed provenance, signed release
manifest, and checksums. Sources/notices remain in the sources-only release. The manifest
hashes material assets, and excludes itself, its own attestation, and `SHA256SUMS` to
avoid cycles. Transfer checksums alone are not signature verification.

Native job artifacts are temporary (one-day retention). They contain checked Docker
archives, actual inventories, retained notices and smoke records; these are distinct
from the indefinitely retained public source materials. Archive SHA256, OCI config ID,
child manifest digest and index digest identify different objects. On Docker's containerd
image store `docker inspect .Id` can identify an index; promotion reads actual config bytes
from Docker archives instead. Default build provenance is disabled, and the final exact
index is signed after promotion.

The workflow starts with `contents: read`; ordinary PR/branch checks have no publishing
permissions or bot token. Authority uses package read access. Source staging uses
contents write; promotion uses package write and contents write to record incomplete
publication; signing uses contents write, OIDC and attestations write. All external
actions use reviewed full commits, and downloaded tools use reviewed exact checksums.
No workflow deploys or updates an operator's server.

Before promotion, the controlled receipt must match the current source, workflow run
and attempt. After a cancelled pre-push run, rerun **all jobs**, rather than only failed
jobs: reusing an earlier attempt's successful controlled job is rejected before image
writes. If immutable sources have already been published and the checked artifacts
have expired, use a new preview version and matching source tag, and run the complete
pipeline. Retain the earlier source release and incomplete image draft. Rebuilt
inventories and source assets must never replace the earlier immutable materials.

At the first package creation, the owner must open the canonical
[OpenMedia package settings](https://github.com/hman-pro/openmedia/pkgs/container/openmedia)
and set GHCR visibility to **public**. Repository visibility does not set package
visibility. If anonymous pulls fail, distribution remains incomplete and the final
release stays draft. After the owner corrects visibility, rerun only the failed evidence
job against the already promoted matching images; do not rerun successful publication
or move version tags. T060 records the actual owner-controlled bootstrap/settings proof.

A pre-push failure writes no images. Failure after any attempted image push may leave
partial distributed artifacts: preserve their source materials and label the release
**INCOMPLETE**. Signing/image access failure keeps the final release draft. Failed
public evidence downloads after finalization keep the immutable release and sources,
but prevent acceptance. Never repair a distributed version by changing its content.
Use a new version when content must change. Preserve partial promotion-state artifacts
and the failing Actions run for diagnosis.

## Account-free verification

Use host Python 3.11+ and GitHub CLI **2.103.3**. Obtain the verifier and
[verification policy](../release/verification-policy.json) from a separately reviewed
canonical repository commit, rather than trusting a policy supplied by downloaded
release assets. The verifier independently pins repository ID 1380348601, the canonical
repository URL, `.github/workflows/release.yml`, GitHub's OIDC issuer and GitHub-hosted
builders. It uses the CLI's established verifier roots. Release-supplied roots are rejected.

On a supported native Linux host, install the checksum-pinned CLI using the reviewed
repository helper (it also supports pinned Syft, regctl and Buildx for maintainers):

```bash
set -euo pipefail
python3 scripts/release/install_tools.py --output "$PWD/release-tools" gh
export PATH="$PWD/release-tools:$PATH"
gh --version
```

Choose the release tag, full expected source commit and index digest independently.
Download `release-manifest.json`, both `.sigstore.json` bundles, `release-index.json`,
`manifest-amd64.json`, `manifest-arm64.json`, both `sbom-*.spdx.json`, `SHA256SUMS`, and
every material asset listed in the manifest from the canonical version or matching
`sources-VERSION` release into one directory. These HTTPS assets and image pulls require
no GitHub or registry account. The source parts contain the exact material, installed
notice and recipe files declared in `source-manifest.json`; verification checks their
inner hashes and paths as well as the outer archive hashes.

```bash
set -euo pipefail
# Replace these with the reviewed release selection; never paste a credential here.
version=v0.1.0-preview.1
revision=REVIEWED_FULL_40_HEX_COMMIT
image=ghcr.io/hman-pro/openmedia@sha256:REVIEWED_64_HEX_INDEX_DIGEST
python3 scripts/release/validate_release.py verify --directory release-assets \
  --image "$image" --version "$version" --source-revision "$revision" \
  --policy release/verification-policy.json
```

The helper invokes `gh attestation verify` on the **exact raw index bytes** and exact
release-manifest bytes using local bundles and empty GitHub/Docker configurations,
with inherited authentication variables removed. It enforces signed repository numeric
ID, source ref/commit, workflow/issuer and hosted builder, then verifies the selected
index, child/config joins and all source/SBOM/material hashes. It does not use the
registry-authenticated `gh attestation verify oci://...` path or a Docker-save tar as
a substitute subject.

Require a nonzero exit for tampering and wrong selections before relying on verification:

```bash
set -euo pipefail
cp release-assets/release-index.json release-index.original
trap 'cp release-index.original release-assets/release-index.json; rm -f release-index.original' EXIT
printf ' ' >> release-assets/release-index.json
if python3 scripts/release/validate_release.py verify --directory release-assets \
  --image "$image" --version "$version" --source-revision "$revision" \
  --policy release/verification-policy.json; then
  echo 'ERROR: modified index unexpectedly verified' >&2
  exit 1
fi
cp release-index.original release-assets/release-index.json
```

Repeat in a disposable directory for a modified manifest or SBOM, and a wrong expected
version/commit/digest. The publication workflow also exercises the real local bundles
with an incorrect signer workflow before finalization. The actual own-release signed
raw-index proof is a mandatory public acceptance gate, not established by the controlled
certificate fixtures.

A successful public distribution workflow accepts a **preview**, with external
server/media and inherited stable-readiness gates reported separately. The immutable
manifest references pending gates; the completed Actions run records the later public
download result. A sources-only release is a redistribution artifact, not a runnable
accepted image release.

Included runtime notice texts can also be read without polling:

```bash
set -euo pipefail
docker run --rm --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --entrypoint gzip "$image" \
  -dc /usr/local/share/doc/openmedia/RUNTIME_NOTICES.txt.gz
```
