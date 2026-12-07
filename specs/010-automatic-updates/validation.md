# Validation: Automatic Server Updates with Rollback

Date: 2026-12-07. Branch `010-automatic-updates`. Repository Python 3.13.18; VM host Python
3.12.3. `pyproject.toml` and `uv.lock` are unchanged: no new dependency.

## Controlled suite

- `uv run --locked pytest`: 1535 passed, 38 deselected (live and e2e). Before
  feature 010 the suite had 1375 tests.
- The updater tests (`tests/{unit,contract,integration}/test_updater_*.py`) and the
  `verify-image` cases in `tests/contract/test_release_policy.py` use fakes for Docker/Compose,
  GitHub, the verifier, Telegram and time. `FakeDocker` raises on any start while a service
  container runs, so every test also checks the one-poller rule.
- `uv build`: the sdist and the wheel build.

## VM acceptance (real releases)

Disposable Lima VM on the Mac: Ubuntu 24.04.5 LTS arm64, Docker from Docker's APT repository
(guide block 01). The 008 deployment was installed on v0.1.0-preview.9 by digest with guide
blocks 02–05 and the dev bot token (RAM file, stand-in editor). The operator is the e2e test
account, observed from the Mac through the Telegram user API. Scripts and logs are outside Git
in `~/openmedia-010-acceptance/`.

| Case | Outcome |
|---|---|
| Install (`install.sh install`, chat ID piped in) | real `verify-image` of preview.9 with the pinned `gh` passed; preview.9 adopted; test message received; timer enabled |
| Update (US1) | check started 10:09:42 UTC; preview.10 verified, pulled, checked, swapped, healthy, 10-minute watch passed; selection saved 10:20:13; message "OpenMedia updated from v0.1.0-preview.9 to v0.1.0-preview.10." received |
| Delivery after the update | a YouTube link sent to the auto-updated bot returned the file (36,234,258 bytes) |
| Manual rollback with pause/resume (guide) | `pause`, explicit rollback block 11 to preview.9, `resume` adopted preview.9 |
| Rollback (US2), candidate-only fault | Telegram blocked only while the preview.10 container ran (research R7, refined); preview.10 turned unhealthy during the watch; stopped; preview.9 started, stayed healthy, saved; preview.10 marked failed; message "OpenMedia rolled back from v0.1.0-preview.10 to v0.1.0-preview.9: unhealthy during the watch. v0.1.0-preview.10 will not be tried again." (10:46:48) |
| Operator stop (US3) | bot stopped with `stop_selected`; two checks: paused once ("the bot was stopped outside the updater"), nothing started, one message; `resume` refused while stopped (exit 2); after `start_checked`, `resume` adopted preview.9 |
| Kill during the watch | `systemctl kill --signal=KILL`; next check reconciled: candidate stopped, preview.9 started and saved, interruptions = 1, message "…interrupted. v0.1.0-preview.10 will be tried again later." |
| Reboot during the watch | VM rebooted 10:59; Docker restarted preview.10 (one poller, selection still preview.9); the boot check ran 7 minutes after boot, rolled back, interruptions = 2, preview.10 marked failed: "…interrupted twice. v0.1.0-preview.10 will not be tried again." |
| Kill during the swap (candidate not yet healthy) | reconciled the same way, interruptions = 1 |
| Final update | after `clear`, preview.10 installed, watched and saved (11:37:48); `status` consistent |
| Secret scan | journal, state and all runner logs: 0 occurrences of the token, 0 of the chat ID, 0 token-shaped strings |
| Remove (`install.sh remove`) | paused, timer and files removed; bot still running preview.10, selection unchanged |

Every case ended with exactly one bot running, and with the running and saved versions equal
(checked after each step with `docker ps` and `deploy.env`). The VM was deleted afterwards.
The first install-time message list, as received by the operator account, matched one message
per outcome.

### Findings fixed during acceptance

1. **Journal lines appeared only at the end of a run**: stdout is block-buffered under
   systemd. Each journal line is now flushed.
2. **Outage restarts were counted as crashes.** In the first rollback run, Telegram was
   blocked for all containers. The bot exits when it cannot reach Telegram at startup, and
   Docker restarts it, so the rolled-back preview.9 restarted 7 times. The updater set
   "manual attention" and sent the message, without looping. That is the correct verdict for
   a previous version that really crashes. In a real outage, though, it would contradict
   FR-015. Restarts and stops now count only after the server has reached Telegram for 120 s,
   both in the watch and in the rollback stability check (research R5). The fault injection
   was then narrowed to the candidate only (a watcher blocks Telegram while the preview.10
   container runs).

## Code review (T018)

A fresh reviewer read `git diff main...HEAD` against the spec and contracts. It found no
path to two pollers, no way for a release to supply its own verifier or policy, and no token
or chat ID in logs, argv, state or exceptions. Fixed:
1. An interrupted attempt is not reconciled while the operator has paused the updater.
2. `clear-attention` clears the flag only together with a successful resume.
3. A reconcile in the persisting phase saves the selection only for a running, healthy
   candidate; otherwise it rolls back as an interruption.
4. Ownership is checked again right before the swap; preparing can take minutes.
5. `verify-image` exits 5 for a broken local setup (unreadable policy, missing or wrong
   `gh`), which the updater retries; it no longer looks like a bad release.
6. A single failed Docker query during the watch or the stability check is not a verdict;
   three in a row are.
7. The manual-attention message names the actual reason.
8. Units: `Wants=docker.service` instead of `Requires=` (a Docker restart no longer kills an
   attempt), `TimeoutStartSec=6h` covers the worst case, and the meaningless `Persistent=`
   was removed.
9. `resume` and `install-check` identify the running release without sending messages or
   recording rejections.
10. Tests added for each of the above; the two-poller assertion moved into `FakeDocker`.

## Production install (2026-12-07)

Host `agentserver`: Ubuntu 26.04 x86_64, host Python 3.14.4, Docker Engine 29.10.0, Compose
5.8.0. The 008 deployment in `/opt/openmedia` ran v0.1.0-preview.9 by digest (healthy, up
7 days). Installed with `sudo deploy/updater/install.sh install` from a fresh clone of `main`
at `61f36c8` (the merge of PR #3).

| Case | Outcome |
|---|---|
| Install | `install-check` adopted preview.9; test message received by the operator; timer enabled |
| Dry run | `run --dry-run` named v0.1.0-preview.10 |
| Timer firing on enable | fired at 16:00:07 UTC (its boot delay had long passed) while the dry run held the lock: `check outcome=busy`, no change |
| Update (US1) | check started 16:00:21 UTC; preview.10 verified 16:00:32; preview.9 stopped 16:00:47; preview.10 watching 16:01:09; selection saved 16:11:22; message "updated" sent and received by the operator; 0 container restarts |
| Image cleanup | `pruned=2`: the preview.8 and preview.7 images were removed; preview.10 and preview.9 kept |
| Next check | timer scheduled for 16:31 UTC |
| Delivery after the update | a YouTube link returned a 10,450,274-byte file and a SoundCloud track a 4,221,762-byte audio message, both `confirmed`; the first SoundCloud delivery on production |

## Remaining limitations

- Exercised on the arm64 VM (all scenarios) and on x86_64 production (install and one
  update); rollback was not exercised on production.
