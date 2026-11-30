# FAI_LinOP

Cross-distribution Linux configuration and installation framework (Python, `linop` command).
It sets up a machine step by step — packages, terminal and shell, fonts, desktop, monitors, security, gaming, optimisation,
debloat — and protects your configuration while doing it: every change is planned first, every overwritten file is diffed and
backed up, every run is journaled so it can be rolled back or resumed.

- **Linux only** (D31). Targets: Arch, Debian 13, Ubuntu 24.04 / 26.04 LTS, current Fedora; known derivatives run as
  "experimental"; an unknown Linux gets a compatibility report, not a crash. Other systems exit with "Linux only".
- Runs as your **normal user**; single commands are elevated with `sudo`. Root is refused (D15).
- Dotfiles in `configs/` stay in their native formats and are deployed byte-identical except the listed substitutions (D8, D18).
- Test status is labelled honestly: see [`docs/COMPATIBILITY_MATRIX.md`](docs/COMPATIBILITY_MATRIX.md). Desktop, monitor, GPU
  and gaming behaviour is NOT TESTED outside the owner's machine.

## Install

```bash
git clone https://github.com/MrFedai/FAI_LinOP.git
cd FAI_LinOP
./setup.sh
```

`setup.sh` is a thin bootstrap: it makes sure `uv` exists (from PyPI into a private venv, never `curl | sh`), syncs the
environment and runs `linop`. Everything after the first word is passed on, so `./setup.sh plan` works too.
Details: [`docs/INSTALL.md`](docs/INSTALL.md).

## Commands

| Command | What it does |
|---|---|
| `linop` | staged run from the first module (Base system), no menu first (D37); `--dry-run` walks it without changes |
| `linop -m NAME` | one module only, e.g. `linop -m gnome --dry-run`; `linop -m list` shows names and numbers |
| `linop menu` | numbered main menu (11 = full run), one module at a time: yes/no → its questions → short summary → one confirmation → apply (D30); when a section finishes, Enter continues with the next one (v2.5 flow); choices are numbered, one per line with an example in brackets |
| `linop plan` (or `linop --dry-run`) | dry run of the saved profile; nothing is written |
| `linop apply [-y]` | apply the saved profile, one confirmation (`-y` / `--yes` skips it) |
| `linop check` (or `linop --check`) | read-only compatibility report |
| `linop dotfiles deploy\|diff\|capture [NAME ...] [-y]` | dotfile manager: repo → home with diff + backup; read-only diff; live → repo (never automatic) |
| `linop runs` | list journaled runs |
| `linop rollback [RUN] [-y]` | undo a run (default: the newest that changed something) |
| `linop resume [RUN] [-y]` | continue an interrupted run |
| `linop reset [--confirm CLEAN]` | Smart Factory Reset (D19): explicit plan, verified backup first, typed confirmation |

Global flags: `-v` / `--verbose` (package names, full tables), `--profile PATH` (default `~/.config/linop/profile.toml`),
`--version`. Without the bootstrap: `python3 main.py --dry-run` and `python3 main.py --check` reach the same CLI.

Output is short by default (one line per action); everything is also written to the log file.

## Documentation

- [`docs/INSTALL.md`](docs/INSTALL.md) — requirements, first run, where files live
- [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) — common messages and what to do
- [`docs/MIGRATION.md`](docs/MIGRATION.md) — from ArCoN v2.5 and FAI_LinOP v3.1.0
- [`docs/RELEASE_NOTES.md`](docs/RELEASE_NOTES.md) · [`CHANGELOG.md`](CHANGELOG.md)
- [`docs/COMPATIBILITY_MATRIX.md`](docs/COMPATIBILITY_MATRIX.md) · [`docs/TESTING.md`](docs/TESTING.md)
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/FEATURE_REGISTRY.md`](docs/FEATURE_REGISTRY.md) · [`docs/FINAL_AUDIT.md`](docs/FINAL_AUDIT.md)
- [`docs/SPEC.md`](docs/SPEC.md) — the owner's brief

## Lineage

FAI_LinOP 4.0 is a rebuild. Predecessors: ArCoN v2.5 (the original Bash tool,
[MrFedai/ArCoN](https://github.com/MrFedai/ArCoN), kept in `legacy/v2.5/`) and FAI_LinOP v3.1.0 (earlier Python line, tag
`v3.1.0`). License: see `LICENSE`.
