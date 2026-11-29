#!/usr/bin/env python3
"""Hydra GUI - a local web front-end for thc-hydra.

Serves a single-page app on 127.0.0.1 and shells out to the local `hydra`
binary (never through a shell). Jobs, live output and found credentials are
kept in ~/.local/share/hydra-gui.
"""

from __future__ import annotations

import atexit
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.parse
import uuid
from html import escape as he
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
BUNDLED_WORDLISTS_DIR = BASE_DIR / "wordlists"
DATA_DIR = Path(os.environ.get("HYDRA_GUI_DATA", Path.home() / ".local" / "share" / "hydra-gui")).expanduser()
JOBS_DIR = DATA_DIR / "jobs"
STATE_FILE = DATA_DIR / "jobs.json"
HYDRA_BIN = shutil.which("hydra") or "/usr/sbin/hydra"
BIND_HOST = os.environ.get("HYDRA_GUI_HOST", "127.0.0.1")
BIND_PORT = int(os.environ.get("HYDRA_GUI_PORT", "8080"))
MAX_LINES = 20000

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07")
FOUND_RE = re.compile(
    r"^\[(?P<port>\d+)\]\[(?P<service>[^\]]+)\]\s+host:\s*(?P<host>\S+)"
    r"(?:\s+misc:\s*(?P<misc>\S+))?\s+login:\s*(?P<login>\S+)\s+password:\s*(?P<password>.*)$"
)
STATUS_RE = re.compile(
    r"([\d.]+)\s+tries/min,\s+(\d+)\s+tries in\s+([\d:]+)h,\s+(\d+)\s+to do in\s+([\d:\-]+)h,\s+(\d+)\s+active"
)
DATA_RE = re.compile(r"(\d+)\s+login tries")
TARGET_RE = re.compile(r"^[a-z][a-z0-9+._-]*://\S+$", re.I)

SERVICES = [
    {"name": "ssh", "port": 22},
    {"name": "ftp", "port": 21},
    {"name": "ftps", "port": 990},
    {"name": "telnet", "port": 23},
    {"name": "smtp", "port": 25},
    {"name": "smtps", "port": 465},
    {"name": "pop3", "port": 110},
    {"name": "pop3s", "port": 995},
    {"name": "imap", "port": 143},
    {"name": "imaps", "port": 993},
    {"name": "http-get", "port": 80},
    {"name": "https-get", "port": 443},
    {"name": "http-head", "port": 80},
    {"name": "https-head", "port": 443},
    {"name": "http-post-form", "port": 80},
    {"name": "https-post-form", "port": 443},
    {"name": "rdp", "port": 3389},
    {"name": "vnc", "port": 5900},
    {"name": "mysql", "port": 3306},
    {"name": "mssql", "port": 1433},
    {"name": "postgres", "port": 5432},
    {"name": "mongodb", "port": 27017},
    {"name": "redis", "port": 6379},
    {"name": "smb", "port": 445},
    {"name": "snmp", "port": 161},
    {"name": "ldap2", "port": 389},
    {"name": "ldaps", "port": 636},
    {"name": "socks5", "port": 1080},
    {"name": "svn", "port": 3690},
    {"name": "irc", "port": 6667},
    {"name": "xmpp", "port": 5222},
    {"name": "sip", "port": 5060},
    {"name": "teamspeak", "port": 10011},
    {"name": "radmin2", "port": 4899},
    {"name": "memcached", "port": 11211},
    {"name": "adb", "port": 5555},
    {"name": "sshkey", "port": 22},
]

FILE_ROOTS = [
    BUNDLED_WORDLISTS_DIR,
    Path.home().resolve(),
    Path("/tmp"),
    Path("/usr/share/wordlists"),
    Path("/opt/homebrew/share/wordlists"),
    Path("/usr/local/share/wordlists"),
]


class SpecError(ValueError):
    """Invalid attack configuration."""


# --------------------------------------------------------------------------- #
# Attack command construction
# --------------------------------------------------------------------------- #


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


