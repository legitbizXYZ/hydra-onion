#!/usr/bin/env bash
# Start the hydra gui on localhost.
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v hydra >/dev/null 2>&1; then
  echo "error: hydra not found in PATH (install thc-hydra first)" >&2
  exit 1
fi

if ! python3 -c "import flask" >/dev/null 2>&1; then
  echo "error: flask is not installed (pip install flask)" >&2
  exit 1
fi

HOST="${HYDRA_GUI_HOST:-127.0.0.1}"
PORT="${HYDRA_GUI_PORT:-8080}"
URL="http://${HOST}:${PORT}"

open_browser=1
for arg in "$@"; do
  case "$arg" in
    --no-open) open_browser=0 ;;
    --help|-h)
      echo "usage: ./run.sh [--no-open]"
      echo
      echo "environment: HYDRA_GUI_HOST (default 127.0.0.1), HYDRA_GUI_PORT (default 8080),"
      echo "             HYDRA_GUI_DATA (default ~/.local/share/hydra-gui)"
      exit 0
      ;;
  esac
done

if [ "$open_browser" = "1" ]; then
  ( sleep 1
    if command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1 || true
    elif command -v open >/dev/null 2>&1; then open "$URL" >/dev/null 2>&1 || true
    fi ) &
fi

exec python3 app.py
