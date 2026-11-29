#!/usr/bin/env bash
# Remove hydra-onion: service, torrc block, optionally keys/data.
#   sudo ./deploy/uninstall.sh            keep keys, data, token
#   sudo ./deploy/uninstall.sh --purge    also remove /var/lib/tor/hydra_* and user data
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "run with sudo" >&2
  exit 1
fi

TORRC="${HYDRA_ONION_TORRC:-/etc/tor/torrc}"
RUN_USER="${SUDO_USER:-cam}"
USER_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1

echo "== stopping hydra-onion"
systemctl disable --now hydra-onion 2>/dev/null || true
rm -f /etc/systemd/system/hydra-onion.service
systemctl daemon-reload

echo "== removing torrc block"
if grep -q '^# BEGIN hydra-onion' "$TORRC"; then
  cp -a "$TORRC" "$TORRC.bak.hydra-onion-removed.$(date +%Y%m%d%H%M%S)"
  tmp="$(mktemp)"
  awk '
    /^# BEGIN hydra-onion/ { skip = 1 }
    !skip { print }
    /^# END hydra-onion/ { skip = 0 }
  ' "$TORRC" > "$tmp"
  if tor --verify-config -f "$tmp" >/dev/null 2>&1; then
    install -m 644 -o root -g root "$tmp" "$TORRC"
  else
    echo "tor rejected the edited config — torrc left untouched" >&2
    rm -f "$tmp"
    exit 1
  fi
  rm -f "$tmp"
  systemctl reload tor 2>/dev/null || systemctl restart tor
fi

if [ "$PURGE" -eq 1 ]; then
  echo "== purging hidden service dirs and user data"
  for dir in /var/lib/tor/hydra_*; do
    [ -d "$dir" ] || continue
    echo "  $dir"
    rm -rf "$dir"
  done
  rm -rf "$USER_HOME/.local/share/hydra-onion"
  rm -rf "$USER_HOME/.config/hydra-onion"
fi

echo "done"
