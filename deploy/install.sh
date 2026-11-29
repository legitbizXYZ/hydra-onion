#!/usr/bin/env bash
# Install hydra-onion: systemd unit, Tor hidden services for every key
# directory in ~/onion-keys-hydra (override with HYDRA_ONION_KEYS).
#
#   sudo ./deploy/install.sh
#
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "run this with sudo: sudo ./deploy/install.sh" >&2
  exit 1
fi

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SUDO_USER:-cam}"
RUN_GROUP="$(id -gn "$RUN_USER")"
USER_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
KEYS_DIR="${HYDRA_ONION_KEYS:-$USER_HOME/onion-keys-hydra}"
PORT="${HYDRA_ONION_PORT:-8030}"
TORRC="${HYDRA_ONION_TORRC:-/etc/tor/torrc}"
CONF_DIR="$USER_HOME/.config/hydra-onion"
DATA_DIR="$USER_HOME/.local/share/hydra-onion"
MANIFEST="$CONF_DIR/onions.json"
UNIT=/etc/systemd/system/hydra-onion.service
if [ -z "${HYDRA_GUI_DIR:-}" ]; then
  if [ -f "$APP_DIR/hydra-gui/app.py" ]; then
    HYDRA_GUI_DIR="$APP_DIR/hydra-gui"
  else
    HYDRA_GUI_DIR="$USER_HOME/security/hydra-gui"
  fi
fi
SOCKS=127.0.0.1:9050
TOR_OWNER="$(id -u tor 2>/dev/null || true)"

say() { printf '\n== %s\n' "$*"; }
fail() { echo "error: $*" >&2; exit 1; }

[ -n "$TOR_OWNER" ] || fail "the tor user does not exist (install tor first)"
[ -f "$TORRC" ] || fail "$TORRC not found"
[ -f "$APP_DIR/server.py" ] || fail "server.py missing in $APP_DIR"
[ -f "$HYDRA_GUI_DIR/app.py" ] || fail "hydra-gui not found at $HYDRA_GUI_DIR"
command -v python3 >/dev/null || fail "python3 missing"
command -v tor >/dev/null || fail "tor missing"
command -v curl >/dev/null || fail "curl missing"

mapfile -t KEY_DIRS < <(find "$KEYS_DIR" -mindepth 1 -maxdepth 1 -type d -name '*.onion' 2>/dev/null | sort)
[ "${#KEY_DIRS[@]}" -gt 0 ] || fail "no .onion key directories in $KEYS_DIR"
for dir in "${KEY_DIRS[@]}"; do
  [ -s "$dir/hs_ed25519_secret_key" ] || fail "$dir has no hs_ed25519_secret_key"
done

if ss -ltn 2>/dev/null | grep -q ":$PORT "; then
  holder="$(ss -ltnp 2>/dev/null | grep ":$PORT " | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)"
  if [ -n "$holder" ] && tr '\0' ' ' < "/proc/$holder/cmdline" 2>/dev/null | grep -q 'server\.py'; then
    echo "  note: port $PORT is held by the running hydra-onion service (it will be restarted)"
  else
    fail "port $PORT is already in use by something else"
  fi
fi

say "user config ($RUN_USER)"
install -d -m 700 -o "$RUN_USER" -g "$RUN_GROUP" "$CONF_DIR"
install -d -m 700 -o "$RUN_USER" -g "$RUN_GROUP" "$CONF_DIR/client-auth"
install -d -m 700 -o "$RUN_USER" -g "$RUN_GROUP" "$DATA_DIR"

# token + session secret from older installs: no longer used by the server
rm -f "$CONF_DIR/token" "$CONF_DIR/secret"

say "hidden service keys"
TARGETS=()
HOST_NAMES=()
for dir in "${KEY_DIRS[@]}"; do
  name="$(basename "$dir")"
  base="${name%.onion}"
  target="/var/lib/tor/hydra_${base:0:16}"

  if [ -d "$target" ] && [ -s "$target/hostname" ]; then
    existing="$(tr -d '[:space:]' < "$target/hostname")"
    if [ "$existing" != "$name" ]; then
      stale="$target.stale.$(date +%Y%m%d%H%M%S)"
      echo "  moving $target aside (holds $existing)"
      mv "$target" "$stale"
    fi
  fi

  install -d -m 700 -o tor -g tor "$target"
  install -m 600 -o tor -g tor "$dir/hs_ed25519_secret_key" "$target/hs_ed25519_secret_key"
  if [ -f "$dir/hs_ed25519_public_key" ]; then
    install -m 644 -o tor -g tor "$dir/hs_ed25519_public_key" "$target/hs_ed25519_public_key"
  fi
  TARGETS+=("$target")
  HOST_NAMES+=("$name")
  echo "  $name -> $target"
done

say "tor configuration"
BLOCK="$(mktemp)"; TMP="$(mktemp)"
cleanup() { rm -f "$BLOCK" "$TMP"; }
trap cleanup EXIT
{
  echo "# BEGIN hydra-onion (managed block - edits between markers are overwritten)"
  for target in "${TARGETS[@]}"; do
    echo "HiddenServiceDir $target/"
    echo "HiddenServicePort 80 127.0.0.1:$PORT"
  done
  echo "# END hydra-onion"
} > "$BLOCK"

cp -a "$TORRC" "$TORRC.bak.hydra-onion.$(date +%Y%m%d%H%M%S)"
awk '
  /^# BEGIN hydra-onion/ { skip = 1 }
  !skip { print }
  /^# END hydra-onion/ { skip = 0 }
