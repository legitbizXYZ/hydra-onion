#!/usr/bin/env python3
"""hydra-onion — a hydra console published as a Tor onion service.

The console itself is unauthenticated; Tor v3 client authorization is the
gate. Every onion runs with authorized_clients, so the service does not
resolve at all for a Tor client without the operator's x25519 key (see
deploy/client-auth.py).

On top of the console this adds:
  * hardened response headers
  * an optional read-only mode (HYDRA_ONION_READONLY=1)
  * the operator PGP key at /pgp.txt, linked from the console header

Runs on 127.0.0.1 only; Tor hidden services forward to it.
"""

from __future__ import annotations

import importlib.util
import os
import sys

from flask import Flask, Response, jsonify, request

from config import (
    CONF_DIR,
    DATA_DIR,
    HYDRA_GUI_DIR,
    PGP_FILE,
    PGP_FPR_FILE,
    ensure_dirs,
)

HOST = os.environ.get("HYDRA_ONION_HOST", "127.0.0.1")
PORT = int(os.environ.get("HYDRA_ONION_PORT", "8030"))

READONLY = os.environ.get("HYDRA_ONION_READONLY", "").strip().lower() in {"1", "true", "on", "yes"}

CSP = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'"
)


# --------------------------------------------------------------------------- #
# load the local hydra gui
# --------------------------------------------------------------------------- #

os.environ.setdefault("HYDRA_GUI_DATA", str(DATA_DIR))
os.environ.setdefault("HYDRA_GUI_PORT", str(PORT))
os.environ.setdefault("HYDRA_GUI_HOST", "127.0.0.1")
DATA_DIR.mkdir(parents=True, exist_ok=True)

_spec = importlib.util.spec_from_file_location("hydra_gui_app", HYDRA_GUI_DIR / "app.py")
if _spec is None or _spec.loader is None:
    raise SystemExit(f"cannot load hydra-gui from {HYDRA_GUI_DIR}")
_hydra_gui = importlib.util.module_from_spec(_spec)
sys.modules["hydra_gui_app"] = _hydra_gui
_spec.loader.exec_module(_hydra_gui)
_hydra_gui.load_state()

app: Flask = _hydra_gui.app
app.config.update(
    MAX_CONTENT_LENGTH=4 * 1024 * 1024,
)


def _read_file(path) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


# operator pgp key: served at /pgp.txt, linked from the console header
PGP_KEY = _read_file(PGP_FILE)
PGP_FINGERPRINT = _read_file(PGP_FPR_FILE)


# --------------------------------------------------------------------------- #
# request policy
# --------------------------------------------------------------------------- #


@app.before_request
def enforce_readonly():
    if READONLY and request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.path.startswith("/api/jobs"):
        return jsonify({"error": "read-only mode"}), 403
    return None


@app.after_request
def harden(response: Response) -> Response:
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    if response.mimetype == "text/html":
        response.headers["Cache-Control"] = "no-store"
    if (
        request.path == "/"
        and response.status_code == 200
        and response.mimetype == "text/html"
    ):
        response.direct_passthrough = False
        html = response.get_data(as_text=True)
        marker = '<div class="top-meta">'
        if marker in html and PGP_FINGERPRINT:
            pill = (
                '<a class="pill" href="/pgp.txt" '
                f'title="Operator PGP key: {PGP_FINGERPRINT}">pgp</a>'
            )
            html = html.replace(marker, marker + pill, 1)
        if "</head>" in html:
            html = html.replace(
                "</head>",
                '<link rel="icon" type="image/svg+xml" href="/favicon.svg">\n</head>',
                1,
            )
        response.set_data(html)
    return response


# --------------------------------------------------------------------------- #
# routes
# --------------------------------------------------------------------------- #


@app.get("/favicon.svg")
@app.get("/favicon.ico")
def favicon():
    icon = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" fill="#141412"/>'
        '<g fill="none" stroke="#d7d3cb" stroke-width="1.6" stroke-linecap="round">'
        '<path d="M16 27v-8"/><path d="M16 19c0-4-3-5-4.7-7.6"/>'
        '<path d="M16 19c0-4 3-5 4.7-7.6"/><path d="M16 19V8.5"/>'
        '<g fill="#d7d3cb" stroke="none">'
        '<circle cx="10.6" cy="9.4" r="1.9"/><circle cx="21.4" cy="9.4" r="1.9"/>'
        '<circle cx="16" cy="7" r="1.9"/></g></g></svg>'
    )
    return Response(icon, mimetype="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/healthz")
def healthz():
    return Response("ok\n", mimetype="text/plain")


@app.get("/pgp.txt")
def pgp_key():
    if not PGP_KEY:
        return Response("no pgp key published\n", status=404, mimetype="text/plain")
    return Response(
        PGP_KEY + "\n",
        mimetype="text/plain",
        headers={"Cache-Control": "public, max-age=3600"},
    )


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #


def main() -> None:
    ensure_dirs()
    print(f"hydra-onion   -> http://{HOST}:{PORT}  (Tor forwards here)")
    print(f"config        -> {CONF_DIR}")
    print(f"data          -> {DATA_DIR}")
    print(f"hydra-gui     -> {HYDRA_GUI_DIR}")
    print("gate          -> tor v3 client auth (deploy/client-auth.py status)")
    if READONLY:
        print("mode          -> read-only: job mutations blocked")
    app.run(host=HOST, port=PORT, threaded=True, use_reloader=False, debug=False)


if __name__ == "__main__":
    main()
