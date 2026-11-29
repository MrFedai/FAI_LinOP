# Source audit — ArCoN v2.5 → FAI_LinOP v4.0.0 (M0)

| | |
|---|---|
| Milestone | M0 (brief phase 0), 2026-11-29 |
| Audited source | ArCoN v2.5 = tag `v2.5.0`; repository copy `legacy/v2.5/` + `configs/` |
| Prior documents checked | `git show v3.1.0:docs/{AUDIT,PRIOR_AUDIT,FEATURE_MATRIX,PACKAGE_REVIEW,PACKAGE_CATALOG}.md` (verified, not trusted — D17) |
| Registry | `fai_linop/data/features.toml` (224 rows) → `docs/FEATURE_REGISTRY.md` |
| Changes to the system | none (read-only audit; no sudo, no package install, no `linop` run) |
| Test label | NOT TESTED — M0 is documentation only |

## 0. Method and evidence

Everything below was read in full in this session: `legacy/v2.5/setup.sh` (1885 lines), `legacy/v2.5/README.md`,
`legacy/v2.5/pacs.txt`, `configs/gno.conf`, `configs/terminator/config`, `configs/hypr/{hyprland,hyprlock,hypridle,linop-colors}.conf`,
the file names of `configs/scrn/` and of ArCoN `wallp/` (from the `v2.5.0` tree), and the five v3.1.0 documents.

**Repository verification (brief phase 0, tasks 1–3).**

