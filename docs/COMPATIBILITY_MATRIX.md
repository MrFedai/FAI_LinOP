# Compatibility matrix — FAI_LinOP v4.0.0

**State at M9 (2026-11-29): the core foundation, system detection (M2), the package abstraction (M3), the profile schema, D35 resolver and dotfile manager (M4), the terminal, shell and font modules (M5), the desktop + monitor modules (M6: GNOME, Hyprland, KDE, XFCE, generic; Mutter / Hyprland / kscreen / xrandr monitor back-ends) application selection + install (M7), the security modules (M8a: tools, scans, firewall, hardening, SSH, Hardened Mode, BlackArch) the gaming modules (M8b: GPU drivers, modeset, compatibility report, gaming apps, GameMode) and the debloat + optimisation modules (M9: protected set, GNOME debloat, review, optimisation steps, cleanup) are UNIT TESTED (FakeRunner, `tmp_path`; see "Unit tests" below). Unit tests
are distribution-independent and change nothing on the machine, so every per-distribution cell is still NOT TESTED until the
M11 container runs.**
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
| BlackArch (Arch only by design) | SEC-014…SEC-018 | NOT TESTED | N/A (arch-specific) | N/A (arch-specific) | N/A (arch-specific) | N/A (arch-specific) | NOT TESTED (Arch-based only) |
| Gaming + GPU drivers | GAM-001…GAM-010 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Optimisation | OPT-001…OPT-010 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Debloat | DBL-001…DBL-004 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Snapshot, rollback, resume, restore | REC-009, REC-012…REC-015 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
| Smart Factory Reset | REC-001…REC-008 | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |

BlackArch, pacman keyring repair, reflector and multilib are Arch-only by design (rows say `arch-specific`); their non-Arch cells
read "N/A (arch-specific)" once the module exists and its `validate()` reports it — not before. M8a: `security.blackarch`
blocks every non-Arch family in `validate()` (UNIT TESTED, tests/unit/test_security_tools.py), so its row says so.

## Unit tests (distribution-independent)

Run with the devops `unit` job (`uv run pytest`, all files under `tests/`) on the development machine; the commands and results
are in `docs/PROGRESS.md`. These labels say nothing about a particular distribution.