def _as_int(value, default=None, field="value", low=None, high=None):
    if value in (None, "", []):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise SpecError(f"{field} must be a number")
    if low is not None and number < low:
        raise SpecError(f"{field} must be at least {low}")
    if high is not None and number > high:
        raise SpecError(f"{field} must be at most {high}")
    return number


def _file_arg(value, field: str) -> str:
    if not value or not str(value).strip():
        raise SpecError(f"{field} is required")
    path = Path(str(value).strip()).expanduser()
    if not path.is_file():
        raise SpecError(f"{field}: file not found ({path})")
    return str(path.resolve())


def _host_arg(value) -> str:
    host = str(value or "").strip()
    if not host:
        raise SpecError("target host is required")
    if any(ch.isspace() for ch in host) or "\x00" in host:
        raise SpecError("target host cannot contain spaces")
    if host.startswith("-"):
        raise SpecError("target host cannot start with '-'")
    return host


def build_attack(spec: dict) -> dict:
    """Turn a JSON spec into a hydra argv list. This is the single source of
    truth used by both the live preview and the actual run."""
    service = str(spec.get("service") or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9+._-]*", service):
        raise SpecError("choose a service")

    argv = [HYDRA_BIN]
    use_targets = _as_bool(spec.get("use_targets_file"))
    targets_file = None
    host = ""

    if use_targets:
        targets_file = _file_arg(spec.get("targets_file"), "targets file")
        argv += ["-M", targets_file]
        target = f"{service}:// (targets file)"
    else:
        host = _host_arg(spec.get("host"))
        target = f"{service}://{host}"

    login_mode = spec.get("login_mode") or "single"
    if login_mode == "single":
        login = str(spec.get("login") or "").strip()
        if login:
            argv += ["-l", login]
    elif login_mode == "file":
        argv += ["-L", _file_arg(spec.get("login_file"), "username list")]
    elif login_mode != "none":
        raise SpecError("unknown login mode")

    pass_mode = spec.get("pass_mode") or "single"
    if pass_mode == "single":
        password = str(spec.get("password") or "")
        if password:
            argv += ["-p", password]
    elif pass_mode == "file":
        argv += ["-P", _file_arg(spec.get("password_file"), "password list")]
    elif pass_mode == "combo":
        argv += ["-C", _file_arg(spec.get("combo_file"), "login:pass file")]
    elif pass_mode == "brute":
        low = _as_int(spec.get("brute_min"), 1, "minimum length", 1, 64)
        high = _as_int(spec.get("brute_max"), 4, "maximum length", 1, 64)
        if low > high:
            raise SpecError("minimum length cannot exceed maximum length")
        preset = str(spec.get("brute_charset") or "aA1")
        custom = str(spec.get("brute_custom") or "")
        charset = (preset if preset != "custom" else "") + custom
        if not charset:
            raise SpecError("brute-force charset is empty")
        argv += ["-x", f"{low}:{high}:{charset}"]
    else:
        raise SpecError("unknown password mode")

    extras = "".join(
        flag
        for flag, wanted in (
            ("n", _as_bool(spec.get("e_null"))),
            ("s", _as_bool(spec.get("e_same"))),
            ("r", _as_bool(spec.get("e_reverse"))),
        )
        if wanted
    )
    if extras:
        argv += ["-e", extras]

    if _as_bool(spec.get("exit_fast")):
        argv.append("-f")
    if _as_bool(spec.get("loop_users")):
        argv.append("-u")
    if _as_bool(spec.get("ssl")):
        argv.append("-S")
    if _as_bool(spec.get("verbose")):
        argv.append("-V")

    tasks = _as_int(spec.get("tasks"), None, "tasks", 1, 256)
    if tasks:
        argv += ["-t", str(tasks)]
    port = _as_int(spec.get("port"), None, "port", 1, 65535)
    if port:
        argv += ["-s", str(port)]
    timeout = _as_int(spec.get("timeout"), None, "timeout", 1, 3600)
    if timeout:
        argv += ["-w", str(timeout)]

    module_opts = str(spec.get("module_opts") or "").strip()
    if module_opts:
        argv += ["-m", module_opts]

    proxy = str(spec.get("proxy") or "").strip()
    env_extra = {}
    if proxy:
        if any(ch in proxy for ch in ("\n", "\r", "\x00")):
            raise SpecError("proxy cannot contain control characters")
        env_extra = {
            "HYDRA_PROXY": proxy,
            "HYDRA_PROXY_HTTP": proxy,
            "HYDRA_PROXY_CONNECT": proxy,
        }

    if not use_targets:
        argv.append(target)

    label = str(spec.get("label") or "").strip() or f"{service} · {host if not use_targets else 'targets file'}"
    display = [Path(HYDRA_BIN).name, *argv[1:]]
    return {
        "argv": argv,
        "command": shlex.join(display),
        "target": target,
        "label": label[:120],
        "proxy": proxy,
        "env": env_extra,
    }


