# FAI_LinOP

[![CI](https://github.com/MrFedai/FAI_LinOP/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/MrFedai/FAI_LinOP/actions/workflows/ci.yml)

Profile-based setup for a fresh Linux desktop: Arch, Debian, Ubuntu, Fedora. One command applies your apps, terminal, shell
and desktop settings. Every change is planned first, backed up and journaled, so a run can be undone.

## Quick start

Run as your **normal user** (root is refused). Needs `git` and Python 3.11+.

Overview screen (★ recommended rows are already ticked; nothing changes until you confirm the one summary).
The same command installs and updates: it clones when the folder is missing, pulls the newest version when it exists:

```bash
[ -d FAI_LinOP ] || git clone https://github.com/MrFedai/FAI_LinOP.git && cd FAI_LinOP && git pull --ff-only && ./setup.sh
```

Preview (same screen and summary, changes nothing):

```bash
./setup.sh --dry-run
```

Undo the last run:

```bash
./setup.sh rollback
```

`./setup.sh <arguments>` is the same as `linop <arguments>`. Requirements, paths, first run: [docs/INSTALL.md](docs/INSTALL.md).

## What it does

- **★ recommended** is ticked on every start: system update, 8 common apps, Terminator, Zsh (Oh-My-Zsh, agnoster), the
  settings of the running desktop (GNOME / KDE / Xfce), optimize, clean up. The end-of-run snapshot is off by default.
- One screen → one summary → one confirmation → apply. Keys, flow and modules: [docs/USAGE.md](docs/USAGE.md).
- Targets: Arch, Debian 13, Ubuntu 24.04 / 26.04 LTS, current Fedora; derivatives run as "experimental"; an unknown Linux
  gets a compatibility report, not a crash.
- A module that does not fit this machine (other desktop, BlackArch off Arch) is dim and cannot be ticked.
- Package names are mapped per distribution; a missing one is reported, never guessed.
- The profile is plain TOML (`~/.config/linop/profile.toml`); `profiles/mrfedai.toml` is the owner's.
- Every feature: [docs/FEATURE_REGISTRY.md](docs/FEATURE_REGISTRY.md) · out of the flow (gaming, Hyprland, monitors,
  firewall, hardening): [deferred modules](docs/USAGE.md#deferred-modules).

## Safety

- Dotfiles in `configs/` keep their native formats and are deployed byte-identical except a short list of substitutions.
- No file is overwritten without a shown diff and a backup; the summary names every overwrite, package removal and ONE-WAY step.
- An instant filesystem snapshot is taken at the start when Snapper / Btrfs / Timeshift in Btrfs mode exists (rsync Timeshift is not run at the start); `rollback` restores files, **not** package installs.
- No driver is installed, changed or removed; only missing firmware from the distribution's own repository, after a yes.
- AUR, Flathub and other third-party sources are used only after a yes; an AUR PKGBUILD is shown before the confirmation.
- Desktop, monitor and GPU behaviour is NOT TESTED outside the owner's machine:
  [docs/COMPATIBILITY_MATRIX.md](docs/COMPATIBILITY_MATRIX.md) · [docs/TESTING.md](docs/TESTING.md).
- When something fails: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## Options

`--dry-run` · `-m NAME` · `menu` · `plan` · `apply` · `check` · `rollback` · `resume` · `reset` and more:
[all commands](docs/USAGE.md#commands).

## Development

Python 3.11+ with `uv`. Latest release: v1.0.0 (newer than 4.7.1; version numbers start again) — [CHANGELOG.md](CHANGELOG.md) · [release notes](docs/RELEASE_NOTES.md).
Design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · brief: [docs/SPEC.md](docs/SPEC.md) · audit: [docs/FINAL_AUDIT.md](docs/FINAL_AUDIT.md).
Rebuild of ArCoN v2.5 ([MrFedai/ArCoN](https://github.com/MrFedai/ArCoN), kept in `legacy/v2.5/`) and FAI_LinOP v3.1.0:
[docs/MIGRATION.md](docs/MIGRATION.md). License: [MIT](LICENSE).
