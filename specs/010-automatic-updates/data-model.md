# Data Model: Automatic Server Updates with Rollback

All records live in one JSON document, `state.json`, owned by root, mode 0600, replaced
atomically (write to a temporary file in the same directory, fsync, `os.replace`). Unknown
`schema_version` stops the updater with a journal error and no action.

## Version

`vMAJOR.MINOR.PATCH` with an optional `-PRERELEASE` of dot-separated identifiers
(`[0-9A-Za-z-]+`, numeric identifiers without leading zeros). Order: SemVer 2.0 precedence.

## ImageRef

`ghcr.io/hman-pro/openmedia@sha256:<64 lowercase hex>`. Any other shape is refused.

## ReleaseCandidate (in memory)

| Field | Source | Rule |
|---|---|---|
| `tag` | listing `tag_name` | parses as Version; not `sources-*` |
| `title` | listing `name` | must equal `<tag> preview` or `<tag>` (a future stable title); `incomplete`/`INCOMPLETE` excluded by equality |
| `draft`, `immutable` | listing | `false`, `true` |
| `version`, `source_revision`, `index_digest` | verified `release-manifest.json` | `version == tag`; revision 40 hex; digest `sha256:` 64 hex |
| `image` | derived | `ghcr.io/hman-pro/openmedia@` + `index_digest` |

## UpdaterState (`state.json`)

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | int | `1` |
| `left` | `{version, image}` or null | what the updater last left running and selected |
| `paused` | `{reason, since}` or null | set by the operator or by the ownership check |
| `pause_requested` | bool | `pause` called while an attempt runs |
| `manual_attention` | `{reason, since}` or null | previous version crashed during rollback |
| `failed` | `{version: {reason, at}}` | never retried until cleared |
| `rejected` | `{version: {reason, at}}` | never retried until cleared or reinstall |
| `fetch_failures` | `{version: {count, notified}}` | consecutive transient failures |
| `interruptions` | `{version: count}` | counted crash/reboot interruptions |
| `attempt` | Attempt or null | an update in progress |
| `last_check` | `{at, outcome}` | for `status` |
| `outbox` | list of OperatorMessage, ≤ 20 | undelivered messages, oldest first |

Validation: version keys parse as Version; image values parse as ImageRef; `outbox` is truncated
to the 20 newest on write.

## Attempt

| Field | Meaning |
|---|---|
| `phase` | `swapping`, `watching`, `persisting`, `rolling_back` |
| `previous` | `{version, image}` running before the attempt |
| `candidate` | `{version, image}` |
| `started_at` | candidate start time (UTC ISO 8601) |
| `reason` | set when entering `rolling_back`: `failed:<why>`, `outage`, `cap`, `interrupted` |

### Transitions

```text
(no attempt) --verified+preflighted+telegram ok--> swapping
swapping --candidate healthy--> watching
swapping --start failed / not healthy (telegram ok)--> rolling_back(failed)
swapping --not healthy (telegram unreachable)--> rolling_back(outage)
watching --10 min accrued--> persisting
watching --crash, restart, or unhealthy after 120 s reachable--> rolling_back(failed)
watching --2 h cap--> rolling_back(cap)
persisting --selection persisted+confirmed--> (no attempt), left=candidate, "updated"
rolling_back --previous running, stable 10 min--> (no attempt), left=previous, "rolled back"
rolling_back --previous not running in 180 s or ≥3 restarts--> manual_attention
interrupted run: swapping|watching --reconcile--> rolling_back(interrupted)
```

On `rolling_back(failed)` the candidate goes to `failed`. On `interrupted` its
`interruptions` count increases and at 2 it goes to `failed`. `outage` and `cap` mark nothing.

## OperatorMessage

| Field | Meaning |
|---|---|
| `kind` | `updated`, `rolled_back`, `rejected`, `failed_check`, `paused`, `manual_attention`, `fetch_failing`, `test` |
| `text` | plain text, ≤ 1,000 characters, no links, no token, no chat ID |
| `created_at` | UTC |

## UpdaterConfig (`/opt/openmedia/updater/config.json`, root 0600)

| Field | Default | Rule |
|---|---|---|
| `chat_id` | required | integer (a user's private chat with the bot) |
| `deploy_dir` | `/opt/openmedia` | absolute; contains `compose.yaml`, `deploy.env` |
| `repository` | `hman-pro/openmedia` | fixed; any other value refused |

The token path comes from `OPENMEDIA_TOKEN_FILE` in `deploy.env` (absolute), never from config.
