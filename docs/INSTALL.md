# Installation guide — FAI_LinOP 4.0

## Requirements

- Linux: Arch, Debian 13, Ubuntu 24.04 / 26.04 LTS or current Fedora (D4, D34j). Derivatives of these run as "experimental";
  any other system gets a compatibility report, other operating systems exit with "Linux only" (D31).
- Python 3.11 or newer (`tomllib`), `git`, network access, at least 10 GB free on `/` (preflight check), `sudo` for
  the individual commands that need root.
- A normal user account. Do **not** run FAI_LinOP as root or with `sudo` (D15): it exits with a refusal.
- Debian / Ubuntu: `python3-venv` (the bootstrap tells you if it is missing).

## Install and first run

```bash
[ -d FAI_LinOP ] || git clone https://github.com/MrFedai/FAI_LinOP.git && cd FAI_LinOP && git pull --ff-only && ./setup.sh
```

The same command installs and updates. A missing `FAI_LinOP` folder is cloned; an existing one (a second
`git clone` would stop with "destination path 'FAI_LinOP' already exists") is updated with `git pull --ff-only`.
The pull never overwrites your own edits: when it cannot fast-forward it stops with git's message and nothing runs.

`setup.sh` (D1, D5) only: checks Linux and non-root, finds or installs `uv` (from PyPI into
`~/.local/share/linop/bootstrap`, never `curl | sh`), then runs `uv run --project <repo> linop "$@"`.
Arguments are passed through:

```bash
./setup.sh plan        # dry run, nothing is written
./setup.sh check       # read-only compatibility report
./setup.sh --help      # every command
```

Without the bootstrap, inside an environment that has `rich` and `tomlkit`:
`python3 main.py --dry-run` and `python3 main.py --check`.

### What the first run does

1. Refuses root, checks Linux, loads the profile (the built-in defaults when none exists), detects the system read-only and
   prints a header with the support level.
2. `linop` opens ONE overview screen (D39): a `Start` row, a `★ recommended settings` row and one row per module. Ticks
   come from the saved profile, else from the recommended set; Space ticks, Enter opens a module's own questions. Start
   saves the selection, prints ONE summary (with an attention block for overwrites, removals and ONE-WAY steps) and asks
   ONE confirmation, then applies every ticked module with no further question. `linop -m NAME` and `linop menu` keep the
   staged flow (one module at a time).
3. Preflight (disk, network, sudo, informational speed test) and the filesystem snapshot (when a tool exists) run once,
   right before the first module that really changes something.
4. At the end a report is built from the journal; a reboot is suggested only if an applied action needs it.

Try it safely first: `linop plan` (or `linop --dry-run`) shows every action and writes no file.
To use the owner's profile: `linop --profile profiles/mrfedai.toml plan`, or copy it to `~/.config/linop/profile.toml`.

## Where things live (D29)

| What | Path |
|---|---|
| profile | `~/.config/linop/profile.toml` (`--profile PATH` overrides; `$XDG_CONFIG_HOME` is honoured) |
| state root | `~/.local/state/linop/` (`$XDG_STATE_HOME` is honoured) |
| run folder | `~/.local/state/linop/runs/<run-id>/` — `journal.jsonl` (JSON lines) and `backup/` (per-file backups) |
| log | `~/.local/state/linop/logs/<run-id>.jsonl` |
| lock | `~/.local/state/linop/linop.lock` (one mutating run at a time) |
| bootstrap venv | `~/.local/share/linop/bootstrap` |
| fontconfig fallback | `~/.config/fontconfig/conf.d/50-linop-fallback.conf` |

Run ids look like `20261129-143005-a1b2`; `linop runs` lists them. Read-only commands and dry runs write no journal.
Every run adds a folder and a log; `linop clean` lists the runs beyond the newest 20 and deletes them after one `[y/N]` (an interrupted run and the newest one that can be rolled back always stay; `--dry-run` only lists).

## Privileges (D15)

FAI_LinOP never stores a password. Single commands (package installs, `/etc` files, services) are run through `sudo`,
which asks you itself. Running `sudo linop` is refused because it would break `$HOME` / `$USER`.

## Undo

- `linop runs` → `linop rollback [RUN]`: files from the per-file backups, login shell back, and a filesystem snapshot when
  Snapper / Timeshift / Btrfs was available. **Package installs are listed as NOT rolled back** (D6).
- `linop resume`: continue an interrupted run.
- `linop reset`: Smart Factory Reset, typed confirmation `CLEAN`; always preceded by a verified backup (incl. `dconf dump /`).

See [`USAGE.md`](USAGE.md) for every command and the flow, [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) for messages and [`TESTING.md`](TESTING.md) for the owner's native checklist.