# --------------------------------------------------------------------------- #
# Job handling
# --------------------------------------------------------------------------- #


class Job:
    def __init__(
        self,
        job_id: str,
        argv: list[str],
        command: str,
        target: str,
        label: str,
        workdir: Path,
        cwd: Path | None = None,
        env_extra: dict | None = None,
        saved: dict | None = None,
    ):
        self.id = job_id
        self.argv = argv
        self.command = command
        self.target = target
        self.label = label
        self.workdir = workdir
        self.cwd = cwd or workdir
        self.env_extra = env_extra or (saved or {}).get("env_extra") or {}
        self.log_path = workdir / "output.log"
        self.lock = threading.RLock()
        self.lines: list[str] = []
        self.found: list[dict] = []
        self.progress: dict = {}
        self.status = "queued"
        self.rc: int | None = None
        self.error: str | None = None
        self.created = time.time()
        self.started: float | None = None
        self.ended: float | None = None
        self.stop_requested = False
        self.proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._log_handle = None

        if saved:
            self.status = saved.get("status", "finished")
            if self.status in {"running", "queued"}:
                self.status = "interrupted"
            self.rc = saved.get("rc")
            self.error = saved.get("error")
            self.created = saved.get("created", self.created)
            self.started = saved.get("started")
            self.ended = saved.get("ended")
            self.found = saved.get("found", [])
            self.progress = saved.get("progress", {})
            if self.log_path.is_file():
                try:
                    text = self.log_path.read_text(errors="replace")
                    self.lines = text.splitlines()[-MAX_LINES:]
                except OSError:
                    self.lines = []

    # -- serialisation ---------------------------------------------------- #

    def save_state(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "target": self.target,
            "command": self.command,
            "argv": self.argv,
            "status": self.status,
            "rc": self.rc,
            "error": self.error,
            "created": self.created,
            "started": self.started,
            "ended": self.ended,
            "found": self.found,
            "progress": self.progress,
            "workdir": str(self.workdir),
            "cwd": str(self.cwd),
            "log_path": str(self.log_path),
            "env_extra": self.env_extra,
        }

    def snapshot(self, offset: int = 0) -> dict:
        with self.lock:
            offset = max(0, min(offset, len(self.lines)))
            data = self.save_state()
            data.update(
                {
                    "offset": len(self.lines),
                    "lines": self.lines[offset:],
                    "restorable": (self.cwd / "hydra.restore").is_file(),
                }
            )
            return data

    # -- lifecycle -------------------------------------------------------- #

    def start(self) -> None:
        with self.lock:
            self.status = "running"
            self.started = time.time()
            self.workdir.mkdir(parents=True, exist_ok=True)
            self._log_handle = self.log_path.open("a", encoding="utf-8", errors="replace")
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"hydra-{self.id}")
        self._thread.start()

    def _emit(self, raw: bytes | str) -> None:
        if isinstance(raw, bytes):
            text = raw.decode("utf-8", "replace")
        else:
            text = str(raw)
        text = ANSI_RE.sub("", text).rstrip()
        if not text.strip():
            return
        with self.lock:
            self.lines.append(text)
            if len(self.lines) > MAX_LINES:
                del self.lines[: len(self.lines) - MAX_LINES]
            if self._log_handle:
                try:
                    self._log_handle.write(text + "\n")
                    self._log_handle.flush()
                except (OSError, ValueError):
                    pass
            self._inspect(text)

    def _inspect(self, line: str) -> None:
        match = FOUND_RE.match(line)
        if match:
            entry = {
                "port": match.group("port"),
                "service": match.group("service"),
                "host": match.group("host"),
                "login": match.group("login"),
                "password": match.group("password").strip(),
            }
            misc = match.groupdict().get("misc")
            if misc:
                entry["misc"] = misc
            key = (entry["host"], entry["service"], entry["login"], entry["password"])
            if not any(
                (item["host"], item["service"], item["login"], item["password"]) == key
                for item in self.found
            ):
                self.found.append(entry)
            return
        status = STATUS_RE.search(line)
        if status:
            self.progress.update(
                {
                    "rate": float(status.group(1)),
                    "attempts": int(status.group(2)),
                    "elapsed": status.group(3),
                    "remaining": int(status.group(4)),
                    "eta": status.group(5),
                    "active": int(status.group(6)),
                }
            )
            return
        data = DATA_RE.search(line)
        if data:
            self.progress.setdefault("total", int(data.group(1)))

    def _run(self) -> None:
        env = dict(os.environ)
        env.setdefault("LANG", "C.UTF-8")
        if self.env_extra:
            env.update(self.env_extra)
        try:
            self.workdir.mkdir(parents=True, exist_ok=True)
            self.proc = subprocess.Popen(
                self.argv,
                cwd=str(self.cwd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                start_new_session=True,
                env=env,
            )
        except OSError as exc:
            self._emit(f"[gui] could not launch hydra: {exc}")
            self._finish(rc=127, error=str(exc))
            return

        stdout = self.proc.stdout
        assert stdout is not None
        fd = stdout.fileno()
        buffered = b""
        while True:
            try:
                chunk = os.read(fd, 8192)
            except OSError:
                break
            if not chunk:
                break
            parts = re.split(rb"\r\n|\r|\n", buffered + chunk)
            buffered = parts.pop()
            for part in parts:
                self._emit(part)
        if buffered:
            self._emit(buffered)
        rc = self.proc.wait()
        self._finish(rc=rc)

    def _finish(self, rc: int | None, error: str | None = None) -> None:
        with self.lock:
            self.rc = rc
            self.error = error
            self.ended = time.time()
            if self.status != "stopped":
                errored = any(line.lstrip().startswith("[ERROR]") for line in self.lines[-40:])
                self.status = "error" if (rc not in (0, None) and errored and not self.found) else "finished"
            if self._log_handle:
                try:
                    self._log_handle.close()
                except OSError:
                    pass
                self._log_handle = None
        persist_state()

    def stop(self) -> None:
        with self.lock:
            if self.status not in {"running", "queued"}:
                return
            self.stop_requested = True
            proc = self.proc
        if proc and proc.poll() is None:
            try:
                # SIGINT only to hydra itself: it stops its children and writes a
                # consistent hydra.restore for a later resume.
                os.kill(proc.pid, signal.SIGINT)
            except (ProcessLookupError, PermissionError):
                pass
            deadline = time.time() + 6
            while proc.poll() is None and time.time() < deadline:
                time.sleep(0.1)
            if proc.poll() is None:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        with self.lock:
            if self.ended is None:
                self.ended = time.time()
            self.status = "stopped"
        persist_state()

    def kill(self) -> None:
        self.stop()


JOBS: dict[str, Job] = {}
JOBS_LOCK = threading.RLock()


def persist_state() -> None:
    with JOBS_LOCK:
        jobs = [job.save_state() for job in JOBS.values()]
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(jobs, indent=1), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except OSError:
        pass


def load_state() -> None:
    if not STATE_FILE.is_file():
        return
    try:
        records = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for record in records:
        try:
            job_id = record["id"]
            job = Job(
                job_id=job_id,
                argv=record.get("argv", []),
                command=record.get("command", ""),
                target=record.get("target", ""),
                label=record.get("label", job_id),
                workdir=Path(record.get("workdir", JOBS_DIR / job_id)),
                cwd=Path(record.get("cwd", record.get("workdir", JOBS_DIR / job_id))),
                saved=record,
            )
        except (KeyError, TypeError, OSError):
            continue
        JOBS[job_id] = job


def new_job_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]


