# Contract: Server binary build and pin (amends 008 release)

## Workflow `.github/workflows/telegram-bot-api.yml`

- Triggers: `workflow_dispatch`; `push` to `main` or `011-local-bot-api-server` when the workflow
  file changes.
- Jobs: `build` (matrix amd64 `ubuntu-24.04`, arm64 `ubuntu-24.04-arm`) then `publish`.
- Build: inside `${PYTHON_IMAGE}` (the same digest as `Dockerfile`), `apt-get install
  --no-install-recommends make git zlib1g-dev libssl-dev gperf cmake g++`, fetch
  `tdlib/telegram-bot-api` at `5df614c91dab8662cfbb24a501ec89949fdcfebb` and `tdlib/td` at
  `f10611ee1f03f91ddae8185483a1ccfd3d664668` as codeload tarballs with pinned sha256, unpack td
  into `td/`, `cmake -DCMAKE_BUILD_TYPE=Release` and build `-j4`. Check `--version` prints
  `Bot API 10.5`. Output: `/telegram-bot-api` (unstripped).
- Publish: `FROM scratch` + the binary at `/telegram-bot-api`, pushed per arch and joined into an
  index `ghcr.io/hman-pro/openmedia-telegram-bot-api:10.5-5df614c`; build-provenance attestation
  on the index digest (`actions/attest`, reviewed pin). Job-scoped permissions: `contents: read`,
  `packages: write`, `id-token: write`, `attestations: write`. Only reviewed action pins.
- The workflow prints the index digest and both per-arch binary sha256 values in its summary.

## Pins

- `Dockerfile`: `ARG TELEGRAM_BOT_API_IMAGE=ghcr.io/hman-pro/openmedia-telegram-bot-api:10.5-5df614c@sha256:<index>`;
  `FROM ${TELEGRAM_BOT_API_IMAGE} AS telegram-bot-api`;
  `COPY --from=telegram-bot-api /telegram-bot-api /usr/local/bin/telegram-bot-api`; the runtime
  `RUN` check adds `telegram-bot-api --version`.
- `publish.audit_pins`: four `ARG (PYTHON|UV|DENO|TELEGRAM_BOT_API)_IMAGE=…@sha256:<64 hex>`
  lines.
- `release/source-policy.json`: component `telegram-bot-api` (research R3), its
  `binary_checksums` equal the two binaries' sha256 (a controlled test checks the policy entry,
  the collector mapping and the Dockerfile ARG agree).

## Release guarantees kept

The `sources` job resolves the new component; the sources release carries both tarballs and the
workflow file; runtime notices include BSL-1.0 and SQLCipher's BSD-3-Clause; the pre-tag
source-policy check passes.
