# Testing FAI_LinOP

Three levels run from this repository; two more need a machine. Every result is reported with the label of the
highest level that **actually ran** (CLAUDE.md rule 3) — never more.

| Label | What ran | Where | Proves |
|---|---|---|---|
| **UNIT TESTED** | pytest with `FakeRunner`, `tmp_path`, fake `/etc` `/proc` `/sys` trees | `tests/unit/`, `tests/golden/` | logic, plans, parsers, D8 / D18 bytes; nothing on a real system |
| **INTEGRATION TESTED (container)** | the real `linop` in a throw-away distro container (real package manager, real files in the container `$HOME`) | `.github/workflows/ci.yml` job `containers`, `tests/integration/` | packages, mapping names, files, idempotency, rollback on that distro |
| **VM TESTED** | a full desktop VM run (session, D-Bus, display server) | by hand, recorded in `docs/PROGRESS.md` | desktop settings, shortcuts, virtual monitors |
| **NATIVE TESTED** | the owner's real machine (D20: Ubuntu 26.04 laptop, GNOME on Wayland, AMD + NVIDIA) | by hand, checklist below | the desktop session, hardware detection, real monitors |
| **NOT TESTED** | nothing ran | — | nothing; the reason is written next to it |

Containers never validate GPU drivers, monitors / EDID, a desktop session (GNOME, Hyprland, KDE, XFCE), gaming or
system services (firewall, sysctl, sshd, USBGuard): those cells stay **NOT TESTED (container)** with the reason.
Gaming, the Hyprland and monitor modules and the security services are Deferred (D38 a, c, e): out of the flow, code
and unit tests kept.

## 1. Unit tests (any Linux, changes nothing)

```bash
uv sync --locked
```

```bash
uv run pytest
```

One file:

```bash
uv run pytest tests/unit/test_m11_coverage.py
```

The brief's entry points (§10) reach the same CLI and change nothing:

```bash
uv run python3 main.py --dry-run
```

```bash
uv run python3 main.py --check
```

```bash
uv run python3 -m pytest
```

Rules: unit tests never touch the real system (`tests/conftest.py` redirects `HOME` / XDG to `tmp_path` and removes
`LINOP_REAL_RUN`); `tests/unit/test_m11_coverage.py` maps every brief PHASE 11 item to existing tests and fails when
a unit test imports `subprocess`. In CI the `unit` job runs on Python 3.11, 3.12 and 3.13.

## 2. Container integration (CI, or locally with podman / docker)

What runs in each container (`tests/integration/container_check.py`, test-only, no product logic):

| Stage | Command (as user `arcontest`, password-less sudo) | Pass condition |
|---|---|---|
| bootstrap | `./setup.sh --version` (uv from PyPI into `~/.local/share/linop/bootstrap`, then `linop`) | prints the FAI_LinOP version |
| check | `linop check -v` | exit 0, reports the container |
| plan | `linop --profile profiles/mrfedai.toml plan -v` and the same with `tests/integration/container.toml` | exit 0 (dry run, nothing written) |
| apply | `linop --profile tests/integration/container.toml apply --yes` (REAL) | exit 0, steps journaled, `~/.config/terminator/config` byte-identical to `configs/terminator/config` (D8), `~/.zshrc` has the linop block, Oh-My-Zsh complete, login shell zsh |
| again | the same apply again | exit 0, "Nothing to do", no applied step in its journal (idempotency) |
| rollback | `linop rollback <first run> --yes` | watched files and login shell equal the pre-apply baseline; package installs listed as NOT rolled back (D6) |
| reset | `linop --dry-run reset` | explicit plan shown, nothing changed (D19) |
| catalog | `uv run python scripts/verify_catalog.py --report ~/linop-it/catalog.md` | exit 0: every mapped name exists in that distro's repositories |

**Container-safe module set** (`tests/integration/container.toml`): `apps.install` (group `base`), `terminal.terminator`,
`terminal.zsh` (Oh-My-Zsh pinned clones, `~/.zshrc` block, chsh), `fonts.manager`. They change only official packages
and files under the container user's `$HOME`, so a second run and a rollback can be checked exactly. Left out on
purpose: `desktop.*`, `display.monitors`, `gaming.*`, `security.*`, `optimize.*`, `debloat.*`, Flatpak (needs the
system helper). The owner profile still runs as a dry-run plan in every container.
(`display.monitors`, `gaming.*` and the `security.*` firewall / hardening / SSH / scan modules are also Deferred, D38 e:
out of the flow.)

