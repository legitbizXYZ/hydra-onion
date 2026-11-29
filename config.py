"""Shared paths for hydra-onion."""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
CONF_DIR = Path(
    os.environ.get("HYDRA_ONION_CONF", Path.home() / ".config" / "hydra-onion")
).expanduser()
CLIENT_AUTH_DIR = CONF_DIR / "client-auth"
PGP_FILE = Path(
    os.environ.get("HYDRA_ONION_PGP_FILE", str(APP_DIR / "pgp.asc"))
).expanduser()
PGP_FPR_FILE = Path(
    os.environ.get("HYDRA_ONION_PGP_FPR_FILE", str(PGP_FILE.with_suffix(".fpr")))
).expanduser()
DATA_DIR = Path(
    os.environ.get("HYDRA_GUI_DATA", Path.home() / ".local" / "share" / "hydra-onion")
).expanduser()


def _default_gui_dir() -> Path:
    bundled = APP_DIR / "hydra-gui"
    if (bundled / "app.py").is_file():
        return bundled
    return Path.home() / "security" / "hydra-gui"


HYDRA_GUI_DIR = Path(os.environ.get("HYDRA_GUI_DIR") or _default_gui_dir()).expanduser()


def ensure_dirs() -> None:
    for path in (CONF_DIR, DATA_DIR):
        path.mkdir(parents=True, exist_ok=True)
        try:
            path.chmod(0o700)
        except OSError:
            pass
