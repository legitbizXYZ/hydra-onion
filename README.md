# hydra-onion

[![ci](https://github.com/legitbizXYZ/hydra-onion/actions/workflows/ci.yml/badge.svg)](https://github.com/legitbizXYZ/hydra-onion/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.10%2B-050505?logo=python&logoColor=10b981)
![license](https://img.shields.io/badge/license-MIT-050505)
[![legit{biz}](https://img.shields.io/badge/legit%7Bbiz%7D-%E2%80%94research-10b981?labelColor=050505)](https://research.legitbiz.xyz)

Hardened **Tor v3 onion service wrapper** for `hydra-gui` (`thc-hydra` web console). Binds strictly to `127.0.0.1` behind Tor with optional **v3 x25519 client authorization**, hardened response headers, read-only mode, systemd sandboxing, and an operator `/pgp.txt` verification endpoint.

```
Tor Browser ──► hydra<v3-address>.onion ──► tor (v3 x25519 client auth)
                                              │
                                              ▼
                                   127.0.0.1:8030  hydra-onion (systemd)
                                              │
                                              ▼
                                   hydra-gui/ (bundled) ──► thc-hydra
```

---

## Security Model

The console itself has no password login; **Tor v3 client authorization** is the cryptographic gate. When enabled, the hidden-service descriptor cannot be decrypted without your x25519 private key and the `.onion` will not resolve for anyone else.

| Layer | Protection |
|---|---|
| **Tor v3 client auth** | x25519 descriptor encryption (`deploy/client-auth.py enable`) — **keep enabled in production** |
| **Hardened headers** | Strict CSP (`script-src 'self'`, `frame-ancestors 'none'`), `nosniff`, `no-referrer`, `X-Robots-Tag: noindex`, `Cache-Control: no-store` |
| **systemd sandbox** | `ProtectHome=read-only`, `ProtectSystem=full`, `PrivateTmp`, `NoNewPrivileges` |
| **Read-only mode** | Set `HYDRA_ONION_READONLY=1` to allow browsing logs/history while blocking job creation, stop, and delete (`403`) |
| **Loopback only** | Binds `127.0.0.1:8030` only — Tor is the sole ingress path |

---

## Quickstart & Deploy

```bash
git clone https://github.com/legitbizXYZ/hydra-onion
cd hydra-onion

# 1. Place your Tor v3 hidden service key dir(s) under ~/onion-keys-hydra/
#    (or set HYDRA_ONION_KEYS=/path/to/keys)

# 2. Install systemd unit + managed /etc/tor/torrc block (idempotent)
sudo ./deploy/install.sh

# 3. Enable Tor v3 client authorization (recommended)
sudo python3 deploy/client-auth.py enable

# 4. List your generated .onion addresses
./manage.py urls
```

### Local Development (Without Tor)

```bash
pip install flask
./run.sh
# opens on http://127.0.0.1:8030
```

---

## Accessing with Tor Client Auth

In **Tor Browser**: Settings → Privacy & Security → *Onion Services* → *Client Authorization* → add your `.onion` address and the key from:

```
~/.config/hydra-onion/client-auth/hydra_<name>.auth_private
# format: <onion>:descriptor:x25519:<base32-private-key>
```

Manage client auth at any time:

```bash
sudo python3 deploy/client-auth.py status
sudo python3 deploy/client-auth.py enable
sudo python3 deploy/client-auth.py disable
sudo python3 deploy/client-auth.py disable --purge   # rotate/wipe client keys
```

---

## Operator PGP Verification (`/pgp.txt`)

To publish an operator key in the console header and at `/pgp.txt`, point `HYDRA_ONION_PGP_FILE` at your armored public key (with a matching `.fpr` fingerprint file beside it), or drop `pgp.asc` and `pgp.fpr` in the repo root (both are gitignored):

```bash
curl --socks5-hostname 127.0.0.1:9050 http://<your-address>.onion/pgp.txt | gpg --show-keys
```

---

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `HYDRA_ONION_PORT` | `8030` | Local loopback port Tor forwards to |
| `HYDRA_ONION_READONLY` | `0` | `1` blocks all `POST`/`PUT`/`PATCH`/`DELETE` job mutations |
| `HYDRA_ONION_KEYS` | `~/onion-keys-hydra` | Source directory of Tor v3 onion key folders |
| `HYDRA_ONION_PGP_FILE` | `./pgp.asc` | Operator PGP public key served at `/pgp.txt` |

## Rollback

```bash
sudo ./deploy/uninstall.sh           # stop service & remove managed torrc block
sudo ./deploy/uninstall.sh --purge   # also remove Tor keys, data, and config
```

---

<sub>Provided as-is for authorized lab testing only. Onion services hide the console, not the operator's legal responsibilities.</sub>