Safety: the helper refuses to run unless `LINOP_REAL_RUN=1` is set **and** it is inside a container (`/.dockerenv`,
`/run/.containerenv`, `/run/systemd/container` or `$container`) **and** it is not root. Never run it on a real machine.

### Run one distro locally

Replace `docker` with `podman` if you use podman (on an SELinux host add `:Z` to the volume: `-v "$PWD:/src:ro,Z"`).
Start the container (pick the image: `archlinux:latest`, `debian:13`, `ubuntu:24.04`, `ubuntu:26.04`, `fedora:latest`):

```bash
docker run -d --name linop-it -v "$PWD:/src:ro" archlinux:latest sleep infinity
```

Prepare it as root — the line for your image:

```bash
docker exec linop-it sh -c "sed -i '/^\[options\]/a DisableSandbox' /etc/pacman.conf && pacman -Syu --noconfirm --needed sudo python"
```

```bash
docker exec linop-it sh -c "apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends sudo python3 python3-venv ca-certificates"
```

```bash
docker exec linop-it sh -c "dnf -y install sudo python3 shadow-utils"
```

Create the normal user with sudo and copy the repository into its home:

```bash
docker exec linop-it sh -c 'useradd -m -s /bin/bash arcontest && printf "arcontest ALL=(ALL) NOPASSWD: ALL\n" > /etc/sudoers.d/arcontest && chmod 0440 /etc/sudoers.d/arcontest && cp -a /src /home/arcontest/FAI_LinOP && chown -R arcontest:arcontest /home/arcontest/FAI_LinOP'
```

Run every stage (progress: `=== [n/8] stage …` and the exit code + seconds of each command):

```bash
docker exec --user arcontest --workdir /home/arcontest/FAI_LinOP --env HOME=/home/arcontest --env USER=arcontest --env LOGNAME=arcontest --env LINOP_REAL_RUN=1 linop-it python3 tests/integration/container_check.py
```

Logs, baseline and catalog report:

```bash
docker cp linop-it:/home/arcontest/linop-it ./linop-it
```

Remove the container:

```bash
docker rm -f linop-it
```

In CI the same steps run per image; `ubuntu:26.04` may fail without failing the workflow (the image may not be
published yet) — its cells then say so, never "passed". Each job uploads the artifact `integration-<name>` (stage
logs, `linop` journals and logs, `catalog.md`).

## 3. NATIVE checklist — owner machine (Ubuntu 26.04 laptop, GNOME on Wayland, AMD + NVIDIA, D20)

Run on the owner's laptop, in a terminal **inside the GNOME session**, as the normal user (never `sudo linop`).
Take a Timeshift / Snapper snapshot first if you have one. Record every step in `docs/PROGRESS.md` under
"Native test (owner) — <date>, commit <sha>": the command, the relevant output lines, PASS / FAIL. Then change the
owner column of the "Desktop and hardware" table in `docs/COMPATIBILITY_MATRIX.md` to **NATIVE TESTED** only for the
rows that passed.

