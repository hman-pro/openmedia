# Quickstart: Automatic Server Updates with Rollback

## Controlled checks

```bash
uv run --locked pytest tests/unit/test_updater_*.py tests/contract/test_updater_*.py \
  tests/integration/test_updater_*.py tests/contract/test_release_policy.py
uv run --locked pytest          # whole suite
```

The updater tests inject fakes for Compose/Docker, GitHub, the verifier and Telegram; no
network, no Docker.

## VM acceptance (disposable Lima VM, real releases)

Prerequisites: Lima on the workstation; the dev bot token in the keyring
(`openmedia-bot-test-token`); no other poller of the dev bot (stop `scripts/dev.sh`); the e2e
test account has started a chat with the dev bot. Its numeric user ID is the operator chat and is
kept out of Git.

1. Create an Ubuntu 24.04 VM with systemd and install Docker from Docker's APT repository
   (deploy guide "Install Docker").
2. Install the 008 deployment on the **older** release (`v0.1.0-preview.9`) by verified digest,
   with the dev token in the token file (deploy guide "Provision" and "First activation").
3. Copy a reviewed checkout of this branch into the VM and run
   `sudo deploy/updater/install.sh install` with the chat ID. Expect the test message.
4. **Rollback case (US2)**: block container traffic to Telegram in `DOCKER-USER`
   (research R7), then `sudo systemctl start openmedia-updater.service`. Expect: preview.10
   pulled and started, not healthy within 180 s while the host reaches Telegram, preview.9
   started again and left running although unhealthy, selection = preview.9, `failed` contains
   preview.10, one "rolled back" message.
5. Remove the block; `sudo openmedia-updater clear v0.1.0-preview.10`; start the service again.
   **Update case (US1)**: preview.10 healthy, 10-minute watch passes, selection = preview.10, one
   "updated" message. Send a link to the dev bot and receive the file.
6. **Operator control (US3)**: `sudo docker compose … stop`; run a check: nothing starts, paused,
   one message. `resume` refused while stopped; start the bot by hand, `resume` succeeds.
7. **Interruptions**: reinstall preview.9 by hand (008 rollback), `resume`, start a check and
   `systemctl kill --signal=KILL` it during `swapping`, then during `watching`; reboot the VM
   during `watching`. After each, the next check leaves exactly one bot running and selected, and
   `interruptions` counts as research R6 says.
8. Inspect `journalctl -u openmedia-updater` and `state.json` for token-shaped strings
   (`grep -E '[0-9]{6,}:[A-Za-z0-9_-]{30,}'` finds nothing) and for the chat ID.
9. `sudo deploy/updater/install.sh remove`: timer gone, bot still running on its selection.
10. Delete the VM (the token file goes with it).

Record results in `validation.md`.
