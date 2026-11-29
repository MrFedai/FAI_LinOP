# Compatibility matrix — FAI_LinOP v4.0.0

**State at M0 (2026-11-29): nothing is implemented, so nothing is tested. Every cell is NOT TESTED.**
Cells change only with evidence from a run (command + output in `docs/PROGRESS.md`), labelled with the highest level actually
run (rule 3): UNIT TESTED · INTEGRATION TESTED (container) · VM TESTED · NATIVE TESTED · NOT TESTED. "Unsupported" or "N/A" is
written only when a registry row says so with a reason. Containers never validate hardware, GPU, monitors, gaming or desktop
behaviour. The v3.1.0 results (old code, removed by D32) do not carry over.

Targets (D34j): Arch (rolling) · Debian 13 · Ubuntu 24.04 LTS · Ubuntu 26.04 LTS · current Fedora · known derivatives
"experimental" (D31). Unknown Linux → compatibility report; non-Linux → "Linux only".

| Area | Registry rows | Arch | Debian 13 | Ubuntu 24.04 | Ubuntu 26.04 | Fedora | Derivatives |
|---|---|---|---|---|---|---|---|
| Core: runner, flow, profile, journal, backup, log, CLI | SYS-013…SYS-033, REC-010, REC-011 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Preflight | SYS-002…SYS-005, SYS-032, SYS-033 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Detection (distro, session, hardware, GPU, virt) | SYS-006…SYS-012, SYS-014, SYS-019 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Monitor detection (EDID) | DSP-001 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Package providers + mapping | SYS-001, SYS-008, SYS-034…SYS-046 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Dotfile manager (deploy / capture / diff, D18 golden) | CFG-001…CFG-004, CFG-012, CFG-013 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Profile + D35 resolver | CFG-005…CFG-011, DSK-002 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Terminator | TRM-001…TRM-006 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Kitty / Alacritty / GNOME Terminal | TRM-007…TRM-010 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Zsh + Oh-My-Zsh + plugins + themes | TRM-011…TRM-016 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Fish / Bash / Starship | TRM-017…TRM-019 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Fonts + fontconfig fallback | CFG-016, TRM-020…TRM-022 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| GNOME settings + dark mode | DSK-001, CFG-014…CFG-032 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Hyprland (install + own config) | DSK-003…DSK-023 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Monitor modes + layout (Mutter, Hyprland) | DSP-002…DSP-006, DSP-009, DSP-010 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Wallpaper repo | DSK-024 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| KDE / XFCE / generic + shortcuts model | DSK-026…DSK-031, DSP-007, DSP-008 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Applications (catalog, groups, install, services) | APP-001…APP-019 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Security tools, scans, firewall, sysctl, SSH | SEC-001…SEC-011, SEC-019, SEC-020 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Hardened Mode (OpenSnitch, USBGuard) | SEC-012, SEC-013 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| BlackArch (Arch only by design) | SEC-014…SEC-018 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Gaming + GPU drivers | GAM-001…GAM-010 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Optimisation | OPT-001…OPT-010 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Debloat | DBL-001…DBL-004 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Snapshot, rollback, resume, restore | REC-009, REC-012…REC-015 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Smart Factory Reset | REC-001…REC-008 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |

BlackArch, pacman keyring repair, reflector and multilib are Arch-only by design (rows say `arch-specific`); their non-Arch cells
will read "N/A (arch-specific)" once the module exists and its `validate()` reports it — not before.

## Desktop and hardware (VM / native only)

| Area | GNOME (Wayland) | Hyprland | KDE Plasma | XFCE (X11) | Owner machine (Arch, NVIDIA, 2–3 monitors, D20) |
|---|---|---|---|---|---|
| Settings / theme / dark mode | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Shortcuts | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Monitor modes (D13) | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| GPU drivers / gaming | — | — | — | — | NOT TESTED |
| USBGuard / OpenSnitch | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