| # | Step | Command | Expected |
|---|---|---|---|
| 1 | Get the code | `git -C ~/PROJECTS/FAI_LinOP pull` then `cd ~/PROJECTS/FAI_LinOP` | on the commit you test |
| 2 | Compatibility report | `./setup.sh check -v` | Arch, supported tier; GNOME Wayland session; NVIDIA GPU + driver in use; every connected monitor with vendor / model / serial; D35 dependency lines |
| 3 | Dry run of the owner profile | `./setup.sh --profile profiles/mrfedai.toml plan -v` | exit 0; only the modules of D26 planned; nothing written (`git status` clean, no new run in `./setup.sh runs`) |
| 4 | Staged run, one module at a time (D30) | `./setup.sh --profile profiles/mrfedai.toml menu` → 11 (full staged run), then each module: yes/no → its questions → summary → confirm | every module asks only its own questions; file diffs shown before any overwrite (D10); one line per action |
| 5 | Monitor modes (D13) — **Deferred (D38 e)**: skip | the module is out of the flow; was: GNOME Settings → Displays, and `grep -E '<(width|height|rate)>' ~/.config/monitors.xml` | each monitor at its maximum resolution, then the highest refresh at it; layout (position, scale, primary) as in the profile; a fallback, if any, reported by linop |
| 6 | Dark theme kept (D8) | `gsettings get org.gnome.desktop.interface color-scheme` and `gsettings get org.gnome.desktop.interface gtk-theme` | `'prefer-dark'` and `'adw-gtk3-dark'` |
| 7 | Dotfiles byte-identical except D18 | `./setup.sh --profile profiles/mrfedai.toml dotfiles diff` and `cmp configs/terminator/config ~/.config/terminator/config` | diff shows only D18 substitutions (user name, wallpaper keys, Hyprland monitor block); `cmp` prints nothing |
| 8 | Shell | open a new terminal: `echo $SHELL; grep -A4 '# >>> linop >>>' ~/.zshrc` | zsh, agnoster theme, plugins git / zsh-autosuggestions / zsh-syntax-highlighting; lines outside the block unchanged |
| 9 | Fonts | `fc-match monospace` and `cat ~/.config/fontconfig/conf.d/50-linop-fallback.conf` | the font your dotfiles ask for, or the profile fallback order |
| 10 | Gaming / NVIDIA — **Deferred (D38 a, c)**: skip | menu → Gaming; read-only: `cat /sys/module/nvidia_drm/parameters/modeset` | the entry says it is deferred (D38); nothing runs, no driver is installed or changed (the modeset value is the same as before) |
| 10a | Missing drivers (D38 b) | `./setup.sh --dry-run -m missing-drivers -v`; compare with `lspci -k`, `lsusb -t`, `journalctl -k -b \| grep -i firmware` | every device with a driver bound (the NVIDIA GPU too): "skipped — no missing driver", nothing asked; otherwise each finding named with its package from the Arch repositories, or "no package known, reported"; dry run installs nothing |
| 11 | Idempotency | `./setup.sh --profile profiles/mrfedai.toml apply` | "Nothing to do" (no module changes anything) |
| 12 | Runs + rollback | `./setup.sh runs` then `./setup.sh rollback <run id>` (preview first, confirm) | files and settings of that run back; package installs and ONE-WAY steps listed as not undone (D6, D16) |
| 13 | Reset, dry run only | `./setup.sh --dry-run reset` | every path and package listed by name, protected packages absent, "Dry run: nothing was deleted or removed" |
| 14 | Reboot + Windows side | reboot into Arch, then into Windows once | GNOME login works, monitors keep their modes, the Windows boot entry still works |
| 15 | Timeshift first snapshot (v4.2.0, K-1) | at the end of `linop`: "Take a system snapshot?" → yes, then `sudo timeshift --list` | Timeshift sets itself up on the first run; ONE new snapshot listed; no schedule created |
| 16 | JetBrains Mono (K-3) | open Terminator; `gsettings get org.gnome.desktop.interface monospace-font-name` | Terminator shows JetBrains Mono 10; GNOME monospace `'JetBrains Mono 11'` |
| 17 | powerlevel10k first start (K-4) | pick theme powerlevel10k, open a new terminal (`zsh -i -c exit`) | the p10k wizard does not open; the prompt shows with icons (Nerd font) or without (no Nerd font) |
| 18 | Speed test line | the network preflight / speed step | a line "NNN KiB/s", not 403 / "unavailable" |
| 19 | System app folder (K-6) | Ubuntu 26.04: open the GNOME app grid; install a Utility app afterwards | `System` folder in the grid; the later Utility app lands in it |
| 20 | Debloat list (K-7) | `./setup.sh -m debloat.gnome` | the 7 new GNOME candidates among the 13 (only installed ones shown); with no saved answer the 10 recommended entries are ticked (v4.4.0 K-4, step 44); nothing that touches a protected package |
| 21 | Overview, first run (D39) | no profile (`--profile /tmp/new.toml`), `./setup.sh`, one Enter on `Start` | ticks = recommended set, `★` row `[x]`; one summary with an attention block; `Apply N modules?`; applies with no further question |
| 22 | Overview, second run | `./setup.sh` again | the recommended set again, not the saved ticks (v4.4.0 K-2, step 42); "Nothing to do" / dedupe line "no new changes (shown above)" where modules repeat a write |
| 23 | Row on / off, open a row | Space on a module; Enter on Terminal → Kitty | Space toggles and the Start count follows; the chosen answer shows on the row at once |
| 24 | `★` row | change one tick → `★` shows `[~]`; Space / Enter on it | back to the recommended set, `★` `[x]` |
| 25 | Attention block | a plan that overwrites a file (e.g. an edited `~/.zshrc`) | the file is named in the attention block; the confirmation defaults to **no** |
| 26 | Esc / quit (owner 2026-12-12) | Esc twice on the screen; Enter on Optimize, Esc; then `q`, again with Ctrl+C | Esc never quits: on the screen nothing happens, in the list it goes back with the ticks kept; `q` / Ctrl+C quit, nothing changes, profile unsaved |
| 27 | Arrow keys on a real terminal | ↑/↓ + Space + Enter in the GNOME terminal and over SSH | cursor moves, rows toggle (cbreak works; numbered mode via `LINOP_NUMBERED=1` as fallback) |
| 28 | Flathub at the summary (v4.3.1, K-1) | Flathub not yet allowed; a Flatpak-only app ticked in a saved profile; `./setup.sh`, Start without opening Applications | after the summary a dim line names the apps, then `Add Flathub for N apps?`, then `Apply N modules?`; yes → Flathub remote + Flatpak installs; no → the report names the skipped apps |
| 29 | List rows (owner 2026-12-12) | an 80-column terminal; open Optimize, Clean up, Remove apps and one Applications category | every row is one line: `[x]` green / `[ ]` dim, name bold, level safe green / recommended cyan / advanced yellow, note dim; the cursor row keeps the level readable; after the list one line `N of M selected`; the Remove apps row count = the rows in its list |
| 30 | Short summary (v4.3.2, K-1) | `./setup.sh --dry-run` with an edited `~/.zshrc`; `linop dotfiles diff`; a run changing more than 10 dconf keys | one line per file (`~/.zshrc: +3 −7 lines`), full diff only with `-v`; more than 10 dconf keys → no key list, the action line counts them |
| 31 | Ticked apply list (K-3) | `./setup.sh`, Start; type the sudo password when asked; also let it expire once | the list opens after the password; `[ ]` → spinner + time → `✓` + note; a failure shows `✗` + reason; the sudo prompt does not break the list; end = one count line |
| 32 | Progress bar on a real download (K-4) | apps install with several packages (apt: speed + percent; Arch: pacman; flatpak with no terminal attached, e.g. `./setup.sh apply \| cat`) | the bar sits under the running module row; apt shows speed + percent; flatpak prints a percent without a terminal; no speed shown when the tool prints none |
| 33 | "no snapshot" line | a machine without a snapshot tool: `./setup.sh`, then `./setup.sh -v` | the default screen has no "no snapshot" line; it shows with `-v` and is in the log |