' "$TORRC" > "$TMP"
# make sure the previous last line is terminated before appending
if [ -s "$TMP" ] && [ "$(tail -c 1 "$TMP" | wc -l)" -eq 0 ]; then
  printf '\n' >> "$TMP"
fi
cat "$BLOCK" >> "$TMP"

if ! tor --verify-config -f "$TMP" >/dev/null 2>"$TMP.err"; then
  tail -20 "$TMP.err" >&2 || true
  rm -f "$TMP.err"
  fail "tor rejected the new configuration — $TORRC left untouched"
fi
rm -f "$TMP.err"
install -m 644 -o root -g root "$TMP" "$TORRC"
echo "  wrote managed block with ${#TARGETS[@]} hidden services -> 127.0.0.1:$PORT"

say "systemd unit"
sed -e "s|@APP_DIR@|$APP_DIR|g" \
    -e "s|@RUN_USER@|$RUN_USER|g" \
    -e "s|@PORT@|$PORT|g" \
    -e "s|@CONF_DIR@|$CONF_DIR|g" \
    -e "s|@DATA_DIR@|$DATA_DIR|g" \
    -e "s|@HYDRA_GUI_DIR@|$HYDRA_GUI_DIR|g" \
    "$APP_DIR/deploy/hydra-onion.service.in" > "$UNIT"
chmod 644 "$UNIT"
systemctl daemon-reload
systemctl enable hydra-onion >/dev/null 2>&1 || true
systemctl restart hydra-onion

for _ in $(seq 1 30); do
  if curl -fsS --max-time 2 "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done
if ! curl -fsS --max-time 3 "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then
  journalctl -u hydra-onion -n 20 --no-pager >&2 || true
  fail "hydra-onion did not come up on 127.0.0.1:$PORT"
fi
echo "  hydra-onion.service is healthy on 127.0.0.1:$PORT"

say "reloading tor"
systemctl enable tor >/dev/null 2>&1 || true
if systemctl is-active --quiet tor; then
  systemctl reload tor 2>/dev/null || systemctl restart tor
else
  systemctl start tor
fi

for _ in $(seq 1 20); do
  ready=1
  for target in "${TARGETS[@]}"; do
    [ -s "$target/hostname" ] || ready=0
  done
  [ "$ready" -eq 1 ] && break
  sleep 0.5
done
for target in "${TARGETS[@]}"; do
  [ -s "$target/hostname" ] || { echo "  restarting tor to pick up the new services"; systemctl restart tor; break; }
done
for _ in $(seq 1 30); do
  ready=1
  for target in "${TARGETS[@]}"; do
    [ -s "$target/hostname" ] || ready=0
  done
  [ "$ready" -eq 1 ] && break
  sleep 1
done
for target in "${TARGETS[@]}"; do
  [ -s "$target/hostname" ] || fail "tor did not create $target/hostname — check: journalctl -u tor"
done

say "writing manifest"
INSTALL_TMP="$(mktemp)"
{
  printf '[\n'
  first=1
  for i in "${!TARGETS[@]}"; do
    host="$(tr -d '[:space:]' < "${TARGETS[$i]}/hostname")"
    if [ "$first" -eq 0 ]; then printf ',\n'; fi
    printf '  {"hostname": "%s", "dir": "%s", "port": %s}' "$host" "${TARGETS[$i]}" "$PORT"
    first=0
  done
  printf '\n]\n'
} > "$INSTALL_TMP"
install -m 600 -o "$RUN_USER" -g "$RUN_GROUP" "$INSTALL_TMP" "$MANIFEST"
rm -f "$INSTALL_TMP"

say "onion addresses"
for i in "${!TARGETS[@]}"; do
  host="$(tr -d '[:space:]' < "${TARGETS[$i]}/hostname")"
  printf '  %s\n' "$host"
done

say "reachability check (via tor SOCKS $SOCKS)"
AUTH_ON=0
for target in "${TARGETS[@]}"; do
  if ls "$target"/authorized_clients/*.auth >/dev/null 2>&1; then
    AUTH_ON=1
  fi
done
if [ "$AUTH_ON" -eq 1 ]; then
  echo "  client authorization is enabled — anonymous check skipped"
  echo "  (the onions resolve only with the keys in ~/.config/hydra-onion/client-auth)"
elif ss -ltn 2>/dev/null | grep -q "127.0.0.1:9050"; then
  for target in "${TARGETS[@]}"; do
    host="$(tr -d '[:space:]' < "$target/hostname")"
    code=""
    for attempt in 1 2 3; do
      code="$(curl -s --max-time 45 --socks5-hostname "$SOCKS" -o /dev/null -w '%{http_code}' "http://$host/" || true)"
      [ "$code" = "200" ] && break
      sleep 4
    done
    printf '  %s  console=%s\n' "$host" "${code:-fail}"
  done
else
  echo "  no SocksPort on 127.0.0.1:9050 — skipped"
fi

say "done"
cat <<EOF
  console   http://127.0.0.1:$PORT  (only Tor should reach this)
  unit      systemctl status hydra-onion
  logs      journalctl -u hydra-onion -f
  manifest  $MANIFEST

  client authorization (the only gate — keep it on):
      sudo python3 deploy/client-auth.py status
      sudo python3 deploy/client-auth.py enable

  disable / roll back:
      sudo python3 deploy/client-auth.py disable
      sudo ./deploy/uninstall.sh
EOF