| Area | Registry rows | Level | Evidence |
|---|---|---|---|
| CommandRunner / FakeRunner, subprocess confinement | SYS-020 | UNIT TESTED (M1) | tests/unit/test_runner.py, test_architecture.py |
| Module lifecycle + explicit registry | SYS-024 | UNIT TESTED (M1) | tests/unit/test_module_registry.py |
| Staged / batch / dry-run flows, reboot prompt | SYS-015, SYS-016 (mechanism), SYS-017, SYS-018, SYS-031 | UNIT TESTED (M1) | tests/unit/test_flow.py, test_cli.py |
| Profile load / save | SYS-023 | UNIT TESTED (M1) | tests/unit/test_profile.py |
| Journal + run state, per-file backup | REC-010, REC-011 | UNIT TESTED (M1) | tests/unit/test_journal_state.py, test_backup.py |
| Log, coloured output, progress, final summary | SYS-022, SYS-028, SYS-029, SYS-030 (partial) | UNIT TESTED (M1) | tests/unit/test_log.py, test_ui.py |
| Preflight (disk, network, sudo, speed), root refusal, Linux only | SYS-002, SYS-003, SYS-004, SYS-021, SYS-032, SYS-033 (partial) | UNIT TESTED (M1) | tests/unit/test_preflight.py, test_cli.py |
| Distribution detection: os-release fixtures (Arch, Debian 13, Ubuntu 24.04 / 26.04, Fedora, EndeavourOS, Manjaro, Mint, Pop!_OS, openSUSE = unknown, broken, missing), family + tier, package-manager consistency | SYS-006, SYS-007 | UNIT TESTED (M2) | tests/unit/test_detect_distro.py, test_detect_check.py |
| Session / desktop, container / VM / live detection (fake env, fake root, FakeRunner incl. missing `systemd-detect-virt`) | SYS-005, SYS-009, SYS-012 | UNIT TESTED (M2) | tests/unit/test_detect_session_virt.py |
| Hardware, GPU (vendor ids, NVIDIA open-module threshold 0x1E00), EDID monitors (fake sysfs, built EDID blobs) | SYS-010, SYS-011, DSP-001 (partial) | UNIT TESTED (M2) | tests/unit/test_detect_hardware.py |
| System header + `linop check` / `--check` report | SYS-014, SYS-019 (partial) | UNIT TESTED (M2) | tests/unit/test_detect_check.py, test_cli.py |
| CLI + menu shell, `main.py` | SYS-013, SYS-026 (main.py / entry point only) | UNIT TESTED (M1) | tests/unit/test_cli.py |
| Feature registry generator + no-drop check | SYS-025 | UNIT TESTED (M1) | tests/unit/test_features.py |
| Package providers (pacman, AUR, apt, dnf, flatpak) — parsers on recorded real-format output, commands, idempotency, dry run | SYS-008, SYS-034…SYS-038, SYS-046 | UNIT TESTED (M3) | tests/unit/test_package_parsers.py, test_package_providers.py, tests/fixtures/package/ |
| Mapping table (4 distros explicit, D28 groups / removals), unknown-name handling | SYS-039, SYS-040 | UNIT TESTED (M3) — names NOT VERIFIED against real repositories (scripts/verify_catalog.py runs in M11 containers) | tests/unit/test_package_mapping.py, test_verify_catalog.py |
| Third-party repo gate, multilib, BlackArch (ONE-WAY), keyring repair, stale lock, reflector, base deps; `-Scc` / gnupg scan | SYS-001, SYS-041…SYS-045 | UNIT TESTED (M3) | tests/unit/test_package_repos.py, test_package_manager.py, test_package_safety.py |
| Profile schema (unknown key / wrong type / invalid value with path + expectation), template ↔ schema, owner profile (D26), tomlkit round trip | CFG-005, CFG-006, SYS-023 | UNIT TESTED (M4) | tests/unit/test_profile_schema.py |
| D35 resolver: 4 distro columns × 38 requirements (native / Flatpak / fallback / unsupported), missing mappings reported, read-only presence probe, `linop check` preview | CFG-007…CFG-011, DSK-002 (resolution only), SYS-019 (partial) | UNIT TESTED (M4) — the resolution is data-driven; no real distro was probed | tests/unit/test_require_resolver.py |
| Dotfile manager (deploy / diff / capture, backup + journal before overwrite, dry run, idempotency) + D18 golden files + `configs/` sha256 lock | CFG-001…CFG-004, CFG-012, CFG-013 | UNIT TESTED (M4) — files written only under `tmp_path`; no real home, no dconf | tests/unit/test_dotfiles.py, tests/golden/test_golden.py |
| Terminator: package + configs/terminator/config byte-identical (diff, backup, symlink kept, idempotent), D35 dependency lines | TRM-001…TRM-007 | UNIT TESTED (M5) | tests/unit/test_terminal.py, tests/golden/test_golden.py |
| Kitty (kitty.conf only when absent, include block; theme pin pending), Alacritty (pinned alacritty-theme + tomlkit import), GNOME Terminal | TRM-007…TRM-010 (TRM-008 partial) | UNIT TESTED (M5) | tests/unit/test_terminal.py |
| Zsh + Oh-My-Zsh: pinned `git fetch` (no `curl \| sh`, ONE-WAY), plugins gated by their command, themes, managed `~/.zshrc` block (outside bytes kept, backup, idempotent, rollback), chsh only when needed | TRM-011…TRM-016 (TRM-016 partial) | UNIT TESTED (M5) | tests/unit/test_zsh.py |
| Fish / Bash Starship blocks, Starship package (Fedora COPR only with consent, Debian / Ubuntu reported), presets (user edits kept) | TRM-017…TRM-019 | UNIT TESTED (M5) | tests/unit/test_terminal.py |
| Font manager (fc-list / fc-match / fc-cache, Turkish + Unicode glyph check, Nerd Font only on demand), `50-linop-fallback.conf` (XML, alias + accept, managed file) | CFG-016 (font side), TRM-020…TRM-022 | UNIT TESTED (M5) | tests/unit/test_fonts.py |
| Every M5 module: lifecycle, dry run writes / executes nothing, unknown distro blocked, no `desktop/*` import (D12), menu wiring | TRM-*, CFG-016, SYS-016 (M5 questions) | UNIT TESTED (M5) | tests/unit/test_terminal.py, test_module_registry.py |
| GNOME: gno.conf rendered with D18 only (byte check vs repo), `dconf dump /` backup → scoped app-folders reset → `dconf load /` (stdin), key diff in the plan, read-back verify, idempotent re-run, rollback of exactly the touched keys; clipboard-indicator enable (owner Q2) incl. next-login fallback; D35 reports (adw-gtk3, Adwaita fonts, Chrome Flatpak favourite); wallpaper repo (D25) | DSK-001, DSK-002, DSK-024, CFG-014…CFG-032, CFG-016 (dconf half) | UNIT TESTED (M6a) — fake dconf / gsettings behind FakeRunner; no GNOME session | tests/unit/test_gnome.py |
| Hyprland: packages via mapping (no AUR), configs/hypr deploy with D18 #2 / #3 only, existing monitor block kept, owner-Q1 lines byte-identical + reported, polkit path / `$web` D35 reports, rollback | DSK-003, DSK-004, DSK-006…DSK-023, DSP-010 | UNIT TESTED (M6a) — files under `tmp_path` only; no Hyprland session | tests/unit/test_hyprland_desktop.py |
| Monitors (D13): max mode from the compositor (resolution / refresh first), identity matching, layout + first-run identity recording, verify + fallback, Mutter temporary → persistent (exact `busctl` call sequence), Hyprland live rules + generated block, rollback; no hard-coded rates (source scan), no D-Bus library | DSP-002…DSP-006, DSP-009, DSP-001 (active mode) | UNIT TESTED (M6a) — stateful fake Mutter / hyprctl behind FakeRunner; never a real bus or monitor | tests/unit/test_display.py, test_display_mutter.py, test_display_hyprland.py |
| `linop plan` shows desktop.gnome, desktop.hyprland, display.monitors (dry run, zero mutating commands); M6a registry gate | SYS-017, M6a rows | UNIT TESTED (M6a) | tests/unit/test_m6a_rows.py |
| Portable shortcut model ↔ gno.conf ↔ hyprland.conf (both read only), chord converters (GNOME / Hyprland / Qt / GTK), profile overrides | DSK-029 | UNIT TESTED (M6b) | tests/unit/test_shortcuts.py |
| KDE Plasma: kwriteconfig6 / plasma-apply-colorscheme sequences, kglobalshortcutsrc conflicts kept unless confirmed, idempotent, dry run, verify, rollback | DSK-026, DSK-030, DSK-031 (KDE) | UNIT TESTED (M6b) — partial: no Plasma session | tests/unit/test_kde.py |
| XFCE: xfconf-query sequences (shortcuts, xsettings, wallpaper), conflicts, uninitialised trees untouched, adw-gtk3 / Adwaita fallback (D35), verify, rollback | DSK-027, DSK-030, DSK-031 (XFCE) | UNIT TESTED (M6b) — partial: no XFCE session | tests/unit/test_xfce.py |
| ArCoN theme values from gno.conf, Hyprland GTK + Qt dark mode, catalog | DSK-031 | UNIT TESTED (M6b) | tests/unit/test_theme.py |
| Hyprland dark mode wired into desktop.hyprland: adw-gtk3 via mapping, gsettings color-scheme / gtk-theme only where they differ, idempotent re-run, dry run, rollback, untouched inside a GNOME session | DSK-031 (Hyprland) | UNIT TESTED (M6 wiring) — no Hyprland session | tests/unit/test_hyprland_desktop.py |
| Generic / unknown desktop: manual steps only, never a crash | DSK-028 | UNIT TESTED (M6b) | tests/unit/test_shortcuts_generic.py, test_m6b_rows.py (`linop plan`) |
| kscreen-doctor / xrandr back-ends of display.monitors: back-end choice per session (GNOME → mutter, Hyprland → hyprland, KDE → kscreen, other local X11 → xrandr, unknown → unsupported report), parsers on fixtures, EDID identity matching, read / apply / verify / fallback through display/select.py, rollback, dry run; kscreen persists itself, xrandr says the layout lasts until logout | DSP-007, DSP-008 | UNIT TESTED (M6b + M6 wiring) — stateful fakes behind FakeRunner; no Plasma session, no X server | tests/unit/test_display.py, test_display_kscreen.py, test_display_xrandr.py |
| Application catalog (data/apps.toml: 12 categories, every app resolved on arch / debian / ubuntu / fedora or unavailable with a reason, D28 presets exact), selection (presets, single toggle, base locked, profile round trip), queue de-dup, custom list (pacs.txt) | APP-001…APP-007, APP-014, APP-016, APP-018 | UNIT TESTED (M7) — resolution is data-driven; no real repository was queried | tests/unit/test_apps_catalog.py |
| apps.install: rich checklist (ConsoleUI stream), third-party approvals saved in the profile, plan per distro (pacman / apt / dnf / AUR / Flatpak; unavailable reported), installed skipped, sizes + dependencies, batch → per-package retry, failed repo step isolation, services (libvirtd / anydesk) + rollback, staged flow saves answers, `linop apply` takes the profile, dry run | APP-001…APP-007, APP-014…APP-019 | UNIT TESTED (M7) — FakeRunner package managers and systemctl; nothing was installed | tests/unit/test_apps_module.py, test_m7_rows.py |
| Security tools: 9 categories (apps.toml, logical ids only), plan per distro (arch-audit / debsecan unavailable reported), third-party tools listed separately and gated, category picker, dashboard rows; scans: freshclam → clamscan, --propupd → --check, lynis, CVE audit per family (arch-audit / debsecan / dnf updateinfo / unsupported), output in the log, dry run scans nothing | SEC-001, SEC-002, SEC-004, SEC-005, SEC-007, SEC-019 | UNIT TESTED (M8a) — FakeRunner; nothing installed or scanned | tests/unit/test_security_tools.py |
| Firewall (ufw on Arch / Debian / Ubuntu, firewalld on Fedora; SSH allowed before enable), sysctl file + `sysctl --system` + previous values on rollback, update, firecfg, SSH drop-in (`sshd -t` before reload, revert on reject, KEY-ONLY typed confirmation + authorized key), OpenSnitch, USBGuard (policy before enable, USBGUARD typed confirmation), idempotent re-runs, dry run, rollback per step | SEC-003, SEC-006, SEC-008…SEC-013 | UNIT TESTED (M8a) — files only under `tmp_path`; no firewall, kernel, sshd or USB device touched | tests/unit/test_security_hardening.py |
| BlackArch: Arch only, pinned strap.sh checksum before run (mismatch aborts, no pin = never run), ONE-WAY in the summary, multilib + prerequisites, full / core without `--overwrite`, explicit removal list; APP-004 cyber preset skipped with BlackArch full; `linop check` security summary (no sudo) | SEC-014…SEC-018, SEC-020, APP-004 | UNIT TESTED (M8a) — strap.sh never downloaded or run | tests/unit/test_security_tools.py, test_m8a_rows.py |
| Gaming drivers: Arch / Debian / Ubuntu / Fedora × NVIDIA / AMD / Intel plans, hybrid (one step + yes per vendor), NVIDIA by generation (open / open-dkms / AUR 580xx legacy / none for Kepler), driver in use kept, every driver step / multilib / AUR / RPM Fusion / Debian non-free its own yes for this run only (unattended → skipped with the reason), Debian sources never edited, ubuntu-drivers recommendation, modeset check + linop drop-in + initramfs per distro + rollback, compatibility report (Vulkan ICD, Secure Boot, 32-bit), no desktop import, dry run, idempotent re-run | GAM-001, GAM-003…GAM-005, GAM-008, GAM-010 | UNIT TESTED (M8b) — fake GPUs and sysfs under `tmp_path`; no driver installed, no kernel module or initramfs touched | tests/unit/test_gaming_drivers.py |
| Gaming apps + GameMode: [gaming] items picker (sources asked after the selection), Steam / Heroic Flathub outside Arch (D22), multilib / AUR gating, lib32 split note, ~/.config/gamemode.ini governor (keeps the file, diff, backup, rollback), gamemode group add + rollback only where it exists, profile section, dry run, idempotent re-run | GAM-001, GAM-002, GAM-006, GAM-007, GAM-009 | UNIT TESTED (M8b) — FakeRunner; nothing installed, no group changed | tests/unit/test_gaming_setup.py, test_m8b_rows.py |
| Debloat: protected set (static per family + D19 list + running kernel / active desktop / display manager / login shell / session processes detected through owner queries), GNOME catalogue per distro (pacman -Rs, apt-get remove without --autoremove, dnf remove), dependency impact (pacman -Rsp, apt-get -s remove, dnf --assumeno) shown, unknown or protected-touching impact refused, apply re-check, reinstall command journaled, read-only package / service / startup review, dry run, idempotent re-run | DBL-001…DBL-004 | UNIT TESTED (M9) — FakeRunner; nothing removed | tests/unit/test_debloat.py, test_m9_rows.py |
| Optimisation + cleanup: leveled catalogue (what / why / risk / reversible enforced), fstrim.timer, journald drop-in, power-profiles-daemon (Arch / Debian / Ubuntu) vs tuned (Fedora) with TLP conflict, ZRAM drop-in + zram-generator per distro, Bluetooth AutoEnable with backup, ananicy-cpp Arch only (unsupported elsewhere), upgrade lines, read-only boot / network / disk / memory reports, orphans listed + protected filtered, cache keep-3 (never -Scc), staging leftovers, rollback per reversible step | OPT-001…OPT-010 | UNIT TESTED (M9) — FakeRunner, fake root under `tmp_path`; no unit, file or package touched | tests/unit/test_optimize.py, test_m9_rows.py |
| `setup.sh` run, CI on GitHub | SYS-026, SYS-027 | NOT TESTED (syntax / content checks only) | lint job (`bash -n`), tests/unit/test_architecture.py |

## Desktop and hardware (VM / native only)

| Area | GNOME (Wayland) | Hyprland | KDE Plasma | XFCE (X11) | Owner machine (Arch, NVIDIA, 2–3 monitors, D20) |
|---|---|---|---|---|---|
| Settings / theme / dark mode | NOT TESTED | NOT TESTED (unit only, M6 wiring) | NOT TESTED (unit only, M6b) | NOT TESTED (unit only, M6b) | NOT TESTED |
| Shortcuts | NOT TESTED | NOT TESTED | NOT TESTED (unit only, M6b) | NOT TESTED (unit only, M6b) | NOT TESTED |
| Monitor modes (D13) | NOT TESTED | NOT TESTED | NOT TESTED (kscreen back-end unit only, M6 wiring) | NOT TESTED (xrandr back-end unit only, M6 wiring) | NOT TESTED |
| GPU drivers / gaming | — | — | — | — | NOT TESTED |
| USBGuard / OpenSnitch | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED |
