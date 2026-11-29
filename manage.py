#!/usr/bin/env python3
"""hydra-onion admin helpers.

  ./manage.py init     create config + data dirs
  ./manage.py urls     print the .onion addresses from the install manifest
  ./manage.py status   service, port, health and onion summary
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

from config import (
    CLIENT_AUTH_DIR,
    CONF_DIR,
    DATA_DIR,
    ensure_dirs,
)

MANIFEST = CONF_DIR / "onions.json"
PORT = int(os.environ.get("HYDRA_ONION_PORT", "8030"))


def cmd_init() -> int:
    ensure_dirs()
    print(f"config: {CONF_DIR}")
    print(f"data:   {DATA_DIR}")
    print(f"client auth dir: {CLIENT_AUTH_DIR}")
    return 0


def cmd_urls() -> int:
    if not MANIFEST.is_file():
        print("no manifest yet — run the installer first", file=sys.stderr)
        return 1
    try:
        entries = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except ValueError:
        print("manifest is unreadable", file=sys.stderr)
        return 1
    for entry in entries:
        print(entry.get("hostname", "?"))
    return 0


def _systemctl_state() -> str:
    try:
        out = subprocess.run(
            ["systemctl", "is-active", "hydra-onion"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        return out.stdout.strip() or out.stderr.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def cmd_status() -> int:
    print(f"service : {_systemctl_state()}")
    print(f"local   : http://127.0.0.1:{PORT}")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/healthz", timeout=4) as resp:
            print(f"health  : {resp.status} {resp.read().decode().strip()}")
    except (urllib.error.URLError, OSError) as exc:
        print(f"health  : unreachable ({exc})")
    print(f"data    : {DATA_DIR}")
    if MANIFEST.is_file():
        try:
            entries = json.loads(MANIFEST.read_text(encoding="utf-8"))
        except ValueError:
            entries = []
        print("onions  :")
        for entry in entries:
            print(f"  http://{entry.get('hostname')}/  ({entry.get('dir')})")
    else:
        print("onions  : no manifest (not installed yet)")
    return 0


def main() -> int:
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    if command == "init":
        return cmd_init()
    if command == "urls":
        return cmd_urls()
    if command == "status":
        return cmd_status()
    print(__doc__ or "", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