def get_job(job_id: str) -> Job:
    job = JOBS.get(job_id)
    if not job:
        raise KeyError(job_id)
    return job


# --------------------------------------------------------------------------- #
# File browser helpers
# --------------------------------------------------------------------------- #


def resolve_in_roots(raw_path: str | None) -> Path:
    path = Path(str(raw_path or Path.home())).expanduser()
    try:
        resolved = path.resolve(strict=False)
    except OSError:
        raise SpecError("invalid path")
    for root in FILE_ROOTS:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
        if resolved == root:
            return resolved
    raise SpecError("path is outside the browsable roots")


def human_size(size: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


# --------------------------------------------------------------------------- #
# Flask app
# --------------------------------------------------------------------------- #

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/assets")
app.config["JSON_SORT_KEYS"] = False


@app.after_request
def add_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/")
def index():
    # Prefill the service list server-side so the dropdown is complete even if
    # /api/meta is slow, blocked, or the page is opened without JS.
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    options = "".join(
        f'<option value="{he(item["name"])}">{he(item["name"])} · {he(str(item["port"]))}</option>'
        for item in SERVICES
    )
    html = html.replace('<select id="service"></select>', f'<select id="service">{options}</select>', 1)
    return Response(html, mimetype="text/html")


@app.get("/api/meta")
def api_meta():
    version = ""
    try:
        proc = subprocess.run(
            [HYDRA_BIN, "-h"], capture_output=True, text=True, timeout=5, check=False
        )
        first = (proc.stdout or proc.stderr).splitlines()[:1]
        if first:
            match = re.search(r"Hydra\s+(v[\d.]+)", first[0], re.I)
            version = f"hydra {match.group(1)}" if match else "hydra installed"
    except (OSError, subprocess.SubprocessError):
        version = "hydra not found"

    quick_lists = []
    if BUNDLED_WORDLISTS_DIR.is_dir():
        for item in sorted(BUNDLED_WORDLISTS_DIR.glob("*.txt")):
            quick_lists.append({"path": str(item), "name": item.name, "bundled": True})

    # famous / system wordlists (shown after bundled defaults)
    famous = [
        # passwords — the classics
        ("/usr/share/wordlists/rockyou.txt", "rockyou.txt"),
        ("/usr/share/wordlists/seclists/Passwords/Leaked-Databases/rockyou.txt", "rockyou.txt (SecLists)"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/xato-net-10-million-passwords-1000000.txt", "xato 10M passwords (1M)"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/xato-net-10-million-passwords-100000.txt", "xato 10M passwords (100k)"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/xato-net-10-million-passwords-10000.txt", "xato 10M passwords (10k)"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/darkweb2017_top-10000.txt", "darkweb2017 top 10k"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/darkweb2017_top-1000.txt", "darkweb2017 top 1k"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/Pwdb_top-1000000.txt", "Pwdb top 1M"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/Pwdb_top-100000.txt", "Pwdb top 100k"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/10k-most-common.txt", "10k most common"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/500-worst-passwords.txt", "500 worst passwords"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/best1050.txt", "best 1050"),
        ("/usr/share/wordlists/seclists/Passwords/Common-Credentials/2024-197_most_used_passwords.txt", "2024 most used"),
        ("/usr/share/wordlists/seclists/Passwords/Software/cain-and-abel.txt", "cain-and-abel"),
        ("/usr/share/wordlists/seclists/Passwords/Software/john-the-ripper.txt", "john-the-ripper"),
        # usernames
        ("/usr/share/wordlists/seclists/Usernames/top-usernames-shortlist.txt", "top usernames (short)"),
        ("/usr/share/wordlists/seclists/Usernames/xato-net-10-million-usernames.txt", "xato 10M usernames"),
        ("/usr/share/wordlists/seclists/Usernames/xato-net-10-million-usernames-dup.txt", "xato 10M usernames (dup)"),
        # web/content
        ("/usr/share/wordlists/dirb/common.txt", "dirb common"),
        ("/usr/share/wordlists/wfuzz/general/common.txt", "wfuzz common"),
    ]
    seen = {entry["path"] for entry in quick_lists}
    for path, label in famous:
        if path in seen:
            continue
        if Path(path).is_file():
            quick_lists.append({"path": path, "name": label})
            seen.add(path)

    roots = [str(root) for root in FILE_ROOTS if root.exists()]
    return jsonify(
        {
            "version": version,
            "hydra": HYDRA_BIN,
            "host": BIND_HOST,
            "port": BIND_PORT,
            "services": SERVICES,
            "quick_lists": quick_lists,
            "roots": roots,
            "home": str(Path.home()),
        }
    )


@app.post("/api/preview")
def api_preview():
    try:
        attack = build_attack(request.get_json(force=True, silent=True) or {})
    except SpecError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 200
    return jsonify({"ok": True, **attack})


SCHEME_SERVICE = {
    "ssh": "ssh",
    "ftp": "ftp",
    "ftps": "ftps",
    "telnet": "telnet",
    "smtp": "smtp",
    "smtps": "smtps",
    "pop3": "pop3",
    "imap": "imap",
    "rdp": "rdp",
    "vnc": "vnc",
    "mysql": "mysql",
    "postgres": "postgres",
    "postgresql": "postgres",
    "mongodb": "mongodb",
    "redis": "redis",
    "smb": "smb",
    "ldap": "ldap2",
    "ldaps": "ldaps",
    "snmp": "snmp",
    "http": "http-get",
    "https": "https-get",
}


@app.post("/api/resolve")
def api_resolve():
    data = request.get_json(force=True, silent=True) or {}
    raw = str(data.get("url") or data.get("value") or "").strip()
    if not raw:
        return jsonify({"error": "enter a URL or hostname"}), 400

    had_scheme = "://" in raw
    parsed = urllib.parse.urlparse(raw if had_scheme else "//" + raw)
    hostname = parsed.hostname or ""
    if not hostname:
        return jsonify({"error": "could not read a hostname from that value"}), 400

    try:
        socket.setdefaulttimeout(5)
        infos = socket.getaddrinfo(hostname, None)
        ip = infos[0][4][0]
    except OSError as exc:
        reason = getattr(exc, "strerror", None) or str(exc)
        return jsonify({"error": f"could not resolve {hostname}: {reason}"}), 400

    port = parsed.port
    path = parsed.path or ""
    if parsed.query:
        path += "?" + parsed.query

    scheme = (parsed.scheme or "").lower() if had_scheme else ""
    service = SCHEME_SERVICE.get(scheme, "")
    # keep path for http* modules; for others the host is just the IP
    if service.startswith("http") or (had_scheme and path):
        host_out = ip + path
    else:
        host_out = ip

    return jsonify(
        {
            "ok": True,
            "ip": ip,
            "hostname": hostname,
            "host": host_out,
            "port": port or "",
            "service": service if had_scheme else "",
            "scheme": scheme,
            "had_scheme": had_scheme,
        }
    )


@app.post("/api/jobs")
def api_create_job():
    spec = request.get_json(force=True, silent=True) or {}
    try:
        attack = build_attack(spec)
    except SpecError as exc:
        return jsonify({"error": str(exc)}), 400

    job_id = new_job_id()
    workdir = JOBS_DIR / job_id
    job = Job(
        job_id=job_id,
        argv=attack["argv"],
        command=attack["command"],
        target=attack["target"],
        label=attack["label"],
        workdir=workdir,
        env_extra=attack.get("env"),
    )
    with JOBS_LOCK:
        JOBS[job_id] = job
    job.start()
    persist_state()
    return jsonify(job.snapshot()), 201


@app.get("/api/jobs")
def api_jobs():
    with JOBS_LOCK:
        jobs = sorted(JOBS.values(), key=lambda item: item.created, reverse=True)
        return jsonify([job.snapshot(offset=len(job.lines)) for job in jobs])


@app.get("/api/jobs/<job_id>")
def api_job(job_id: str):
    try:
        job = get_job(job_id)
    except KeyError:
        return jsonify({"error": "unknown job"}), 404
    try:
        offset = int(request.args.get("offset", 0))
    except ValueError:
        offset = 0
    return jsonify(job.snapshot(offset=offset))


@app.post("/api/jobs/<job_id>/stop")
def api_stop_job(job_id: str):
    try:
        job = get_job(job_id)
    except KeyError:
        return jsonify({"error": "unknown job"}), 404
    job.stop()
    return jsonify(job.snapshot(offset=len(job.lines)))


@app.post("/api/jobs/<job_id>/restore")
def api_restore_job(job_id: str):
    try:
        source = get_job(job_id)
    except KeyError:
        return jsonify({"error": "unknown job"}), 404
    if not (source.cwd / "hydra.restore").is_file():
        return jsonify({"error": "no restore file for this job"}), 400

    new_id = new_job_id()
    job = Job(
        job_id=new_id,
        argv=[HYDRA_BIN, "-R"],
        command=f"cd {shlex.quote(str(source.cwd))} && hydra -R",
        target=source.target,
        label=f"restore · {source.label}"[:120],
        workdir=JOBS_DIR / new_id,
        cwd=source.cwd,
        env_extra=getattr(source, "env_extra", None),
    )
    with JOBS_LOCK:
        JOBS[new_id] = job
    job.start()
    persist_state()
    return jsonify(job.snapshot()), 201


@app.delete("/api/jobs/<job_id>")
def api_delete_job(job_id: str):
    with JOBS_LOCK:
        job = JOBS.pop(job_id, None)
    if not job:
        return jsonify({"error": "unknown job"}), 404
    job.kill()
    if job.workdir.is_relative_to(JOBS_DIR):
        shutil.rmtree(job.workdir, ignore_errors=True)
    persist_state()
    return jsonify({"ok": True})


@app.get("/api/jobs/<job_id>/log")
def api_job_log(job_id: str):
    try:
        job = get_job(job_id)
    except KeyError:
        return jsonify({"error": "unknown job"}), 404
    return send_from_directory(job.workdir, "output.log", as_attachment=True, download_name=f"hydra-{job.id}.log")


@app.get("/api/fs")
def api_fs():
    try:
        path = resolve_in_roots(request.args.get("path"))
    except SpecError as exc:
        return jsonify({"error": str(exc)}), 400
    if not path.exists():
        return jsonify({"error": "path does not exist"}), 404
    if path.is_file():
        path = path.parent

    entries = []
    try:
        children = sorted(path.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
    except PermissionError:
        return jsonify({"error": "permission denied"}), 403

    for child in children:
        if child.name.startswith("."):
            continue
        try:
            is_dir = child.is_dir()
            size = 0 if is_dir else child.stat().st_size
        except OSError:
            continue
        entries.append(
            {
                "name": child.name,
                "path": str(child),
                "dir": is_dir,
                "size": size,
                "size_human": "" if is_dir else human_size(size),
            }
        )
    if len(entries) > 1200:
        entries = entries[:1200]

    parent = path.parent if path.parent != path else path
    return jsonify(
        {
            "path": str(path),
            "parent": str(parent),
            "entries": entries,
        }
    )


@app.get("/api/stat")
def api_stat():
    try:
        path = resolve_in_roots(request.args.get("path"))
    except SpecError as exc:
        return jsonify({"error": str(exc)}), 400
    if not path.is_file():
        return jsonify({"error": "not a file"}), 404
    size = path.stat().st_size
    lines = None
    if size <= 400 * 1024 * 1024:
        try:
            with path.open("rb") as handle:
                lines = sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(1 << 20), b""))
                if size:
                    handle.seek(-1, os.SEEK_END)
                    if handle.read(1) != b"\n":
                        lines += 1
        except OSError:
            lines = None
    return jsonify({"path": str(path), "size": size, "size_human": human_size(size), "lines": lines})


