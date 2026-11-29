# Migration matrix — ArCoN v2.5 / FAI_LinOP v3.1.0 → FAI_LinOP v4.0.0

Status at M0: every row is **Planned** (nothing implemented yet; D32 removed the v3 code). Source of truth for status and
details: `fai_linop/data/features.toml`. This file is the human view of *how* each v2.5 feature moves; `docs/MIGRATION.md`
(M12) will be written from it.

**Action** (rule 1): keep (same intent / behaviour) · replace (same intent, new mechanism) · fix (v2.5 behaviour is a bug or
unsafe — rule 2, not ported as-is) · new · removed (with reason + replacement) · deferred (with reason).
**Reversible:** yes · partial · no · one-way (D16) · n/a.

## 1. ArCoN features F01–F33

| F | v2.5 feature (setup.sh lines) | Action | v4 behaviour | Target module | Rows | M | Reversible |
|---|---|---|---|---|---|---|---|
| F01 | stale pacman lock (19-29) | fix | ask; refuse while pacman runs | package/pacman.py | SYS-001 | M3 | n/a |
| F02 | internet check (33-39) | fix | real check, once before the first mutating module | core/preflight.py | SYS-002 | M1 | n/a |
| F03 | disk ≥ 10 GB (41-49) | keep | same | core/preflight.py | SYS-003 | M1 | n/a |
| F04 | sudo check (51-57) | keep | same | core/preflight.py | SYS-004 | M1 | n/a |
| F05 | Live-USB detection (61-74, commented) | fix | active warning | detect/virt.py | SYS-005 | M2 | n/a |
| F06 | OS detection (77-84) | fix | parse os-release, ID_LIKE, derivatives experimental, Fedora supported, unknown → report | detect/distro.py | SYS-006, SYS-007 | M2 | n/a |
| F07 | package manager (86-96) | replace | explicit provider registry; no `apt-get update` at detection | package/base.py | SYS-008, SYS-034, SYS-036 | M3 | n/a |
| F08 | 5 package groups, 76 names (98-135) | replace | D28: 7 groups + recovery + optimisation, 70 kept, 6 removed, per-distro mapping | data/packages.toml | SYS-039, APP-001…APP-013, OPT-005, REC-014 | M3 / M7 | partial |
| F09 | main menu (139-305) | replace | numbered menu (brief §8) + staged flow (D30) | ui/menu.py, core/flow.py | SYS-013, SYS-015 | M1 | n/a |
| F10 | Smart Factory Reset (157-296) | fix | D19: explicit lists, protected list for configs too, verified backup incl. `dconf dump /`, typed `CLEAN`, no `dconf reset -f /` | recovery/reset.py | REC-001…REC-008 | M10 | partial |
| F11 | resume (307-325, never worked) | fix | journal-driven, idempotent | recovery/resume.py | REC-009 | M10 | n/a |
| F12 | GPG / keyring reset every run (331-377) | fix | opt-in repair; no gnupg wipe; pacman.conf backup | package/pacman.py | SYS-042 | M3 | no |
| F13 | reflector (389-458) | keep | + mirrorlist backup | package/pacman.py | SYS-043 | M3 | yes |
| F14 | speed test (460-478) | keep | + slow warning | core/preflight.py | SYS-032 | M1 | n/a |
| F15 | yay-bin build (490-498) | keep | temp dir; PKGBUILD review | package/aur.py | SYS-035 | M3 | yes |
| F16 | deps + upgrade (379-388, 484-489) | fix | full upgrade, no partial window | package/* | SYS-044 | M3 | no |
| F17 | GNOME settings (509-555) | keep | D8 byte-identical + D18; dconf dump backup; D35 deps | desktop/gnome.py | DSK-001, DSK-002, CFG-008, CFG-012…CFG-032 | M4 / M5 / M6a | yes |
| F18 | GNOME debloat (556-574) | keep | explicit list, impact shown | debloat/gnome.py | DBL-001 | M9 | partial |
| F19 | gaming + GPU (580-659) | fix | no GNOME coupling (D12), detected GPU, confirmed drivers, distro-aware | gaming/* | SYS-011, SYS-045, GAM-001…GAM-008 | M2 / M3 / M8b | partial |
| F20 | package engine (665-958) | keep / fix | batch install, per-package result, preview with sizes; unknown names reported, not sent to AUR | apps/*, package/mapping.py | SYS-040, APP-014, APP-016…APP-019 | M3 / M7 | partial |
| F21 | BlackArch manager (960-1067) | fix | ONE-WAY strap.sh with checksum, key check, no `--overwrite '*'`, pacman.conf backup | security/blackarch.py | SEC-014…SEC-018 | M8a | one-way / partial |
| F22 | Hyprland + installers (1073-1201) | keep / deferred | own config only (D24); installers deferred (D16); official packages via pacman; nautilus added | desktop/hyprland.py | DSK-003…DSK-023, DSP-005, DSP-010 | M6a | yes / one-way |
| F23 | Terminator + wallpapers (1207-1220) | keep / replace | D10 diff + backup; wallpapers from private repo (D25), default solid black | terminal/terminator.py, desktop/theme.py | TRM-001, DSK-024, DSK-025 | M5 / M6a | yes |
| F24 | terminal + theme (1225-1322) | fix | verified theme sources, never overwrite configs | terminal/* | TRM-007…TRM-010 | M5 | yes |
| F25 | shell, OMZ, Starship, Nerd Font (1324-1473) | fix | pinned clones, no `curl \| sh`, `.zshrc` diff + backup, D35 font | terminal/*, fonts/* | TRM-011…TRM-020 | M5 | partial |
| F26 | security tools + dashboard (1479-1595) | fix | distro-aware; first-run freshclam / rkhunter baseline | security/tools.py | SEC-001, SEC-002, SEC-004, SEC-005, SEC-020 | M8a | partial |
| F27 | optimisation steps (1492-1580) | fix | install ufw / zram-generator; firejail opt-in; cleanup listed | optimize/*, security/* | OPT-001…OPT-005, SEC-003, SEC-006 | M8a / M9 | yes |
| F28 | security scans (1596-1640) | keep | opt-in, read-only | security/scan.py | SEC-007 | M8a | n/a |
| F29 | hardening (1642-1723) | fix | `99-linop-security.conf`, sshd drop-in + `sshd -t`, typed confirmation for password auth | security/hardening.py, security/ssh.py | SEC-008…SEC-011 | M8a | yes |
| F30 | Hardened Mode (1725-1783) | fix | decoupled from F29; USBGuard typed confirmation | security/hardened.py | SEC-012, SEC-013 | M8a | yes |
| F31 | final summary (1787-1843) | fix | from the journal, truthful | ui/report.py | SYS-030 | M1 | n/a |
| F32 | cleanup (1849-1875) | fix | no `-Scc` default; orphans listed | optimize/cleanup.py | OPT-006…OPT-008 | M9 | no |
| F33 | reboot prompt (1877-1885) | fix | only when needed | cli.py | SYS-031 | M1 | n/a |

## 2. v3.1.0 rows not in F01–F33

| v3.1.0 row | Feature | Action in v4 | Rows | M |
|---|---|---|---|---|
| F22b | Hyprland theme installers | deferred (D24, D16) | DSK-005 | M6a |
| F34 | libvirtd / AnyDesk services | keep | APP-015 | M7 |
| F35 | per-module questions saved to the profile | keep (now inside the D30 staged flow) | SYS-016 | M1 |
| F36 | Firejail `firecfg` (dead in v2.5) | v3: N-A → v4: opt-in, off by default (D23) | SEC-006 | M8a |
| N1 | monitor mode + layout (D13) | new | DSP-001…DSP-006, DSP-009 | M2 / M6a |
| N2 | dotfile capture / diff (D10) | new | CFG-002, CFG-003 | M4 |
| N3 | wizard → summary → confirm (D14) | replaced by staged flow (D30) + batch `apply` | SYS-015, SYS-017, SYS-023 | M1 |
| N4 | dry run for every action | new | SYS-018 | M1 |
| N5 | rollback (snapshot / file backup) | new | REC-010…REC-013 | M1 / M10 |

v3.1.0 code itself is not migrated: D32 restarted `dev`. Ideas, tests and bug knowledge may be reused; a copied file states why in
its commit (D32). The v3.0 `data/packages.catalog` and `data/optimizations.catalog` are reusable only after re-verification (D17).

## 3. Packages (D28)

| v2.5 name (group) | v4 logical id | v4 group | Row |
|---|---|---|---|
| git curl wget unzip zip man-db man-pages ntfs-3g dosfstools (essentials) | same | base (always) | APP-001 |
| vim neovim code google-chrome telegram-desktop vlc btop fastfetch planify (essentials), firefox (media), localsend-bin (essentials) | same, `localsend` | essentials | APP-002 |
| libreoffice-fresh blender discord gimp obsidian kdenlive inkscape audacity easyeffects spotify obs-studio shortwave, losslesscut-bin, upscayl-bin (media) | same, `losslesscut`, `upscayl` | media | APP-003 |
| nmap metasploit masscan wireshark-qt aircrack-ng burpsuite gobuster hashcat hydra john sqlmap nikto ghidra radare2 bettercap exploitdb (cyber) | same | cyber | APP-004 |
| anydesk-bin rustdesk-bin (remote), remmina freerdp (cyber) | `anydesk`, `rustdesk`, remmina, freerdp | remote | APP-005 |
| openvpn wireguard-tools networkmanager-openvpn torbrowser-launcher proton-vpn-gtk-app (remote), riseup-vpn (essentials), onionshare metadata-cleaner (power) | same | privacy | APP-006 |
| virt-manager qemu-desktop bleachbit converseen clapgrep, devtoys-bin (power) | same, `devtoys` | power | APP-007 |
| timeshift (essentials) | timeshift | recovery module | REC-014 |
| ananicy-cpp (power) | ananicy-cpp | optimisation module | OPT-005 |
| x11vnc · stacer · stirling-pdf · pinokio · flameshot · switcheroo | — | removed (reasons in the rows) | APP-008…APP-013 |
| pacs.txt (`cmake`) | `packages.custom_file` / `packages.extra` | user list | APP-014 |

Per-distro names: M3 (`data/packages.toml`). Nothing is guessed in M0.

## 4. Prompts → v4 interaction (D7: CLI compatibility not required)

| v2.5 prompt (lines) | v4 |
|---|---|
| main menu `Select [1-3]` (150) | `linop` numbered menu; `linop reset`; `0` exit |
| reset y/n + type `CLEAN` + uninstall + GNOME/shell reset (163-279) | `linop reset`: one plan listing every path / package, typed `CLEAN` |
| resume (318) | `linop resume` |
| "Update Base System (Mirrors/Keyrings)" (331) | base-system module: questions for mirrors and (opt-in) keyring repair |
| GNOME settings / debloat (509, 557) | desktop module (GNOME) / debloat module |
| gaming + GPU `select` (582, 597) | gaming module; GPU detected, drivers confirmed |
| package module + 4 group prompts + pacs.txt + proceed (665-842) | applications module: checklist (groups preselected from the profile) → preview → confirm |
| BlackArch menu loop (962-1066) | security module, BlackArch section (enable / install / remove) |
| Hyprland + theme `select` + nano (1073-1185) | desktop module (Hyprland, own config); installers deferred |
| restore configs (1207) | dotfiles: `linop dotfiles deploy` (diff + backup) |
| terminal / theme / shell / zsh theme / Starship (1225-1444) | terminal module questions (saved to the profile) |
| security, scans, hardening, password auth, hardened mode (1479-1747) | security module, every part opt-in (D23); typed confirmation for SSH password auth and USBGuard |
| cleanup (1851) | optimisation module, cleanup questions |
| reboot (1879) | only when an applied action needs it |

## 5. Paths and files (D29)

| v2.5 | v4 |
|---|---|
| `~/.arcon_progress.log` (never written) | `~/.local/state/linop/runs/<run-id>/journal.jsonl` |
| `~/arcon_backup_<epoch>/` | `~/.local/state/linop/runs/<run-id>/backup/` |
| `~/.config/hypr.bak_<epoch>` | per-file backup in the run directory |
| `/etc/ssh/sshd_config` edited by `sed` (+ `.bak`) | `/etc/ssh/sshd_config.d/10-linop.conf` |
| `/etc/sysctl.d/99-security.conf` | `/etc/sysctl.d/99-linop-security.conf` |
| `/tmp/gno_final.conf` | private temp file, removed after load |
| `~/Pictures/wallp/` from the public repo | `~/Pictures/wallp/` cloned from the private repo (optional, D25) |
| Ax-Shell `colors.conf` for hyprlock | `~/.config/hypr/linop-colors.conf` when Ax-Shell is absent (D18 #3) |
| — | `~/.config/fontconfig/conf.d/50-linop-fallback.conf` (D34e) |
| `strap.sh`, `yay-bin/`, installer clones in CWD / `~` | temp directories, removed by the action |

## 6. Removed and deferred (never silently dropped)

| Row | What | Why | Replacement |
|---|---|---|---|
| APP-008 | x11vnc | X11-only, owner on Wayland (D28) | GNOME Remote Desktop; remote group |
| APP-009 | stacer | overlaps btop / bleachbit / optimisation (D28) | APP-002, APP-007, OPT-* |
| APP-010 | stirling-pdf | web service (D28) | `packages.extra` |
| APP-011 | pinokio | niche, heavy (D28) | `packages.extra` |
| APP-012 | flameshot | owner: GNOME screenshot UI on Alt+T (D28) | CFG-029 |
| APP-013 | switcheroo | owner: duplicate of converseen (D28) | APP-007 |
| DSK-025 | wallpapers in the public repo | D25 (licensing) | DSK-024, solid black default |
| DSK-005 | Hyprland theme installers | D24 (deferred), ONE-WAY (D16) | DSK-004 |