Anything that fails: keep the log (`~/.local/state/linop/logs/<run id>.jsonl`), the journal
(`~/.local/state/linop/runs/<run id>/journal.jsonl`) and the command output, and note it under "Known issues" in the
same PROGRESS entry.

## 4. VM checklist — KDE Plasma / XFCE session (D40)

The D40 settings are UNIT TESTED only: nothing has run in a real Plasma or XFCE session. Run this in a virtual machine
with that desktop, in a terminal **inside the session**, as the normal user (never `sudo linop`). Take a VM snapshot
first. `./setup.sh` is the bootstrap for `linop` (`./setup.sh -m desktop.kde --dry-run` = `linop -m desktop.kde
--dry-run`). The module asks its own questions: colour mode `dark`, "Add your shortcuts?" yes, "Replace shortcuts you
already use?" no, unless a step says otherwise.

### KDE Plasma (6)

| # | Step | Command | Expected |
|---|---|---|---|
| 1 | Session | `./setup.sh check -v` | a supported distribution; the session is KDE Plasma |
| 2 | Prepare and record the old values. Leave the default wallpaper; in Dolphin pick the details view and turn previews off | `mkdir -p ~/linop-before && cp -a ~/.config/{kwinrc,kdeglobals,kcminputrc,dolphinrc,kglobalshortcutsrc} ~/linop-before/` | the files that exist are copied (a missing one is reported by `cp`, that is fine) |
| 3 | Dry run | `./setup.sh -m desktop.kde --dry-run -v` | questions, then the summary with one line per change; "Dry run: nothing was changed"; step 2's files are unchanged |
| 4 | Real run | `./setup.sh -m desktop.kde -v` | the same changes are applied, no failed step. Then log out and in |
| 5 | Dark theme, icons, fonts | `kreadconfig6 --file kdeglobals --group General --key ColorScheme`; `--group Icons --key Theme`; `--group General --key font`; `--group General --key fixed` | `BreezeDark`; `breeze-dark`; `Adwaita Sans,11,…`; `JetBrains Mono,11,…` |
| 6 | Shortcuts | press Alt+W, Alt+Return, Alt+G, Alt+F, Alt+1 … Alt+4 | close window; Terminator (if installed); file manager; browser; virtual desktop 1 … 4. A chord another action already held was named in step 4 and kept |
| 7 | Close button only | `kreadconfig6 --file kwinrc --group org.kde.kdecoration2 --key ButtonsOnLeft`; same with `ButtonsOnRight` | empty; `X`. Title bars show only the close button, on the right |
| 8 | Title-bar right-click = minimize | `kreadconfig6 --file kwinrc --group MouseBindings --key CommandActiveTitlebar3`; same with `CommandInactiveTitlebar3`; then right-click a title bar | `Minimize`; `Minimize`; the window minimizes |
| 9 | Alt + drag moves / right drag resizes | `kreadconfig6 --file kwinrc --group MouseBindings --key CommandAllKey`; `… --key CommandAll1 --default Move`; `… --key CommandAll3 --default Resize`; then try in a window | `Alt`; `Move`; `Resize`; Alt + left drag moves, Alt + right drag resizes |
| 10 | Night light 3700 K, sunset → sunrise | `kreadconfig6 --file kwinrc --group NightColor --key Active`; `… --key Mode --default Automatic`; `… --key NightTemperature`; System Settings → Night Light | `true`; `Automatic`; `3700`; the settings page shows the same |
| 11 | Solid black wallpaper (default wallpaper before step 4) | `qdbus6 org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell.evaluateScript 'var ds = desktops(); for (var i = 0; i < ds.length; i++) { var d = ds[i]; d.currentConfigGroup = ["Wallpaper", "org.kde.color", "General"]; print(d.id + " " + d.wallpaperPlugin + " " + d.readConfig("Color", "") + "\n"); }'` | one line per desktop: `<id> org.kde.color 0,0,0`; the desktop is black |
| 12 | Dolphin preferences | `kreadconfig6 --file ~/.local/share/dolphin/view_properties/global/.directory --group Dolphin --key ViewMode --default 0`; `… --key PreviewsShown --default true`; `kreadconfig6 --file dolphinrc --group ContentDisplay --key DirectorySizeMode --default ContentCount` | `0` (icon view); `true`; `ContentCount` |
| 13 | Dolphin Ctrl+D is not written | read the summary of step 4; Dolphin → Settings → Configure Keyboard Shortcuts | a report line says Ctrl+D = move to trash is skipped in Dolphin; Dolphin's shortcuts are as before |
| 14 | Font smoothing | `kreadconfig6 --file kdeglobals --group General --key XftAntialias`; same with `XftSubPixel`, `XftHintStyle` | `true`; `none`; `hintslight` |
| 15 | Animations off | `kreadconfig6 --file kdeglobals --group KDE --key AnimationDurationFactor`; open and close a window | `0`; no animation |
| 16 | Hot corner off | `kreadconfig6 --file kwinrc --group Effect-overview --key BorderActivate`; push the pointer into the top-left corner | `9`; Overview does not open |
| 17 | NumLock on | `kreadconfig6 --file kcminputrc --group Keyboard --key NumLock`; after the next login type on the number pad | `0`; digits are typed |
| 18 | Second run = no change | `./setup.sh -m desktop.kde -v` | no change line, nothing to apply (report lines may repeat) |
| 19 | Rollback | `./setup.sh runs`, then `./setup.sh rollback <run id of step 4>`; log out and in; repeat the reads of steps 5–17 | the old values of step 2 (a key that did not exist is gone again), the default wallpaper is back; installed packages stay (D6) |
| 20 | Own wallpaper is kept (D18) | after step 19: pick your own picture (right-click the desktop → Configure Desktop and Wallpaper), then `./setup.sh -m desktop.kde --dry-run -v` | no wallpaper change line; a report line says your own wallpaper (`org.kde.image`) is kept |