@app.post("/api/import")
def api_import():
    payload = request.get_json(force=True, silent=True) or {}
    command = str(payload.get("command") or "").strip()
    if not command:
        return jsonify({"error": "paste a hydra command"}), 400
    try:
        tokens = shlex.split(command)
    except ValueError as exc:
        return jsonify({"error": f"could not parse command: {exc}"}), 400

    if tokens and Path(tokens[0]).name in {"hydra", "sudo"}:
        if Path(tokens[0]).name == "sudo":
            tokens = tokens[2:] if len(tokens) > 1 and Path(tokens[1]).name == "hydra" else tokens[1:]
        else:
            tokens = tokens[1:]

    spec = {
        "service": "",
        "host": "",
        "login_mode": "single",
        "login": "",
        "pass_mode": "single",
        "password": "",
        "tasks": "",
        "port": "",
        "timeout": "",
        "module_opts": "",
    }
    value_flags = {
        "-l": "login", "-L": "login_file", "-p": "password", "-P": "password_file",
        "-C": "combo_file", "-x": "brute_raw", "-e": "e", "-t": "tasks", "-s": "port",
        "-w": "timeout", "-m": "module_opts", "-M": "targets_file", "-o": "output_file",
    }
    bool_flags = {"-f": "exit_fast", "-u": "loop_users", "-S": "ssl", "-V": "verbose", "-I": "ignore_restore", "-R": "restore"}
    target = ""
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in value_flags and index + 1 < len(tokens):
            spec[value_flags[token]] = tokens[index + 1]
            index += 2
            continue
        if token in bool_flags:
            spec[bool_flags[token]] = True
            index += 1
            continue
        if token.startswith("-"):
            index += 2 if token in value_flags else 1
            continue
        target = token
        index += 1

    if "-L" in tokens:
        spec["login_mode"] = "file"
    if "-P" in tokens:
        spec["pass_mode"] = "file"
    elif "-C" in tokens:
        spec["pass_mode"] = "combo"
    elif "-x" in tokens:
        spec["pass_mode"] = "brute"

    brute = str(spec.pop("brute_raw", "") or "")
    if brute:
        pieces = brute.split(":", 2)
        if len(pieces) == 3:
            spec["brute_min"], spec["brute_max"] = pieces[0], pieces[1]
            charset = pieces[2]
            known = {"aA1", "a1", "a", "A", "1", "aAs1", "aA1s"}
            if charset in known:
                spec["brute_charset"] = charset
            else:
                spec["brute_charset"] = ""
                spec["brute_custom"] = charset
        elif len(pieces) == 2:
            spec["brute_min"], spec["brute_max"] = pieces

    if "targets_file" in spec:
        spec["use_targets_file"] = True
    if spec.get("e"):
        letters = str(spec["e"]).lower()
        spec["e_null"] = "n" in letters
        spec["e_same"] = "s" in letters
        spec["e_reverse"] = "r" in letters

    if target:
        if TARGET_RE.match(target):
            service, _, host = target.partition("://")
            spec["service"] = service.lower()
            spec["host"] = host
        else:
            spec["service"] = target.lower()
            spec["use_targets_file"] = True
    else:
        spec["use_targets_file"] = True

    return jsonify({"spec": spec})


@atexit.register
def _shutdown() -> None:
    with JOBS_LOCK:
        jobs = list(JOBS.values())
    for job in jobs:
        if job.status == "running":
            job.stop()


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    load_state()
    print(f"Hydra GUI  ->  http://{BIND_HOST}:{BIND_PORT}")
    print(f"Data       ->  {DATA_DIR}")
    app.run(host=BIND_HOST, port=BIND_PORT, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
