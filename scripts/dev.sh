#!/usr/bin/env bash
# Run the bot on a development machine: preflight, sync, check config, start.
#
# The bot token comes from the OS keyring, never from a file. Store it once:
#   macOS:  security add-generic-password -s openmedia-bot-test-token -a "$USER" -w
#   Linux:  secret-tool store --label="OpenMedia test bot" service openmedia-bot-test-token
# An already-exported TELEGRAM_BOT_TOKEN takes precedence over the keyring.
# Local Bot API server mode (files up to 512 MB) turns on when `telegram-bot-api` is on PATH and the
# macOS keyring holds the Telegram application credentials; otherwise delivery stays hosted:
#   security add-generic-password -s openmedia-api-id -a "$USER" -w
#   security add-generic-password -s openmedia-api-hash -a "$USER" -w
# Non-secret settings are read from .env when it exists. Extra arguments are passed to the bot.
set -euo pipefail
cd "$(dirname "$0")/.."

keyring_service=openmedia-bot-test-token

for bin in uv ffmpeg ffprobe deno; do
  command -v "$bin" >/dev/null || { echo "dev.sh: missing on PATH: $bin" >&2; exit 1; }
done

env_args=()
if [[ -f .env ]]; then
  if grep -Eq '^[[:space:]]*(export[[:space:]]+)?TELEGRAM_BOT_TOKEN=[^[:space:]#]' .env; then
    echo "dev.sh: .env holds a TELEGRAM_BOT_TOKEN value; keep the token in the keyring instead" >&2
    exit 1
  fi
  env_args=(--env-file .env)
fi

if [[ -z "${TELEGRAM_BOT_TOKEN:-}" ]]; then
  case "$(uname -s)" in
    Darwin) TELEGRAM_BOT_TOKEN=$(security find-generic-password -s "$keyring_service" -w) ;;
    Linux)  TELEGRAM_BOT_TOKEN=$(secret-tool lookup service "$keyring_service") ;;
    *)      echo "dev.sh: no keyring support on $(uname -s); export TELEGRAM_BOT_TOKEN" >&2; exit 1 ;;
  esac || { echo "dev.sh: no keyring entry for $keyring_service" >&2; exit 1; }
fi
export TELEGRAM_BOT_TOKEN

# Local mode: the bot reads api_id/api_hash from files, so write them to a private temporary
# directory that is removed on exit. Values only travel through redirections, never argv.
if [[ "$(uname -s)" == Darwin ]] && command -v telegram-bot-api >/dev/null \
   && api_id=$(security find-generic-password -s openmedia-api-id -w 2>/dev/null) \
   && api_hash=$(security find-generic-password -s openmedia-api-hash -w 2>/dev/null); then
  api_dir=$(mktemp -d)
  trap 'rm -rf -- "$api_dir"' EXIT
  chmod 0700 "$api_dir"
  (umask 077; printf '%s' "$api_id" >"$api_dir/api_id"; printf '%s' "$api_hash" >"$api_dir/api_hash")
  unset api_id api_hash
  export OPENMEDIA_TELEGRAM_API_DIR="$api_dir"
  # The default /var/lib/openmedia/work is not writable on a development machine: use a private
  # (mktemp makes it 0700) per-run directory, removed by the same trap.
  local_work_dir=$(mktemp -d "${TMPDIR:-/tmp}/openmedia-local.XXXXXX")
  trap 'rm -rf -- "$api_dir" "$local_work_dir"' EXIT
  export OPENMEDIA_LOCAL_WORK_DIR="$local_work_dir"
fi

# macOS /tmp is a symlink, and the bot refuses a symlinked workspace. Exported values win over
# .env in `uv run`, so only fill the default when .env does not set it either.
if [[ "$(uname -s)" == Darwin ]] && ! grep -Eqs '^[[:space:]]*(export[[:space:]]+)?OPENMEDIA_WORK_DIR=' .env; then
  export OPENMEDIA_WORK_DIR="${OPENMEDIA_WORK_DIR:-/private/tmp/openmedia}"
fi

uv sync --locked --group dev
uv run --locked ${env_args[@]+"${env_args[@]}"} python -m openmedia --check-config
# Not `exec`: the EXIT trap must run to remove the credential directory.
uv run --locked ${env_args[@]+"${env_args[@]}"} python -m openmedia "$@"
