#!/usr/bin/env bash
# Install, upgrade or remove the OpenMedia automatic updater (feature 010).
# Run from a reviewed checkout of the canonical repository, as root:
#   sudo deploy/updater/install.sh install     # first install; asks for the operator chat ID
#   sudo deploy/updater/install.sh upgrade     # replace the updater and verifier, keep config/state
#   sudo deploy/updater/install.sh remove      # pause, then delete the updater; the bot keeps running
# The bot token is never read, printed or copied here; the updater reads the 008 token file.
set -euo pipefail
umask 077

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../.." && pwd)
dest=/opt/openmedia/updater
state=/var/lib/openmedia-updater
units=/etc/systemd/system
wrapper=/usr/local/sbin/openmedia-updater

if [[ $EUID -ne 0 ]]; then
  echo 'Run with sudo.' >&2
  exit 2
fi

copy_files() {
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
    echo 'Host Python 3.11 or newer is required.' >&2
    exit 2
  }
  test -f /opt/openmedia/deploy.env && test -f /opt/openmedia/compose.yaml || {
    echo 'Install the feature 008 deployment in /opt/openmedia first.' >&2
    exit 2
  }
  install -d --mode=0755 --owner=root --group=root "$dest" "$dest/verifier" "$dest/tools"
  rm -rf "$dest/openmedia_updater"
  install -d --mode=0755 --owner=root --group=root "$dest/openmedia_updater"
  install --mode=0644 --owner=root --group=root "$here"/openmedia_updater/*.py "$dest/openmedia_updater/"
  install --mode=0644 --owner=root --group=root "$here/run.py" "$dest/run.py"
  install --mode=0644 --owner=root --group=root "$repo/scripts/release/validate_release.py" "$dest/verifier/"
  install --mode=0644 --owner=root --group=root "$repo/release/verification-policy.json" "$dest/verifier/"
  python3 -I "$repo/scripts/release/install_tools.py" --output "$dest/tools" gh
  chown root:root "$dest/tools/gh"
  chmod 0755 "$dest/tools/gh"
  install -d --mode=0700 --owner=root --group=root "$state" "$state/home"
  install --mode=0644 --owner=root --group=root "$here/openmedia-updater.service" "$units/"
  install --mode=0644 --owner=root --group=root "$here/openmedia-updater.timer" "$units/"
  printf '#!/bin/sh\nexec /usr/bin/python3 -I %s/run.py "$@"\n' "$dest" > "$wrapper.tmp"
  chmod 0755 "$wrapper.tmp"
  mv "$wrapper.tmp" "$wrapper"
  systemctl daemon-reload
}

write_config() {
  if [[ -f $dest/config.json ]]; then
    return
  fi
  local chat
  read -r -p 'Operator Telegram chat ID (numeric; start a chat with the bot first): ' chat
  if [[ ! $chat =~ ^-?[0-9]{1,20}$ ]]; then
    echo 'The chat ID must be a number.' >&2
    exit 2
  fi
  printf '{"chat_id": %s, "deploy_dir": "/opt/openmedia"}\n' "$chat" > "$dest/config.json.tmp"
  chown root:root "$dest/config.json.tmp"
  chmod 0600 "$dest/config.json.tmp"
  mv "$dest/config.json.tmp" "$dest/config.json"
}

case "${1:-}" in
  install|upgrade)
    if systemctl is-enabled --quiet openmedia-updater.timer 2>/dev/null; then
      "$wrapper" pause --wait 900
      systemctl disable --now openmedia-updater.timer
    fi
    copy_files
    write_config
    # Checks the deployment, adopts the running verified release, clears earlier rejections
    # (this verifier may accept what an older one could not) and sends the test message.
    "$wrapper" install-check
    systemctl enable --now openmedia-updater.timer
    echo 'Automatic updates are on. Status: sudo openmedia-updater status'
    ;;
  remove)
    if [[ -x $wrapper ]]; then
      "$wrapper" pause --wait 900
    fi
    systemctl disable --now openmedia-updater.timer 2>/dev/null || true
    rm -f "$units/openmedia-updater.service" "$units/openmedia-updater.timer" "$wrapper"
    systemctl daemon-reload
    rm -rf "$dest" "$state"
    echo 'Updater removed. The bot and its saved selection are unchanged.'
    ;;
  *)
    echo "Usage: sudo $0 install|upgrade|remove" >&2
    exit 2
    ;;
esac
