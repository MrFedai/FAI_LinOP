# FAI_LinOP v4.0.0 — Development roadmap

One release, **v4.0.0** (D33). Milestones M0–M12 = brief phases 0–12 (the brief's v0.1.0…v1.0.0 are names only). Continuous mode:
no owner approval between milestones; STOP only for a genuinely new trade-off. One Conventional commit per milestone
(`feat(mN): …`; M0 `docs(m0): …`), a `docs/PROGRESS.md` report after each, tag only at the end and only by the owner.

Row lists come from `fai_linop/data/features.toml` (`milestone` field) at M0 — 224 rows. A row may be re-targeted later, never
dropped (D36).

## Gate for every milestone (CLAUDE.md)

1. Registry test green: no row dropped; this M's rows `Implemented` / `Tested`, or `Partially Supported` / `Unsupported` /
   `Deferred` with a reason (and replacement where relevant).
2. All earlier tests green; unit tests never change the real system (FakeRunner, `tmp_path`).
3. `docs/FEATURE_REGISTRY.md` regenerated; `docs/COMPATIBILITY_MATRIX.md` updated only with tests actually run.
4. No placeholders: `NotImplementedError` / `TODO` only on a `Partially Supported` row with a reason.
5. Registry compared against the ArCoN inventory (F01–F33) and the v3.1.0 rows (F01–F36, F22b, N1–N5).
6. Report in `docs/PROGRESS.md` (brief §13 format + CLAUDE.md reporting format).

## M0 — Audit and plan (this milestone)

Deliverables: `SOURCE_AUDIT.md`, `FEATURE_REGISTRY.md`, `MIGRATION_MATRIX.md`, `ARCHITECTURE.md`, `DEVELOPMENT_ROADMAP.md`,
`COMPATIBILITY_MATRIX.md`, `fai_linop/data/features.toml`. No code. Gate: features.toml parses with `tomllib`; F01–F33 all
referenced; every row has a milestone and the 12 brief fields; FEATURE_REGISTRY.md rows = features.toml rows; `lint` green.

## M1 — Core foundation (24 rows)

Rows: SYS-002, SYS-003, SYS-004, SYS-013, SYS-015, SYS-016, SYS-017, SYS-018, SYS-020, SYS-021, SYS-022, SYS-023, SYS-024,
SYS-025, SYS-026, SYS-027, SYS-028, SYS-029, SYS-030, SYS-031, SYS-032, SYS-033, REC-010, REC-011

Scope: CommandRunner + FakeRunner, module lifecycle + registry, staged flow (D30) and batch / dry-run flows, profile load/save,
journal, per-file backup, log, preflight, root refusal, `cli.py` + menu shell, `main.py`, `setup.sh`, `pyproject.toml` / `uv.lock`,
CI, `core/features.py` (loader, FEATURE_REGISTRY.md generator, no-drop test).
Gate extras (brief phase 1): CLI starts; `main.py --dry-run` works and writes nothing; log file written; journal / state work;
no system change without explicit execution.

## M2 — System and distribution detection (10 rows)

Rows: SYS-005, SYS-006, SYS-007, SYS-009, SYS-010, SYS-011, SYS-012, SYS-014, SYS-019, DSP-001

Scope: os-release parsing (ID, ID_LIKE, version), derivatives "experimental", unknown Linux → compatibility report, non-Linux →
"Linux only"; session / desktop / display server; CPU, memory, storage, kernel; GPU; monitors by EDID identity; VM / container /
live system; system header; `--check`.
Gate extras: fixtures for Arch, Debian 13, Ubuntu 24.04 / 26.04, Fedora, a derivative, an unknown distro, a container; missing
utilities and permission errors never crash.

## M3 — Package manager abstraction (15 rows)

Rows: SYS-001, SYS-008, SYS-034, SYS-035, SYS-036, SYS-037, SYS-038, SYS-039, SYS-040, SYS-041, SYS-042, SYS-043, SYS-044,
SYS-045, SYS-046

Scope: providers pacman, AUR (yay / paru), apt (Debian family, one provider), dnf, flatpak; `data/packages.toml` filled and
verified per distro (all "mapping: M3" names of the registry); third-party repo isolation; Arch-only actions (lock, keyring repair,
reflector, multilib) with backups.
Gate extras: every logical id has a per-distro entry or an explicit `unavailable`; dry-run against real package managers in
containers where possible (INTEGRATION label only when run).

## M4 — Personal profile and settings migration (14 rows)

Rows: CFG-001, CFG-002, CFG-003, CFG-004, CFG-005, CFG-006, CFG-007, CFG-008, CFG-009, CFG-010, CFG-011, CFG-012, CFG-013, DSK-002

Scope: profile schema + template, `profiles/mrfedai.toml` (D26), D35 resolver + `data/requirements.toml`, dotfile manager
deploy / capture / diff, D18 substitutions, golden tests. Appearance dependencies (Adwaita Sans/Mono, Nerd Font, adw-gtk3,
clipboard-indicator) outside Arch = fallback + report, no download (owner 2026-11-29).
Gate extras: golden byte diff shows only D18 substitutions for gno.conf, hyprland.conf, hyprlock.conf; terminator and
hypridle byte-identical.

## M5 — Terminal, fonts and Zsh (priority) (23 rows)

Rows: CFG-016, TRM-001, TRM-002, TRM-003, TRM-004, TRM-005, TRM-006, TRM-007, TRM-008, TRM-009, TRM-010, TRM-011, TRM-012,
TRM-013, TRM-014, TRM-015, TRM-016, TRM-017, TRM-018, TRM-019, TRM-020, TRM-021, TRM-022

Scope: Terminator deploy, terminal choice + Kitty / Alacritty themes (verified sources, never overwrite), Zsh + OMZ (pinned
clone), plugins, themes, safe `.zshrc` edits, live `.zshrc` only via capture (D11), fish / bash + Starship (no `curl | sh`),
font manager, `50-linop-fallback.conf` (D34e).
Gate extras: idempotent re-run adds no duplicate lines; Turkish / Unicode glyph check in the font manager tests.

## M6a — Desktop: GNOME + Hyprland + monitors (49 rows)

Rows: CFG-014, CFG-015, CFG-017, CFG-018, CFG-019, CFG-020, CFG-021, CFG-022, CFG-023, CFG-024, CFG-025, CFG-026, CFG-027,
CFG-028, CFG-029, CFG-030, CFG-031, CFG-032, DSK-001, DSK-003, DSK-004, DSK-005, DSK-006, DSK-007, DSK-008, DSK-009, DSK-010,
DSK-011, DSK-012, DSK-013, DSK-014, DSK-015, DSK-016, DSK-017, DSK-018, DSK-019, DSK-020, DSK-021, DSK-022, DSK-023, DSK-024,
DSK-025, DSP-002, DSP-003, DSP-004, DSP-005, DSP-006, DSP-009, DSP-010

Scope: GNOME apply (dconf dump → load), Hyprland install + own config (installers stay Deferred, D24), wallpaper repo (D25),
D13 monitor modes via Mutter and the Hyprland block, layout in the profile, monitor rollback.
Needs owner answers first: **Q1** (hyprland.conf lines 46 / 49 / 319) and **Q2** (clipboard extension enable) — SOURCE_AUDIT §12.
Gate extras: GNOME / Hyprland behaviour is VM or NATIVE only; units cover plans and file output.

## M6b — Desktop: KDE + XFCE + portable shortcuts (8 rows)

Rows: DSK-026, DSK-027, DSK-028, DSK-029, DSK-030, DSK-031, DSP-007, DSP-008

Scope: portable shortcut model (test against gno.conf + hyprland.conf), conflict detection, KDE and XFCE adapters (dark theme,
shortcuts, fonts, monitors via kscreen / xrandr), generic manual instructions.

## M7 — Application selection and installation (19 rows)

Rows: APP-001, APP-002, APP-003, APP-004, APP-005, APP-006, APP-007, APP-008, APP-009, APP-010, APP-011, APP-012, APP-013,
APP-014, APP-015, APP-016, APP-017, APP-018, APP-019

Scope: declarative `data/apps.toml`, checklist (category + individual), D28 groups, custom package file, preview with sizes,
batch install with per-package results, Flatpak fallback marking (D22), services (libvirtd, anydesk). Removed packages stay as
`Removed` rows.

## M8a — Security (20 rows)

Rows: SEC-001, SEC-002, SEC-003, SEC-004, SEC-005, SEC-006, SEC-007, SEC-008, SEC-009, SEC-010, SEC-011, SEC-012, SEC-013,
SEC-014, SEC-015, SEC-016, SEC-017, SEC-018, SEC-019, SEC-020

Scope: everything opt-in (D23): tools, scans, UFW (SSH allowed first), sysctl drop-in, SSH drop-in + `sshd -t`, OpenSnitch,
USBGuard (typed confirmation), Firejail `firecfg` (opt-in), BlackArch manager (ONE-WAY strap.sh, D16), tool categories,
read-only security summary.

## M8b — Gaming (10 rows)

Rows: GAM-001, GAM-002, GAM-003, GAM-004, GAM-005, GAM-006, GAM-007, GAM-008, GAM-009, GAM-010

Scope: no desktop coupling (D12), GPU detection → explicit driver confirmation, distro-aware packages, multilib, GameMode config,
NVIDIA modeset audit, optional apps, compatibility report. NVIDIA path NATIVE-tested by the owner (D20).

## M9 — Debloat and optimisation (14 rows)

Rows: OPT-001, OPT-002, OPT-003, OPT-004, OPT-005, OPT-006, OPT-007, OPT-008, OPT-009, OPT-010, DBL-001, DBL-002, DBL-003,
DBL-004

Scope: optimisation catalog with levels and explanations, TRIM / Bluetooth / ZRAM / ananicy-cpp, cleanup without `-Scc` default,
listed orphan removal, GNOME bloat list, protected components, debloat pipeline (scan → plan → impact → dry run → confirm → log →
recovery). Items of OPT-010 not delivered become `Deferred` with a reason.

## M10 — Backup, recovery and resume (13 rows)

Rows: REC-001, REC-002, REC-003, REC-004, REC-005, REC-006, REC-007, REC-008, REC-009, REC-012, REC-013, REC-014, REC-015

Scope: snapshot (Btrfs / Snapper / Timeshift), rollback, journal-driven resume, restore + verification, Smart Factory Reset (D19:
explicit lists, protected list, verified backup with `dconf dump /`, typed `CLEAN`, no `dconf reset -f /`).

## M11 — Integration and compatibility (2 rows)

Rows: SYS-048, SYS-049

Scope: container matrix (Arch, Debian 13, Ubuntu 24.04 + 26.04, current Fedora), full flow runs where containers allow,
`COMPATIBILITY_MATRIX.md` filled from real results only; VM / native checklists for what containers cannot validate.

## M12 — Stable release documentation (3 rows)

Rows: SYS-047, SYS-050, SYS-051

Scope: README (screenshots), CHANGELOG 4.0.0, RELEASE_NOTES, INSTALL, TROUBLESHOOTING, MIGRATION (from `MIGRATION_MATRIX.md`),
FINAL_AUDIT. Release (`dev` → `main`, tag `v4.0.0`) is the owner's (D33, D34h).

## Dependencies between milestones

```text
M1 ─▶ M2 ─▶ M3 ─▶ M4 ─▶ M5 ─▶ M6a ─▶ M6b ─▶ M7 ─▶ M8a / M8b ─▶ M9 ─▶ M10 ─▶ M11 ─▶ M12
            │            └──────── M4 dotfile manager + D35 resolver feed M5, M6a, M6b
            └─ M3 mapping table feeds every package-installing milestone (M5…M10)
```
Journal and file backup arrive in M1 (every mutating module needs them); snapshot / rollback / resume / reset complete in M10.