### XFCE (X11)

| # | Step | Command | Expected |
|---|---|---|---|
| 21 | Session | `./setup.sh check -v` | a supported distribution; the session is Xfce |
| 22 | Prepare and record the old values. Open Settings → Keyboard and Window Manager once; open Thunar, pick the list view, close it | `for c in xsettings xfwm4 xfce4-desktop keyboards thunar xfce4-keyboard-shortcuts; do echo "== $c"; xfconf-query -c $c -l -v; done > ~/linop-before-xfce.txt`; `cp ~/.config/Thunar/accels.scm ~/linop-before-accels.scm` | the values are saved (`accels.scm` may not exist yet, that is fine) |
| 23 | Dry run | `./setup.sh -m desktop.xfce --dry-run -v` | questions, then the summary with one line per change; "Dry run: nothing was changed"; step 22's values are unchanged |
| 24 | Real run with a Thunar window open, "Replace shortcuts you already use?" **no** | `./setup.sh -m desktop.xfce -v` | applied, no failed step; Ctrl+D is named as a conflict and Thunar is not closed. Then log out and in |
| 25 | Dark theme, icons, cursor, fonts | `xfconf-query -c xsettings -p /Net/ThemeName`; same with `/Net/IconThemeName`, `/Gtk/CursorThemeName`, `/Gtk/CursorThemeSize`, `/Gtk/FontName`, `/Gtk/MonospaceFontName`; `gsettings get org.gnome.desktop.interface color-scheme` | `adw-gtk3-dark` (`Adwaita-dark`, reported, when not packaged); `Adwaita`; `default`; `24`; `Adwaita Sans 11`; `JetBrains Mono 11`; `'prefer-dark'` |
| 26 | Shortcuts | press Alt+W, Alt+Return, Alt+G, Alt+F, Alt+1 … Alt+4 | close window; Terminator (if installed); file manager; browser; workspace 1 … 4. A held chord was named in step 24 and kept |
| 27 | Close button only | `xfconf-query -c xfwm4 -p /general/button_layout`; `xfconf-query -c xsettings -p /Gtk/DecorationLayout` | `\|C`; `:close`; title bars (xfwm4 and GTK header bars) show only close, on the right |
| 28 | Title-bar right-click cannot minimize | read the summary of step 24; right-click a title bar | a report line says Xfce cannot minimize on title-bar right-click; the window menu opens as before |
| 29 | Alt + drag moves / right drag resizes | `xfconf-query -c xfwm4 -p /general/easy_click`; then try in a window | `Alt`; Alt + left drag moves, Alt + right drag resizes |
| 30 | No night light | read the summary of step 24 | a report line says night light is not available on Xfce; nothing (no redshift) was installed for it |
| 31 | Solid black wallpaper | `xfconf-query -c xfce4-desktop -l \| grep -E '/(image-style\|color-style\|rgba1)$'`, then `xfconf-query -c xfce4-desktop -p <each property>` | `image-style` `0`, `color-style` `0`, `rgba1` = 0, 0, 0, 1; the desktop is black |
| 32 | Thunar preferences | `xfconf-query -c thunar -p /default-view`; same with `/misc-thumbnail-mode`, `/misc-folder-item-count`, `/misc-recursive-search` | `ThunarIconView`; `THUNAR_THUMBNAIL_MODE_ALWAYS`; `THUNAR_FOLDER_ITEM_COUNT_ALWAYS`; `THUNAR_RECURSIVE_SEARCH_ALWAYS` |
| 33 | Ctrl+D after "no" | in Thunar select a folder, press Ctrl+D | "Add Bookmark" as before; the folder is not moved to the trash |
| 34 | Font smoothing | `xfconf-query -c xsettings -p /Xft/Antialias`; same with `/Xft/RGBA`, `/Xft/Hinting`, `/Xft/HintStyle` | `1`; `none`; `1`; `hintslight` |
| 35 | Animations off | `xfconf-query -c xsettings -p /Gtk/EnableAnimations` | `false` |
| 36 | NumLock on | `xfconf-query -c keyboards -p /Default/Numlock`; same with `/Default/RestoreNumlock`; after the next login type on the number pad | `true`; `true`; digits are typed |
| 37 | Second run = no change | `./setup.sh -m desktop.xfce -v` | no change line, nothing to apply (report lines and the Ctrl+D conflict may repeat) |
| 38 | Ctrl+D after "yes": keep a Thunar window open | `./setup.sh -m desktop.xfce -v`, "Replace shortcuts you already use?" **yes**; then open Thunar, select a test file, press Ctrl+D | the summary names what is replaced (also other held chords); Thunar is quit first; Ctrl+D moves the file to the trash (not a permanent delete) |
| 39 | Rollback | `./setup.sh runs`, then `./setup.sh rollback <run id>` for step 38, then for step 24; log out and in; repeat the reads of steps 25–36 | the old values of step 22 (a property that did not exist is gone again), the old wallpaper and Ctrl+D = "Add Bookmark"; installed packages stay (D6) |
| 40 | Own wallpaper (D18) | after step 39: pick your own picture in Settings → Desktop, then `./setup.sh -m desktop.xfce --dry-run -v` | a picture inside your home directory: the summary says `wallpaper: kept (yours)` and lists no wallpaper step. A picture that ships with the system (`/usr/share/…`) counts as the distribution default: the change to solid black is listed (owner 2026-12-13; rollback brings the picture back). A solid colour you chose (Style "None" + your colour) is kept the same way |
| 41 | rsync Timeshift skipped at start (v4.4.0 K-1) | with Timeshift in rsync mode: `./setup.sh --dry-run -v` | one snapshot line says it is skipped; no Timeshift run at the start; Snapper / Btrfs / Timeshift in Btrfs mode: an instant snapshot is taken |
| 42 | Overview opens with the recommended set (K-2) | change a tick, Start, quit; run `./setup.sh` again | the ★ row is `[x]` and the ticks are the recommended set again; the "Checking this system…" line has no counter |
| 43 | Zsh theme question (K-3) | `./setup.sh -m shell` and pick Zsh | ONE question "Which Zsh theme?"; `none` = plain Zsh, no Oh-My-Zsh |
| 44 | Debloat pre-ticks (K-4, K-7) | `./setup.sh -m debloat.gnome --dry-run` | the 10 recommended entries are ticked with a cyan `recommended` tag; nothing is removed without a yes |

### Open points (look once)

- [ ] Plasma, step 11: is a desktop with `org.kde.color` and `Color=0,0,0` really black (the colour value format)?
- [ ] XFCE, after step 35 and a new login: do GTK applications follow xsettings `Gtk/EnableAnimations` (open a menu or
      a dialog: no animation)?
- [ ] XFCE, steps 35–36: does `xfconf-query` print the booleans it wrote as `false` / `true`, and does the step 37
      second run leave them alone?
- [ ] Plasma, step 10 with no location service: which sunset / sunrise times does System Settings → Night Light show
      (KWin counts for latitude 0 / longitude 0)?

### Recording the result

Record every step in `docs/PROGRESS.md` under "VM test (KDE Plasma / XFCE) — <date>, commit <sha>": distribution,
desktop version, the command, the relevant output lines, PASS / FAIL. Then change the **KDE Plasma** / **XFCE (X11)**
cell of the "Desktop and hardware" table in `docs/COMPATIBILITY_MATRIX.md` to **VM TESTED** only for the rows that
passed (the owner machine column does not change: a VM is not the owner's machine).