| Check | Command | Result |
|---|---|---|
| FAI_LinOP root | `git log --oneline -1` (worktree of `FAI_LinOP`, branch from `dev`) | `2d971c0 chore: dev baştan — v4.0.0 yeniden yapımı (D32)` |
| `legacy/v2.5/setup.sh` = ArCoN v2.5 | `git show v2.5.0:setup.sh \| sha256sum` vs `sha256sum legacy/v2.5/setup.sh` | both `242928d1…cdca01` |
| `legacy/v2.5/pacs.txt` | same | both `f0868465…14e6a` |
| `legacy/v2.5/README.md` | same | both `3b16673e…478e` |
| `configs/` unchanged since v2.5 (D8) | `git diff --stat v2.5.0 HEAD -- configs/` | only `configs/hypr/linop-colors.conf` added (9 lines, the D18 #3 fallback) |
| ArCoN is a separate, read-only repository | `~/Documents/ArCoN` | not written; listing it was outside this session's permissions, so `wallp/` names come from `git show v2.5.0:wallp/` (11 files) |

**Limitation.** The owner's private inventory note (F01–F33, §3 configuration dependencies, §4 catalog gaps) could not be opened
in this session (permission). Feature ids F01–F33 therefore follow v3.1.0 `docs/AUDIT.md` §2 — the same numbering — and every
line range was re-checked against `legacy/v2.5/setup.sh`. The §3 / §4 equivalents (sections 9 and 10 below) were rebuilt from the
configuration files themselves. Re-compare with the note at the M1 registry check.

## 1. Repository structure (ArCoN v2.5)

| Path | Content | v4 handling |
|---|---|---|
| `setup.sh` | the whole program, 1885 lines, 1 top-level helper (`ask_step`) + 4 helpers defined inside branches | ported by intent (registry), copy kept in `legacy/v2.5/` |
| `pacs.txt` | custom package list: `cmake` | APP-014 (`packages.custom_file`) |
| `configs/gno.conf` | dconf keyfile, 27 sections, 151 lines | D8 byte-identical + D18 #1 (CFG-012…CFG-032, DSK-001) |
| `configs/terminator/config` | ConfigObj, 35 lines | D8 (TRM-001…TRM-006) |
| `configs/hypr/hyprland.conf` / `hyprlock.conf` / `hypridle.conf` | Hyprland syntax, 319 / 89 / 27 lines | D8 + D18 #2, #3 (DSK-004…DSK-023, DSP-005, DSP-010) |
| `configs/scrn/scrn1…scrn10.png` | 10 README screenshots | SYS-047 (documentation only) |
| `wallp/` | 11 images: B.jpg, BladeRun.jpg, Jinx2.jpg, Katana.jpg, Khabib.jpg, Rmf.jpg, Scarlet.jpg, Throne.jpg, and_V1.jpg, and_V2.jpg, jinx.jpg (names only inspected) | removed from the public repo (D25): DSK-025 → DSK-024 |
| `README.md`, `LICENSE` | MIT | README claims checked in §2.3 |

Entry: `./setup.sh` from the repo root as the normal user; relative paths `configs/`, `wallp/`, `pacs.txt`; no flags, no env vars.

## 2. Verification of prior audits

### 2.1 v3.1.0 `AUDIT.md` (re-checked against the source)

| Claim | Result | Evidence |
|---|---|---|
| F01–F33 line ranges (§2) | CONFIRMED | every range re-read; registry `arcon` fields carry them |
| stray `END` | CONFIRMED | `setup.sh:75` (command-not-found, script continues) |
| internet check commented, "OK" printed | CONFIRMED | `:33-39` |
| resume never written | CONFIRMED | `:307-325` only reads / deletes `~/.arcon_progress.log`; `RESUME_ENABLED` unused |
| Firejail label mismatch | CONFIRMED | array `:1499` "Firejail (Sandbox All)" vs case `:1569` "Firejail (Sandbox Integration)" |
| gnupg + sync DB wiped every run | CONFIRMED | `:354-355` |
| gaming requires GNOME | CONFIRMED | `:580`, `:657-659` |
| `pacman -Scc` | CONFIRMED | `:1866` |
| Hyprland official packages through `yay` (N-03) | CONFIRMED | `:1094` `$AUR_MGR $install_list` |
| `hyprland.conf` Ax-Shell source "(commented)" (§3) | **PARTIALLY REFUTED** | line 12 is commented, **line 319 is active**: `source = ~/.config/Ax-Shell/config/hypr/ax-shell.conf` (new finding N-07) |
| Hardened Mode depends on F29 | CONFIRMED | `:1747-1782` sits inside the `if ask_step "Apply All Hardening Fixes"` block that closes at `:1783` |
| 76 packages in 5 groups | CONFIRMED | `:103-135`: 22 + 15 + 18 + 8 + 13 = 76 |
| BlackArch key fingerprint (S-02) | NOT VERIFIED | no network verification in M0 |
| Theme / installer URL status (HTTP 404s) | NOT RE-CHECKED | taken from AUDIT §7 (2026-09-24); re-check in M5 / not needed for deferred installers |

### 2.2 v3.1.0 `PRIOR_AUDIT.md` (17 findings)

All 17 findings were already verified in AUDIT §0.1; spot checks of #1, #3, #4, #5, #9, #10, #11, #13, #14, #15 against the
source in this session: CONFIRMED with the line numbers of AUDIT §0.1. #17 (wallpaper IP) remains PARTIAL (names only).

### 2.3 README claims vs code

| README claim | Code | Registry |
|---|---|---|
| "GPU auto-detect" (README:32, :96) | manual `select` `:597` | SYS-011 (replace) |
| "Resume System" (README:62, :116) | does not exist | REC-009 (fix) |
| "Built-in conflict resolution" (README:30, :63) | only BlackArch provider pre-install `:993-996` | SEC-016 |
| "Pre-flight: internet" (README:61) | check commented out | SYS-002 (fix) |
| one-line setup `sudo pacman … && ./setup.sh` (README:17) | Arch only | SYS-026 (replace with `setup.sh` + uv) |
| NVIDIA mkinitcpio note (README:55) | not automated | GAM-008 (audit only) |

### 2.4 v3.1.0 `FEATURE_MATRIX.md`, `PACKAGE_REVIEW.md`, `PACKAGE_CATALOG.md`

- FEATURE_MATRIX rows F01–F36, F22b, N1–N5 are all carried as `v3` references in the registry. Its "MIGRATED (UNIT)" labels
  describe the **old v3 code**, which D32 removed; nothing of it is claimed for v4 (all rows `Planned`).
- PACKAGE_REVIEW: the D28 decision table is reproduced in APP-001…APP-013, REC-014, OPT-005; 70 kept + 6 removed = 76 re-counted.
- PACKAGE_CATALOG: only Ubuntu 24.04 was ever verified (2026-09-24); Arch, Debian, Fedora and Flathub ids NOT VERIFIED. M3 must
  verify the mapping table per distro before it is trusted (D17).

### 2.5 New findings (this audit)

| ID | Finding | Evidence | Registry |
|---|---|---|---|
| N-07 | Active Ax-Shell source line in hyprland.conf; not covered by D18 | `hyprland.conf:319` | DSK-018, Q1 |
| N-08 | Menu bind with an empty key | `hyprland.conf:236` `bind = $mainMod, , exec, $menu` | DSK-011 |
| N-09 | polkit agent path is Arch-specific | `hyprland.conf:46` `/usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1` | DSK-007, Q1 |
| N-10 | hyprlock fonts (Iosevka Nerd Font, Bold, Bold Italic) never installed | `hyprlock.conf:36,53,68` | CFG-011, DSK-020 |
| N-11 | Hyprland deps never installed: nm-applet, polkit-gnome, brightnessctl, playerctl, wireplumber (`wpctl`), nautilus | `hyprland.conf:32,44,46,288-299`; `setup.sh:1078` | CFG-010 |
| N-12 | Optimisation step "Arch Cleanup" duplicates the final cleanup (orphans + `-Sc`) | `setup.sh:1574-1578` vs `:1854-1866` | OPT-004 |
| N-13 | `apt-get update` runs during OS detection, before the menu | `setup.sh:94` | SYS-008 |
| N-14 | `teamviewerd` hint although TeamViewer is never installed | `setup.sh:707-708` | APP-015 |
| N-15 | UFW default-deny without allowing SSH first | `setup.sh:1543-1545` | SEC-003 |
| N-16 | comment says `-i` removed, command still uses `clamscan -r -i` | `setup.sh:1624-1625` | SEC-007 |
| N-17 | Kitty `theme_slug` computed and unused; URL uses the display name | `setup.sh:1284-1286` | TRM-008 |
| N-18 | `bc` installed only for size arithmetic of the preview | `setup.sh:381`, `:807-832` | SYS-044 |
| N-19 | `workspace=2, monitor:HDMI-A-2` names a connector absent from the active monitor lines | `hyprland.conf:49` | DSP-010, Q1 |
| N-20 | gno.conf app folders list desktop ids of apps never installed or removed in D28 (stacer, x11vnc, pinokio, flameshot, Zoom, copyq) | `gno.conf:119-150` | CFG-031 |

## 3. Feature inventory F01–F33 (verified)

| F | Feature | setup.sh lines | Works in v2.5 | Registry rows |
|---|---|---|---|---|
| F01 | stale pacman lock removal | 19-29 | yes (silent `rm`) | SYS-001 |
| F02 | internet check | 33-39 | **no** | SYS-002 |
| F03 | disk ≥ 10 GB | 41-49 | yes | SYS-003 |
| F04 | sudo check | 51-57 | yes | SYS-004 |
| F05 | Live-USB detection | 61-74 | **no** (commented) | SYS-005 |
| F06 | OS detection (`. /etc/os-release`) | 77-84 | arch / debian / ubuntu | SYS-006, SYS-007 |
| F07 | package-manager selection | 86-96 | yes | SYS-008, SYS-034, SYS-036 |
| F08 | package groups (76 names) | 98-135 | Arch names only | SYS-039, APP-001…APP-013, OPT-005, REC-014 |
| F09 | main menu install / reset / exit | 139-305 | yes | SYS-013, SYS-015 |
| F10 | Smart Factory Reset | 157-296 | partially | REC-001…REC-008 |
| F11 | resume | 307-325 | **no** | REC-009 |
| F12 | GPG / keyring reset | 331-377 | destructive every run | SYS-042 |
| F13 | reflector mirror benchmark | 389-458 | yes, no backup | SYS-043 |
| F14 | Cloudflare speed test | 460-478 | yes | SYS-032 |
| F15 | yay-bin build | 490-498 | yes (builds in CWD) | SYS-035 |
| F16 | deps + system upgrade | 379-388, 484-489 | partial-upgrade window | SYS-044 |
| F17 | GNOME settings from gno.conf | 509-555 | partially (wallpaper missing) | DSK-001, DSK-002, CFG-008, CFG-012…CFG-032 |
| F18 | GNOME debloat | 556-574 | yes | DBL-001 |
| F19 | gaming: multilib, Steam, GameMode, GPU drivers | 580-659 | partially (manual GPU, GNOME coupling) | SYS-011, SYS-045, GAM-001…GAM-008 |
| F20 | package engine (groups, pacs.txt, preview, progress, AUR split) | 665-958 | Arch only | SYS-040, APP-014, APP-016…APP-019 |
| F21 | BlackArch manager | 960-1067 | partially | SEC-014…SEC-018 |
| F22 | Hyprland + 4 theme installers | 1073-1201 | partially | DSK-003…DSK-023, DSP-005, DSP-010 |
| F23 | restore Terminator config + wallpapers | 1207-1220 | yes, no backup | TRM-001, DSK-024, DSK-025 |
| F24 | terminal emulator + theme | 1225-1322 | themes mostly broken | TRM-007…TRM-010 |
| F25 | shell: zsh / OMZ / plugins / themes, fish, bash, Starship, Nerd Font | 1324-1473 | partially (`curl \| sh`) | TRM-011…TRM-020 |
| F26 | security tools + dashboard | 1479-1595 | Arch only | SEC-001, SEC-002, SEC-004, SEC-005, SEC-020 |
| F27 | optimisation steps | 1492-1580 | partially (ufw / zram never installed, firejail dead) | OPT-001…OPT-005, SEC-003, SEC-006 |
| F28 | security scans | 1596-1640 | yes | SEC-007 |
| F29 | hardening: update, sysctl, SSH | 1642-1723 | yes (no `sshd -t`) | SEC-008…SEC-011 |
| F30 | Hardened Mode (OpenSnitch + USBGuard) | 1725-1783 | partially (nested in F29) | SEC-012, SEC-013 |
| F31 | final summary | 1787-1843 | misleading | SYS-030 |
| F32 | cleanup: orphans, `-Scc`, strap.sh | 1849-1875 | Arch only | OPT-006…OPT-008 |
| F33 | reboot prompt | 1877-1885 | yes (always asks) | SYS-031 |

Evidence for "all 33 referenced": `grep -oE 'F(0[1-9]|[12][0-9]|3[0-3])' fai_linop/data/features.toml | sort -u | wc -l` → 33.

## 4. Menu branches and functions (setup.sh)

| Line(s) | Kind | Branch / prompt | Registry |
|---|---|---|---|
| 14-18 | function `ask_step` | y/n prompt used by every sector | SYS-015 |
| 150-305 | `read` + `case` | main menu: `1` install (153-156), `2` reset (157-296), `3` exit (297-300), `*` invalid (301-304) | SYS-013 |
| 163, 165-168 | ask_step + typed `CLEAN` | start reset | REC-001 |
| 204-224 | `case` | package → config-dir map, `*)` guesses `~/.config/<pkg>` | REC-005 |
| 243 | ask_step | uninstall packages | REC-006, REC-007 |
| 279 | ask_step | reset GNOME and shell | REC-008 |
| 318 | ask_step | resume (dead) | REC-009 |
| 331 | ask_step | Sector 1 base system (Arch 335-482, Debian 484-489, yay 490-498) | SYS-042, SYS-043, SYS-044, SYS-035, SYS-032 |
| 509 | ask_step | Sector 2A GNOME settings | DSK-001, DSK-002 |
| 557 | ask_step | GNOME debloat | DBL-001 |
| 580-582 | `if gnome_done` + ask_step | gaming mode (Arch only) | GAM-001, SYS-045 |
| 597-603 | `select` | GPU: Nvidia / AMD / Intel / Skip | SYS-011, GAM-003…GAM-005 |
| 623-628 | function `update_ui` | gaming progress bar | SYS-028 |
| 665, 681, 692, 703, 718, 735, 842 | ask_step | package module, media, cyber, remote, power, pacs.txt, proceed | APP-001…APP-019 |
| 862-905 | function `print_status_bar` | install progress + history | SYS-028 |
| 962-1066 | `while` + `read` + `case` | BlackArch menu `1` enable (979-1007), `2` install (1009-1043; sub-menu `1` full, `2` core, `3` back), `3` remove (1044-1055), `4` back (1057-1060), `*` invalid | SEC-014…SEC-018 |
| 1073 | ask_step | Sector 6 Hyprland (Arch only) | DSK-003, DSK-004 |
| 1114-1199 | `select` | theme: Ax-Shell, Hyprdots, ML4W, JaKooLit, Skip Theme (+ 4 "edit installer" ask_steps 1122, 1142, 1159, 1176) | DSK-005, DSK-004 |
| 1207 | ask_step | Sector 7 restore configs | TRM-001, DSK-024 |
| 1225 | ask_step | Sector 8 terminal & shell | TRM-007 |
| 1228-1241 | function `apply_starship_preset` | 4 presets + default | TRM-019 |
| 1251-1261 | `select` | terminal: Terminator, Kitty, Alacritty, Gnome-Terminal, Skip | TRM-007, TRM-010 |
| 1279-1294 | `select` | Kitty themes: Dracula, Nord, Gruvbox Dark, Tokyo Night, Cyberpunk, Skip | TRM-008 |
| 1302-1313 | `select` | Alacritty themes: Dracula, Nord, Gruvbox_Dark, TokyoNight, Omni, Skip | TRM-009 |
| 1336-1460 | `select` | shell: Zsh, Fish, Bash, Skip | TRM-011, TRM-017, TRM-018 |
| 1366-1375 | `read` + `case` | Zsh theme 1 agnoster (default), 2 robbyrussell, 3 bira, 4 powerlevel10k | TRM-014 |
| 1412, 1432 | `select` | Starship preset (fish / bash), duplicated | TRM-019 |
| 1462-1472 | block | Nerd Font check | TRM-020 |
| 1479 | ask_step | Sector 9 security & optimisations | SEC-001, OPT-001…OPT-004, SEC-003…SEC-006 |
| 1506-1524 | function `print_opt_bar` | optimisation progress | SYS-028 |
| 1531-1579 | `case` over `opt_steps` | TRIM, Bluetooth, UFW, ZRAM, ClamAV, rkhunter, Firejail (dead), Arch Cleanup | OPT-001, OPT-002, SEC-003, OPT-003, SEC-004, SEC-005, SEC-006, OPT-004 |
| 1600 | ask_step | security scans | SEC-007 |
| 1658, 1709 | ask_step | hardening, disable SSH password auth | SEC-008…SEC-011 |
| 1747 | ask_step | Hardened Mode | SEC-012, SEC-013 |
| 1790-1843 | report | final summary | SYS-030 |
| 1851 | ask_step | final cleanup | OPT-006…OPT-008 |
| 1879 | ask_step | reboot | SYS-031 |

## 5. Settings inventory (D8 — native formats, never converted)

| File | Group (lines) | Registry |
|---|---|---|
| gno.conf | background (1-8), screensaver picture (42-43) | CFG-013 |
| gno.conf | `USER_PLACEHOLDER` ×3 (5, 6, 43) | CFG-012 |
| gno.conf | input-sources (10-13) | CFG-014 |
| gno.conf | interface: dark theme, cursor, animations, hot corners, toolbar (15-28) | CFG-015 |
| gno.conf | interface fonts (21-26) | CFG-016 |
| gno.conf | notifications (30-32) | CFG-017 |
| gno.conf | peripherals keyboard + touchpad (34-38) | CFG-018 |
| gno.conf | screensaver lock-delay, session idle-delay (40-46) | CFG-019 |
| gno.conf | wm/keybindings (48-57) | CFG-020 |
| gno.conf | wm/preferences (59-63) | CFG-021 |
| gno.conf | mutter (65-67) | CFG-022 |
| gno.conf | nautilus/preferences (69-74) | CFG-023 |
| gno.conf | settings-daemon color / night light (76-78) | CFG-024 |
| gno.conf | media-keys (80-90) | CFG-025 |
| gno.conf | custom-keybindings/custom0 (92-95) | CFG-026 |
| gno.conf | shell favourites + power profile (97-101) | CFG-027 |
| gno.conf | shell/app-switcher (103-104) | CFG-028 |
| gno.conf | shell/keybindings (106-108) | CFG-029 |
| gno.conf | gtk file-chooser (110-112) | CFG-030 |
| gno.conf | app-folders + 7 folders (115-151) | CFG-031 |
| gno.conf | (missing) enabled-extensions for clipboard-indicator | CFG-032, Q2 |
| terminator | global_config (1-10) | TRM-002 |
| terminator | profile colours / transparency / palette (13-25) | TRM-003 |
| terminator | font `Adwaita Mono 10` (20) | TRM-004 |
| terminator | bells, cursor, scrollback, copy on selection (14-25) | TRM-005 |
| terminator | layout 600x900 (26-34) | TRM-006 |
| hyprland.conf | monitor lines (19-23) | DSP-005 (D18 #2) |
| hyprland.conf | programs (31-34) | DSK-006 |
| hyprland.conf | autostart (39-48) | DSK-007 |
| hyprland.conf | workspace → HDMI-A-2 (49) | DSP-010 |
| hyprland.conf | env cursor size (51-52) | DSK-008 |
| hyprland.conf | look and feel (84-188) | DSK-009 |
| hyprland.conf | input + gestures + device (196-220) | DSK-010 |
| hyprland.conf | binds: launchers (231, 234, 236, 237, 240) | DSK-011 |
| hyprland.conf | binds: window management (232, 235, 238-239, 246-249) | DSK-012 |
| hyprland.conf | binds: session / power (233, 241-243) | DSK-013 |
| hyprland.conf | binds: workspaces (252-281) | DSK-014 |
| hyprland.conf | binds: mouse (284-285) | DSK-015 |
| hyprland.conf | binds: media / brightness (288-299) | DSK-016 |
| hyprland.conf | window rules (312-315) | DSK-017 |
| hyprland.conf | Ax-Shell source (319) | DSK-018, Q1 |
| hyprlock.conf | colour source (1) | DSK-019 (D18 #3) |
| hyprlock.conf | background, input field, labels (4-76) | DSK-020 |
| hyprlock.conf | avatar image (78-89) | DSK-021 |
| hypridle.conf | general (1-5) | DSK-022 |
| hypridle.conf | listeners 150 / 300 / 330 / 1800 s (7-27) | DSK-023 |
| linop-colors.conf | fallback colours (v3 addition, D18 #3) | DSK-019 |

Owner values that must survive byte-identical (D8 acceptance): `color-scheme='prefer-dark'`, `gtk-theme='adw-gtk3-dark'`,
`font-name='Adwaita Sans 11'`, `monospace-font-name='Adwaita Mono 11'`, every keybinding in gno.conf 48-108, terminator
`background_color "#241f31"`, `background_darkness 0.56`, `background_type transparent`, `font Adwaita Mono 10`, the palette,
hyprland `$mainMod = ALT` and all binds.

## 6. Package inventory

Every name below appears in at least one registry row (checked by the one-off generator: 162 names, 0 missing).

| setup.sh list (lines) | Names | Registry |
|---|---|---|
| `PKG_ESSENTIALS` (103-109) | google-chrome man-db man-pages telegram-desktop localsend-bin code vim neovim git riseup-vpn vlc planify flameshot timeshift btop fastfetch wget curl unzip zip ntfs-3g dosfstools | APP-001, APP-002, APP-006, APP-012, REC-014 |
| `PKG_MEDIA` (112-115) | libreoffice-fresh blender discord firefox gimp obsidian kdenlive inkscape audacity easyeffects losslesscut-bin upscayl-bin spotify obs-studio shortwave | APP-002, APP-003 |
| `PKG_CYBER` (118-122) | nmap metasploit masscan wireshark-qt aircrack-ng burpsuite gobuster hashcat hydra john sqlmap nikto ghidra radare2 bettercap exploitdb remmina freerdp | APP-004, APP-005 |
| `PKG_REMOTE` (125-128) | anydesk-bin rustdesk-bin x11vnc openvpn wireguard-tools networkmanager-openvpn torbrowser-launcher proton-vpn-gtk-app | APP-005, APP-006, APP-008 |
| `PKG_POWER` (131-135) | onionshare metadata-cleaner virt-manager qemu-desktop ananicy-cpp bleachbit stacer pinokio stirling-pdf switcheroo converseen devtoys-bin clapgrep | APP-006, APP-007, APP-009…APP-011, APP-013, OPT-005 |
| `PROTECTED_PKGS` (187-198) | base base-devel linux linux-firmware sudo pacman yay systemd systemd-libs glibc networkmanager network-manager-applet wpa_supplicant wget curl git openssh vim nano neovim bluez bluez-utils kitty alacritty terminator gnome-terminal konsole xfce4-terminal bash zsh fish | DBL-003, REC-004 |
| reset config map (204-224) | hyprland hyprlock waybar kitty alacritty neovim vim code google-chrome discord wofi dunst mako ranger terminator rofi cava fastfetch btop | REC-005 |
| keyring (365) | archlinux-keyring | SYS-042 |
| base deps (381, 487) | bc git base-devel reflector · build-essential | SYS-043, SYS-044 |
| AUR helper (494) | yay-bin | SYS-035 |
| GNOME deps (518, 522, 528) | wl-clipboard gnome-shell-extension-clipboard-indicator adw-gtk-theme-git · adw-gtk-theme | CFG-008, DSK-002 |
| GNOME bloat (558) | gnome-tour gnome-weather gnome-maps gnome-contacts gnome-music epiphany | DBL-001 |
| gaming (593, 599-601) | steam gamemode lib32-gamemode · nvidia-utils lib32-nvidia-utils nvidia-settings · mesa lib32-mesa xf86-video-amdgpu vulkan-radeon · vulkan-intel | GAM-002…GAM-005 |
| pacs.txt | cmake | APP-014 |
| BlackArch (996, 1033-1035) | jdk17-openjdk jdk11-openjdk rust opencl-mesa · blackarch blackarch-webapp blackarch-networking blackarch-wireless | SEC-016, SEC-017 |
| Hyprland (1078) | hyprland hyprlock hypridle xdg-desktop-portal-hyprland kitty wofi waybar dolphin | DSK-003 |
| terminals (1249-1256) | terminator kitty alacritty gnome-terminal | TRM-007, TRM-010 |
| shells (1345, 1397, 1401, 1435) | zsh git curl · fish · starship | TRM-011, TRM-017…TRM-019 |
| font (1464-1466) | ttf-jetbrains-mono-nerd | TRM-020 |
| security tools (1483) | arch-audit clamav rkhunter lynis firejail nethogs | SEC-001 |
| guarded, never installed (1542, 1549) | ufw zram-generator | SEC-003, OPT-003 |
| Hardened Mode (1754, 1768) | opensnitch opensnitch-ui usbguard | SEC-012, SEC-013 |

Per-distro names are **not** guessed in M0: every package row says "mapping: M3".

## 7. Portability classification

Counts from the registry `portability` field at M0 (a row can be in two classes).

| Class | Rows | Meaning |
|---|---|---|
| Arch-specific | 14 — SYS-001, SYS-034, SYS-035, SYS-042, SYS-043, SYS-045, DSK-007 (polkit path), SEC-001 (arch-audit), SEC-007 (arch-audit), SEC-014…SEC-018 | pacman, AUR, pacman.conf, BlackArch, reflector, Arch paths |
| Portable | 122 — core, flow, profile, journal, dotfile manager, shells, terminals, most security / optimisation logic, reset, docs | behaviour independent of distro / desktop / hardware |
| Portable (distro-mapped) | 25 — SYS-036, SYS-037, SYS-039, SYS-044, TRM-007, TRM-020, APP-001…APP-007, APP-014, APP-016, SEC-001, SEC-007, SEC-013, SEC-019, GAM-002, GAM-009, OPT-004, OPT-005, DBL-003, REC-014 | portable intent, names come from the mapping table (M3) |
| Desktop-specific | 55 — GNOME: CFG-008, CFG-012…CFG-032, DSK-001, DSK-002, DSP-004, DBL-001; Hyprland: CFG-010, CFG-011, DSK-003…DSK-023, DSP-005; KDE: DSK-026, DSP-007; XFCE / X11: DSK-027, DSP-008; several: DSK-031 | must never be a dependency of gaming / terminal / shell / security (D12, D34g) |
| Hardware-specific | 20 — SYS-011, DSK-016, DSK-023, DSP-001…DSP-010, SEC-013, GAM-003…GAM-005, GAM-008, OPT-001, OPT-002 | GPU, monitors, backlight, USB, SSD, Bluetooth; NATIVE tests only (rule 3) |

Arch-specific code in `setup.sh` beyond the rows above: every `pacman` call on non-Arch paths (`:254`, `:1485-1489`, `:1796-1828`,
`:1856-1866`) — v2.5's Debian path called pacman anyway (prior audit #7).

## 8. Destructive / unsafe operations → rule 2 `fix`

None of these is ported as-is; the registry row carries the v4 handling.

| Operation | Lines | Root | v2.5 reversible | v4 handling | Row |
|---|---|---|---|---|---|
| `rm -rf /etc/pacman.d/gnupg`, `/var/lib/pacman/sync/*` every run | 354-355 | yes | no | opt-in keyring repair only | SYS-042 |
| `sed` on `/etc/pacman.conf` (blackarch off/on, multilib ×2, blackarch delete) | 344-374, 587, 1003, 1050 | yes | no backup | backup + journal, explicit intent | SYS-042, SYS-045, SEC-018 |
| `pacman -Scc` | 1866 | yes | no | never default; keep downgrade path (D6) | OPT-007 |
| `dconf reset -f /` | 281 | no | no | removed; restore from `dconf dump` backup | REC-008 |
| `rm -rf ~/.oh-my-zsh ~/.zshrc ~/.config/starship.toml` | 282 | no | no | backup first, explicit plan | REC-008 |
| `rm -rf ~/.config/<pkg>` incl. `*)` guess, protected list ignored | 202-235 | no | backup only | explicit paths, protected list (D19) | REC-005, REC-004 |
| `pacman -Rs` / `apt purge` of all group packages | 245-265 | yes | no | installed only, listed, protected excluded | REC-006 |
| `pacman -Rns $(pacman -Qtdq)` / `apt autoremove` (reset, optimisation, final cleanup) | 270-272, 1576, 1858 | yes | no | named orphans, listed, confirmed | REC-007, OPT-004, OPT-006 |
| `rm /var/lib/pacman/db.lck` silently | 24 | yes | n/a | ask, refuse while pacman runs | SYS-001 |
| reflector overwrites mirrorlist | 396-402 | yes | no backup | backup first | SYS-043 |
| `strap.sh` downloaded to CWD and run as root, no checksum | 985-988 | yes | ONE-WAY | ONE-WAY label, checksum, temp dir | SEC-015 |
| `pacman -S … --overwrite '*'` | 1033-1035 | yes | no | not by default | SEC-017 |
| 4 Hyprland installers (curl / git + run) | 1116-1184 | via sudo | ONE-WAY | deferred (D24) | DSK-005 |
| Oh-My-Zsh `sh -c "$(curl …)"`, Starship `curl \| sh` | 1351, 1401, 1435 | maybe | ONE-WAY | pinned git clone / package or report | TRM-012, TRM-017, TRM-018 |
| `sed -i` on `~/.zshrc`, append to `~/.bashrc` / `config.fish` | 1379-1380, 1406, 1439 | no | no backup | diff + backup, no duplicates | TRM-015, TRM-017, TRM-018 |
| curl without `-f` overwrites `alacritty.toml` / `theme.conf` with a 404 page | 1286, 1308 | no | no | never overwrite, verified source | TRM-008, TRM-009 |
| `cp` over `~/.config/terminator/config`, `~/.config/hypr/*` | 1215, 1320, 1193 | no | hypr only (`mv` to `.bak_<epoch>`) | D10 diff + journaled backup | TRM-001, DSK-004 |
| `gamemode.ini` overwritten | 646 | no | no | diff + backup | GAM-006 |
| UFW default deny without allowing SSH | 1543-1545 | yes | yes | allow SSH first when sshd active; opt-in | SEC-003 |
| `sed` on `/etc/ssh/sshd_config`, restart, no `sshd -t` | 1695-1720 | yes | `.bak` | drop-in `10-linop.conf` + `sshd -t`; typed confirmation for password auth | SEC-010, SEC-011 |
| `/etc/sysctl.d/99-security.conf` + `sysctl --system` | 1673-1690 | yes | delete file | `99-linop-security.conf`, verify | SEC-009 |
| USBGuard policy + enable | 1768-1775 | yes | disable service | typed confirmation (D23), decoupled | SEC-013 |
| `sudo firecfg` (never ran) | 1569-1572 | yes | `firecfg --clean` | opt-in, off by default | SEC-006 |
| unconditional `pacman -Syu` reported as "Vulnerabilities patched" | 1664-1665 | yes | no | truthful report | SEC-008 |
| `sudo ./setup.sh` writes dotfiles to `/root` | all `~` writes | — | — | refuse to run as root (D15) | SYS-021 |

## 9. Configuration dependencies (inventory §3 equivalent → D35 `requirements.toml`)

| Dotfile | Needs | Installed by ArCoN? | D35 plan (M4) |
|---|---|---|---|
| gno.conf | Adwaita Sans, Adwaita Mono | no (GNOME default fonts on recent GNOME) | native → fallback (D34e fontconfig) + report |
| gno.conf | GTK theme `adw-gtk3-dark` | Arch AUR `adw-gtk-theme-git`; Debian `adw-gtk-theme` (errors hidden) | Arch native/AUR; elsewhere fallback (Adwaita dark via color-scheme) + report, no download |
| gno.conf | icon theme Adwaita, cursor `default` | GNOME default | report if missing |
| gno.conf | clipboard-indicator extension (+ wl-clipboard) | Arch AUR only; never enabled (N-05) | Arch AUR; elsewhere report; enabling = Q2 |
| gno.conf | nautilus, terminator, google-chrome (favourites, custom0) | terminator only via Sector 8 | apps from APP rows; missing → dead favourite reported |
| gno.conf | power-profiles-daemon (`last-selected-power-profile`) | no | report |
| gno.conf | wallpaper file | `wallp/default.jpg` never existed | D18 default solid black; optional private repo (D25) |
| terminator config | Adwaita Mono 10 | no | fallback (D34e) + report |
| hyprland.conf | terminator, nautilus, wofi, google-chrome-stable | wofi yes; nautilus no (dolphin instead) | DSK-003 adds nautilus; browser from APP-002 |
| hyprland.conf | nm-applet, polkit-gnome (Arch path), wireplumber `wpctl`, brightnessctl, playerctl | no | install via mapping; path difference = Q1 |
| hyprland.conf | Ax-Shell `ax-shell.conf` (line 319) | only with Ax-Shell installer | Q1 |
| hyprlock.conf | Ax-Shell `colors.conf` | only with Ax-Shell | D18 #3 → `linop-colors.conf` |
| hyprlock.conf | Iosevka Nerd Font (+ Bold, Bold Italic), `~/.current.wall`, `.face.icon` | no | font: native → fallback + report; images: report |
| hypridle.conf | brightnessctl, hyprlock, loginctl, hyprctl, systemctl | hyprlock yes | install via mapping |
| kitty.conf (generated) | JetBrainsMono Nerd Font | Arch yes | Arch native; elsewhere native if mapped, else fallback + report |
| zsh themes agnoster / powerlevel10k | Powerline / Nerd glyphs | via Nerd Font | same as above |

Owner decision 2026-11-29: Adwaita Sans/Mono, Nerd Font, adw-gtk3 and clipboard-indicator outside Arch = **fallback + report, no
external download** (D35).

## 10. Catalog gaps (inventory §4 equivalent)

| Gap | Detail | Row |
|---|---|---|
| Arch / AUR-only names in groups | google-chrome, localsend-bin, code, riseup-vpn, planify, libreoffice-fresh, losslesscut-bin, upscayl-bin, spotify, metasploit, burpsuite, exploitdb, wireshark-qt, anydesk-bin, rustdesk-bin, proton-vpn-gtk-app, qemu-desktop, ananicy-cpp, devtoys-bin, clapgrep, metadata-cleaner, converseen | SYS-039 (mapping: M3) |
| Config-referenced apps in no install list | nautilus, network-manager-applet, polkit-gnome, wireplumber, brightnessctl, playerctl, power-profiles-daemon, Iosevka Nerd Font, Adwaita fonts | CFG-008…CFG-011 |
| Guarded but never installed | ufw, zram-generator | SEC-003, OPT-003 |
| Debian path used Arch names everywhere | groups, security tools, cleanup | SYS-039, SEC-001, OPT-006 |
| Fedora | refused in v2.5 | SYS-037 |
| Catalog verification | v3 catalog verified on Ubuntu 24.04 only; Arch, Debian, Fedora, Flathub NOT VERIFIED | SYS-039 |
| App-folder ids for apps not installed | stacer, x11vnc, pinokio, flameshot, Zoom, copyq … | CFG-031 (harmless) |

## 11. Logging, error handling, state (brief §3 checklist)

| Topic | v2.5 | v4 |
|---|---|---|
| Logging | none; output to terminal only, many errors sent to `/dev/null` | log file of everything (SYS-022) |
| Error handling | mixed: `exit 1` on some failures, silent `2>/dev/null` on most, success printed unchecked | CommandRunner exit codes, truthful report from journal (SYS-020, SYS-030) |
| State | globals (`IS_ARCH`, `gnome_done`, `base_done`, `gpu`, `install_term`) lost on exit | profile + journal (SYS-023, REC-010) |
| Resume | advertised, never worked | journal-driven (REC-009) |
| Backups | `~/arcon_backup_<epoch>`, `~/.config/hypr.bak_<epoch>`, `/etc/ssh/sshd_config.bak`, no index | per-file backup + journal + snapshot (REC-011, REC-012) |
| Duplicated logic | 3 progress bars, pacs.txt parsed twice, multilib enabled twice, Starship menu twice | one implementation each |
| Prompts | ~30–40, most after the system already changed | staged flow D30 (SYS-015) |

## 12. Open questions for the owner (not decided here)

| # | Question | Why it is the owner's | Blocks |
|---|---|---|---|
| Q1 | `hyprland.conf` lines that depend on things FAI_LinOP does not install: **319** active Ax-Shell `source` (Hyprland reports a missing file without Ax-Shell), **46** Arch-only polkit agent path, **49** workspace bound to `HDMI-A-2`. Keep byte-identical (D8) and only report, or add D18 substitutions? | D18 is exhaustive; any other change is a D8 violation | M6a (DSK-007, DSK-018, DSP-010) |
| Q2 | Enable `clipboard-indicator` after installing it (e.g. `gnome-extensions enable`, outside gno.conf)? v2.5 installed it but never enabled it | new behaviour vs v2.5; D8 forbids adding `enabled-extensions` to gno.conf | M6a (CFG-032) |

Other decisions this audit relied on are already final: D8 / D18 (dotfiles), D24 (installers deferred), D25 (wallpapers), D28
(packages), D35 (no appearance downloads), D23 (security opt-in — SEC-006 Firejail kept as opt-in, off by default).
