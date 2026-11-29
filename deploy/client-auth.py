#!/usr/bin/env python3
"""Optional Tor v3 client authorization for hydra-onion.

    sudo python3 deploy/client-auth.py enable
    sudo python3 deploy/client-auth.py status
    sudo python3 deploy/client-auth.py disable

With client auth enabled, an onion address is not resolvable at all without the
matching private key — it is the only gate on the console. The generated client keys live
under ~/.config/hydra-onion/client-auth/ (mode 0600) and must be copied to
whatever Tor client you use (Tor Browser's onion-auth settings, or a
ClientOnionAuthDir in a torrc).

Tor's formats:
  server:  <HiddenServiceDir>/authorized_clients/<name>.auth
           descriptor:x25519:<BASE32-PUBLIC>
  client:  <ClientOnionAuthDir>/<name>.auth_private
           <onion-address>:descriptor:x25519:<BASE32-PRIVATE>
"""

from __future__ import annotations

import argparse
import base64
import os
import pwd
import subprocess
import sys
from pathlib import Path

TOR_ROOT = Path("/var/lib/tor")
SERVICE_GLOB = "hydra_*"


def run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, capture_output=True, check=check)


def is_root() -> bool:
    return os.geteuid() == 0


def invoking_user() -> pwd.struct_passwd:
    name = os.environ.get("SUDO_USER") or pwd.getpwuid(os.getuid()).pw_name
    return pwd.getpwnam(name)


def services() -> list[Path]:
    found = []
    for path in sorted(TOR_ROOT.glob(SERVICE_GLOB)):
        if ".stale." in path.name:  # dirs moved aside by install.sh on key mismatch
            continue
        if path.is_dir() and (path / "hostname").is_file():
            found.append(path)
    return found


def hostname_of(service: Path) -> str:
    return (service / "hostname").read_text(encoding="utf-8").strip()


def tor_reload() -> None:
    result = run(["systemctl", "reload", "tor"], check=False)
    if result.returncode != 0:
        run(["systemctl", "restart", "tor"])
        print("  tor restarted (reload was unavailable)")
    else:
        print("  tor reloaded")


def generate_keypair() -> tuple[bytes, bytes]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    key = X25519PrivateKey.generate()
    private = key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return private, public


def write_file(path: Path, content: str, mode: int, uid: int, gid: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, content.encode())
    finally:
        os.close(fd)
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def cmd_enable(args: argparse.Namespace) -> int:
    if not is_root():
        print("run with sudo", file=sys.stderr)
        return 1
    try:
        import cryptography  # noqa: F401
    except ImportError:
        print("python-cryptography is required (pacman -S python-cryptography)", file=sys.stderr)
        return 1

    user = invoking_user()
    conf_dir = Path(user.pw_dir) / ".config" / "hydra-onion" / "client-auth"
    conf_dir.mkdir(parents=True, exist_ok=True)
    os.chown(conf_dir, user.pw_uid, user.pw_gid)
    os.chmod(conf_dir, 0o700)

    tor_uid, tor_gid = pwd.getpwnam("tor").pw_uid, pwd.getpwnam("tor").pw_gid
    entries = services()
    if not entries:
        print(f"no hidden services matching {TOR_ROOT}/{SERVICE_GLOB}", file=sys.stderr)
        return 1

    created = 0
    for service in entries:
        onion = hostname_of(service)
        short = service.name
        client_file = conf_dir / f"{short}.auth_private"
        auth_dir = service / "authorized_clients"
        server_file = auth_dir / "operator.auth"

        if client_file.is_file() and server_file.is_file():
            print(f"  {onion}: already has a key (left unchanged)")
            continue
        if client_file.exists() and not server_file.exists():
            # server side was disabled but the key was kept: reuse it
            encoded = client_file.read_text(encoding="utf-8").strip().split(":")[-1]
            private = base64.b32decode(encoded + "=" * (-len(encoded) % 8))
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

            public = (
                X25519PrivateKey.from_private_bytes(private)
                .public_key()
                .public_bytes(
                    encoding=serialization.Encoding.Raw,
                    format=serialization.PublicFormat.Raw,
                )
            )
        else:
            private, public = generate_keypair()
            private_b32 = base64.b32encode(private).decode().rstrip("=")
            write_file(
                client_file,
                f"{onion}:descriptor:x25519:{private_b32}\n",
                0o600,
                user.pw_uid,
                user.pw_gid,
            )

        public_b32 = base64.b32encode(public).decode().rstrip("=")
        write_file(
            server_file,
            f"descriptor:x25519:{public_b32}\n",
            0o600,
            tor_uid,
            tor_gid,
        )
        os.chown(auth_dir, tor_uid, tor_gid)
        os.chmod(auth_dir, 0o700)
        print(f"  {onion}: key written")
        created += 1

    if created:
        tor_reload()

    print("\nclient keys (mode 0600):")
    for service in entries:
        print(f"  {conf_dir / (service.name + '.auth_private')}")
    print(
        "\nAdd one of those files' lines to your Tor client, e.g. in a torrc:\n"
        "    ClientOnionAuthDir /path/to/keys\n"
        "or paste the line into Tor Browser's onion service authorization dialog.\n"
        "Without the key the .onion will not resolve at all.\n"
        "\nDisable again with: sudo python3 deploy/client-auth.py disable"
    )
    return 0


def cmd_disable(args: argparse.Namespace) -> int:
    if not is_root():
        print("run with sudo", file=sys.stderr)
        return 1
    entries = services()
    removed = 0
    for service in entries:
        auth_dir = service / "authorized_clients"
        if not auth_dir.is_dir():
            continue
        for key in auth_dir.glob("*.auth"):
            key.unlink()
            removed += 1
        try:
            auth_dir.rmdir()
        except OSError:
            pass
        print(f"  {hostname_of(service)}: server key removed")
    if removed:
        tor_reload()
    user = invoking_user()
    cdir = Path(user.pw_dir) / ".config" / "hydra-onion" / "client-auth"
    if args.purge:
        count = 0
        if cdir.is_dir():
            for key in sorted(cdir.glob("*.auth_private")):
                key.unlink()
                count += 1
        print(f"  purged {count} client keys from {cdir}")
    else:
        print(f"client keys kept in {cdir} (safe to keep, mode 0600)")
    print("WARNING: client auth was the only gate — anyone who learns an address can now reach the console")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    entries = services()
    if not entries:
        print(f"no hidden services matching {TOR_ROOT}/{SERVICE_GLOB}")
        return 1
    for service in entries:
        auth_dir = service / "authorized_clients"
        keys = list(auth_dir.glob("*.auth")) if auth_dir.is_dir() else []
        state = "client auth ON" if keys else "client auth off"
        print(f"  {hostname_of(service)}  {state}  ({service})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    enable = sub.add_parser("enable")
    enable.set_defaults(func=cmd_enable)
    disable = sub.add_parser("disable")
    disable.add_argument("--purge", action="store_true", help="also delete client keys")
    disable.set_defaults(func=cmd_disable)
    status = sub.add_parser("status")
    status.set_defaults(func=cmd_status)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
