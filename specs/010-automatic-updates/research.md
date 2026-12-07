# Research: Automatic Server Updates with Rollback

## R1. Where the updater runs and what to reuse

- **Decision**: A host Python stdlib program run by a systemd `Type=oneshot` service and timer.
- **Rationale**: Docker control is root-equivalent; on the host it adds nothing the operator's
  manual procedure does not already use. systemd is present on every supported host, runs a check
  soon after boot (`OnBootSec`) and prevents overlapping runs of one unit.
- **Alternatives**: Watchtower/Diun (tag-following, no Sigstore identity check, no last-digest
  rollback, extra long-running container with the Docker socket); updater in the bot container
  (breaks 008 hardening); GitHub Actions push (inbound access plus stored credentials, contradicts
  "publication never deploys"); cron (no overlap protection, no boot catch-up, poorer journal).

## R2. Trust root for automatic selection

- **Decision**: Read the expected version, source revision and index digest from the candidate's
  own `release-manifest.json`, then require `verify-image` to prove that `release.yml` of
  repository ID 1380348601 signed both the manifest and the raw index for that exact tag and
  commit. The verifier, policy and `gh` binary are the copies installed with the updater.
- **Rationale**: The manual guide's "choose independently" step needs a human reviewer. Without
  one, the signature is the only authority; a release cannot vouch for itself because the policy,
  issuer, workflow path and repository ID come from the installed copy. The tag in the listing
  must equal the manifest `version`, and the release must be immutable.
- **Consequence**: An attacker would need to run the canonical release workflow on a maintainer
  tag, which the 008 rulesets restrict to maintainers.

## R3. Version order

- **Decision**: Parse `vMAJOR.MINOR.PATCH[-PRERELEASE]` with the SemVer 2.0 precedence rules
  (numeric identifiers compared numerically, a release without prerelease ranks above its
  prereleases). Build metadata is not accepted (the publisher never produces it). Tags that do not
  parse are ignored.
- **Rationale**: `preview.10 > preview.9` needs numeric comparison; string order would be wrong.

## R4. Failure classification

| Situation | Class | Effect |
|---|---|---|
| GitHub API/asset download error, timeout, 5xx, rate limit | transient | retry next check; message once after 6 consecutive for this release |
| Asset size or SHA-256 differs from the manifest | content | re-download once; again → rejected |
| `verify-image` exit 3 (local content, identity or attestation-claims mismatch) | content | re-download once; again → rejected |
| `verify-image` exit 4 (`gh attestation verify` failed) and Sigstore TUF CDN reachable | rejected | permanent, message |
| exit 4 and TUF CDN unreachable | transient | as above |
| tag ≠ manifest version, missing asset, unparsable manifest | rejected | permanent |
| `pull` fails | transient | |
| `config --quiet` or `--check-config` fails | failed | marked failed, message (a release incompatible with current settings) |

- **Rationale**: `gh attestation verify` fetches the Sigstore trusted root online even with local
  bundles, so its failure alone is ambiguous. Probing `https://tuf-repo-cdn.sigstore.dev` after a
  failure separates an outage from a bad signature. Whatever the class, an unverified release is
  never installed; only the message differs.

## R5. Health, outages and the watch

- **Decision**: "Telegram reachable" = `getMe` succeeds from the host with the deployment token
  within 10 s. During the 180 s start wait, any failed probe turns a non-healthy result into an
  outage abort (rollback, not counted as a failure or an interruption). During the watch, time
  accrues only while the probe succeeds; `unhealthy` fails the candidate only after 120 s of
  continuous reachability; a stopped container or a higher restart count fails it only under
  the same condition. During a rollback, the previous version's restarts count toward
  "keeps crashing" only after 120 s of reachability too.
- **Why restarts are outage-aware (found in VM acceptance, 2026-12-07)**: the bot exits when
  it cannot reach Telegram at startup and Docker's `unless-stopped` policy restarts it, so an
  outage produces a restart loop in any version. Counting those restarts would turn every
  outage during a rollback into "manual attention".
- **Rationale**: The image health check (`--interval=30s --retries=3 --start-period=120s`)
  needs up to ~90 s to turn healthy again after an outage, so an immediate verdict would blame
  the candidate for Telegram's outage. `getMe` does not read updates, so it never conflicts with
  the bot's `getUpdates` poller.
- **Cap**: 2 h after candidate start without 10 accrued minutes → rollback as interruption.

## R6. Interruption reconcile table

The attempt record is written before the first stop, so every swap interruption is visible.

| Phase recorded | State found after boot or crash | Action |
|---|---|---|
| `swapping` | anything | stop the service (candidate or previous, whichever runs), start previous, persist previous; count one interruption for the candidate |
| `watching` | candidate running (Docker restarted it) | same as `swapping`: roll back; count one interruption |
| `rolling_back` | anything | finish the rollback (idempotent) |
| `persisting` | candidate running | finish persist and confirm; message "updated" |

A release with 2 counted interruptions is marked failed. Outage aborts and the 2 h cap do not
count. Rolling back after an interrupted watch costs one extra short downtime but needs no
judgement about a half-watched candidate; the candidate is retried at the next check.

Because the timer's `OnBootSec=3min` runs a check soon after boot, a bot left
stopped by an interrupted swap is restored within minutes. A container stopped by the operator is
distinguished by the absence of an attempt record.

## R7. Acceptance fault injection without a broken release

- **Decision**: In the disposable VM, add an `iptables` rule in Docker's `DOCKER-USER` chain that
  drops container traffic to Telegram's published address ranges, while the host itself still
  reaches Telegram. The candidate then never becomes healthy while the host probe succeeds, which
  is exactly a "broken release". Removing the rule restores service.
- **Rationale**: No fault hook in production code and no broken release published. The same
  setup also proves FR-015: the previous version starts, stays unhealthy, and is left running.
- **Interruption cases**: `systemctl kill --signal=KILL openmedia-updater.service` and a VM
  reboot during `swapping` and `watching`.

## R8. Image retention

- **Decision**: After a successful update, remove local `ghcr.io/hman-pro/openmedia` images whose
  digest is neither the running one nor `previous`, and which no container (any state) references.
- **Rationale**: FR-028; keeps disk use bounded at two images (~1 GB each).

## R9. Asset download

- **Decision**: `urllib` with HTTPS only; first hop `github.com/hman-pro/openmedia/releases/download/…`;
  redirects allowed only to `release-assets.githubusercontent.com` and
  `objects.githubusercontent.com`; per-asset byte limit from the manifest size (+0); 60 s timeout
  per request; files written into a fresh `0700` directory removed after the check.
- **Assets**: from the image release: `release-manifest.json`, `release-manifest.sigstore.json`,
  `provenance.sigstore.json`, `release-index.json`, `manifest-{amd64,arm64}.json`,
  `sbom-{amd64,arm64}.spdx.json`; from `sources-<tag>`: `source-manifest.json`,
  `inventory-{amd64,arm64}.json`. About 25 MB.
