# Changelog

All notable changes to FAI_LinOP. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Test labels follow
`CLAUDE.md` rule 3; see `docs/COMPATIBILITY_MATRIX.md` for what was actually run where.

## v4.0.0: FAI_LinOP rebuild (2026-11-29)

Full rebuild (D32, D33) of FAI_LinOP, itself the successor of ArCoN v2.5 (Bash) and FAI_LinOP v3.1.0 (earlier Python line,
tag `v3.1.0`). Milestones M0–M11 are done; M12 is this documentation. Version number and tag are set at release closing by
the owner. Per-milestone evidence: `docs/PROGRESS.md`.

### Added
- **Core (M1):** `CommandRunner` (dry run, FakeRunner, timeouts, sudo per command, secret masking; the only place that calls
  `subprocess`), module lifecycle (`detect / validate / questions / plan / apply / verify / rollback`) with an explicit registry,
  staged flow (D30) and batch flow, TOML profile (read with `tomllib`, written with `tomlkit`), JSON-lines journal,
  per-file backup with sha256, rich console + JSON-lines log, preflight (disk, network, sudo, speed), `linop` CLI with a numbered
  menu, `main.py`, `setup.sh` (thin bootstrap: uv from PyPI), CI (lint + unit on Python 3.11–3.13).
- **Detection (M2):** distro / family / support tier (derivatives experimental), session, hardware, GPU, monitors by EDID
  identity, virtualisation and live-system warning; `linop check` compatibility report.
- **Packages (M3):** providers for pacman, AUR helper (PKGBUILD review), apt (Debian + Ubuntu), dnf and Flatpak; per-distro
  mapping table (official / AUR / Flatpak / unavailable, never guessed); third-party repository isolation; `scripts/verify_catalog.py`.
- **Profile and dotfiles (M4):** profile schema and template, `profiles/mrfedai.toml`, D35 dependency resolver
  (package → Flatpak → fallback → unsupported report), dotfile manager (`dotfiles deploy / diff / capture`) with D18
  substitutions only, diff always shown, golden tests.
- **Terminal, fonts, Zsh (M5):** Terminator (byte-identical config), Kitty, Alacritty, GNOME Terminal, Zsh + Oh-My-Zsh + plugins
  by pinned `git clone`, Fish, Bash, Starship, font manager and FAI_LinOP's own fontconfig fallback file.
- **Desktops and monitors (M6a/M6b):** GNOME (dark theme, keybindings, app folders from `gno.conf`), optional Hyprland (own
  config only), KDE Plasma, XFCE and a generic fallback with manual instructions, portable shortcut model, wallpaper from an
  optional private repo (default solid black), monitor layout and best mode per monitor through Mutter, Hyprland, kscreen, xrandr (D13).
- **Applications (M7):** catalog with 12 categories and the D28 package groups, selection checklist, custom list, services.
- **Security (M8a):** tools, scans, firewall (ufw / firewalld), sysctl and SSH hardening drop-ins, OpenSnitch and USBGuard
  (typed confirmation), BlackArch (Arch only, ONE-WAY); everything opt-in (D23).
- **Gaming (M8b):** Steam, Lutris, Heroic, Wine, GameMode, MangoHud; detected GPU and confirmed drivers; no desktop coupling (D12).
- **Optimisation and debloat (M9):** leveled optimisation catalogue, cleanup with orphans listed first, GNOME debloat with
  dependency impact and protected packages.
- **Recovery (M10):** snapshot hook (Snapper / Timeshift / Btrfs), `linop runs`, `linop rollback`, `linop resume`,
  Smart Factory Reset (`linop reset`, D19).
- **Integration (M11):** container matrix in CI (Arch, Debian 13, Ubuntu 24.04, Ubuntu 26.04, Fedora): bootstrap, check,
  plan, real apply, second apply = no change, rollback, reset dry run, catalog check; `docs/TESTING.md`, honest
  `docs/COMPATIBILITY_MATRIX.md`.
- **Feature registry (D36):** `fai_linop/data/features.toml` (224 rows) with generated `docs/FEATURE_REGISTRY.md` and a no-drop test.
- **Documentation (M12):** README, install guide, troubleshooting, migration guide, release notes, final audit, architecture
  (SYS-050, SYS-051).

### Changed
- New CLI (D7): `linop [menu|plan|apply|check|dotfiles|runs|rollback|resume|reset]`; v2.5 / v3.1.0 commands are not compatible.
- Interaction is staged, one module at a time (D30); output is short by default, `-v` for tables.
- Package groups follow D28 (base always; essentials, media, cyber, remote, privacy, power); timeshift → recovery, ananicy-cpp → optimisation.
- Profile keys are module ids (`"terminal.zsh" = true`); see `docs/MIGRATION.md`.

### Removed
- Windows and macOS (D31): Linux only.
- Wallpapers from the public repo (D25); optional private repo `MrFedai/wallp`.
- Packages x11vnc, stacer, stirling-pdf, pinokio, flameshot, switcheroo (D28, reasons in the registry).
- v2.5 behaviours that were bugs or unsafe (rule 2): GPG wipe on every run, `pacman -Scc`, `dconf reset -f /`, config deletion
  that ignored the protected list.

### Deferred
- Hyprland third-party theme installers (Ax-Shell, HyDE, ML4W, JaKooLit) (D24, D16).
- README screenshots (SYS-047): the files in `configs/scrn/` show the ArCoN v2.5 wizard, so the README does not embed
  them; new ones come after the owner's native run.

### Known limitations
- GPU / NVIDIA, monitors, desktop sessions and gaming are NOT TESTED outside the owner's machine (D20); the owner's native
  checklist is in `docs/TESTING.md`.

[4.0.0]: https://github.com/MrFedai/FAI_LinOP/tree/dev
