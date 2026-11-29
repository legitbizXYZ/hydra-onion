# hydra gui

A local web interface for [thc-hydra](https://github.com/vanhauser-thc/thc-hydra). It builds the
`hydra` command for you, streams the output live, parses found credentials and keeps a history of
runs. Everything runs on your machine — the server binds to `127.0.0.1` only.

![hydra gui](docs/screenshot.png)

## Run

```bash
./run.sh              # opens http://127.0.0.1:8080
./run.sh --no-open    # just start the server
```

Requirements: `python3` with `flask`, and `hydra` in your `PATH`.

## What it does

- **Target builder** — pick a service, host and optional port; `-M` for multi-host files,
  full paths/misc options for the `http-*` modules.
- **Credentials** — single login/password, username and password lists, colon `login:pass` files
  (`-C`) or brute force with a charset (`-x`).
- **Options** — tasks (`-t`), `-e nsr`, `-f`, `-u`, `-S`, `-w`, module options (`-m`), verbose.
- **Command preview** — the exact argv is shown before you run anything (the same builder produces
  it, so preview and execution can't drift).
- **Live output** — the console streams hydra's stdout/stderr; progress stats come from hydra's
  `[STATUS]` lines.
- **Found credentials** — parsed into a table with per-row and copy-all buttons.
- **History** — every run is kept with its log; reopen it, download the log, restore an interrupted
  session (`hydra -R`), or delete it.
- **File browser** — pick wordlists from your home directory or `/usr/share/wordlists` without
  typing paths, with line counts and sizes.
- **Import** — paste an existing `hydra ...` command and it is mapped into the form.

## Notes

- Hydra prints its first `[STATUS] ... tries/min` line after about a minute, then at growing
  intervals. Until then the GUI shows elapsed time and the total try count from hydra's `[DATA]`
  line.
- Restore availability depends on the module: hydra writes `hydra.restore` when a run is stopped
  with `Ctrl-C` (the stop button), and `-R` resumes it where supported.
- Each run gets its own working directory under `~/.local/share/hydra-gui/jobs/<id>/` so
  `hydra.restore` files never collide. Logs are kept there too.

## Configuration

| variable | default | meaning |
| --- | --- | --- |
| `HYDRA_GUI_HOST` | `127.0.0.1` | bind address |
| `HYDRA_GUI_PORT` | `8080` | bind port |
| `HYDRA_GUI_DATA` | `~/.local/share/hydra-gui` | jobs, logs and state |

Changing the bind address exposes a tool that launches hydra to your network. Don't do that unless
you know exactly who can reach it.

## Layout

```
app.py            flask api, job runner, hydra command builder
static/index.html single page ui
static/style.css  styles
static/app.js     form, polling, console, file browser
run.sh            launcher
```

Only test systems you own or have explicit written permission to test.
