"""Tests for hydra-onion security headers, read-only mode, and PGP endpoint."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, readonly: bool = False):
    monkeypatch.setenv("HYDRA_ONION_CONF", str(tmp_path / "conf"))
    monkeypatch.setenv("HYDRA_GUI_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("HYDRA_ONION_READONLY", "1" if readonly else "0")

    pgp_file = tmp_path / "pgp.asc"
    fpr_file = tmp_path / "pgp.fpr"
    pgp_file.write_text("-----BEGIN PGP PUBLIC KEY BLOCK-----\nTEST\n-----END PGP PUBLIC KEY BLOCK-----\n")
    fpr_file.write_text("0000 1111 2222 3333 4444  5555 6666 7777 8888 9999\n")
    monkeypatch.setenv("HYDRA_ONION_PGP_FILE", str(pgp_file))
    monkeypatch.setenv("HYDRA_ONION_PGP_FPR_FILE", str(fpr_file))

    for mod in ("server", "config", "hydra_gui_app"):
        sys.modules.pop(mod, None)

    return importlib.import_module("server")


def test_security_headers_and_pgp(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    srv = _load_server(monkeypatch, tmp_path, readonly=False)
    client = srv.app.test_client()

    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["Referrer-Policy"] == "no-referrer"
    assert "script-src 'self'" in resp.headers["Content-Security-Policy"]
    assert "no-store" in resp.headers["Cache-Control"]

    pgp_resp = client.get("/pgp.txt")
    assert pgp_resp.status_code == 200
    assert "BEGIN PGP PUBLIC KEY BLOCK" in pgp_resp.get_data(as_text=True)


def test_readonly_blocks_job_mutations(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    srv = _load_server(monkeypatch, tmp_path, readonly=True)
    client = srv.app.test_client()

    resp = client.post("/api/jobs", json={})
    assert resp.status_code == 403
    assert resp.get_json()["error"] == "read-only mode"
