#!/usr/bin/env bash
# Run hydra-onion locally (no Tor). Useful for testing on 127.0.0.1.
set -euo pipefail
cd "$(dirname "$0")"

python3 manage.py init >/dev/null

exec python3 server.py
