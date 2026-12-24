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

One pass, 15 steps, about 30 minutes (an estimate, not measured). Run it in a terminal **inside the GNOME session**, in
the repository folder (`cd ~/PROJECTS/FAI_LinOP`), as the normal user (never `sudo linop`). No step changes a driver,
the kernel or the boot. The real runs touch two settings that step N3 changes on purpose, with a profile of their own:
your saved profile stays as it is. The rollback steps undo only the run of step N5.

Write one line per step into the result file (`N3 PASS`, or `N3 FAIL: what you saw`); a step you leave empty stays
NOT TESTED. The two reports (N1, N15) carry the commit, the machine and the run results, without personal data.

| # | Step | Command | Expected |
|---|---|---|---|
| N1 | Report before | `./setup.sh check --report` | the last line is `Report: ~/.local/state/linop/reports/<date>.txt` |
| N2 | Overview, dry run: Enter on `Start` | `./setup.sh --dry-run` | the `★` row is `[x]` when the screen opens, and the run ends with `Dry run: nothing was changed` |
| N3 | Make two differences to repair | `echo '# native test' >> ~/.config/terminator/config; gsettings set org.gnome.desktop.interface monospace-font-name 'Monospace 11'` | prints nothing |
| N4 | Overwrite is named, default is no: leave only Terminal and GNOME settings ticked, `Start`, then plain Enter at the question | `./setup.sh --profile ~/linop-native.toml` | `Attention:` names `~/.config/terminator/config`, and plain Enter changes nothing |
| N5 | Real run: the same two ticks, `Start`, answer `y` | `./setup.sh --profile ~/linop-native.toml` | both rows end with `✓`, no question after the `y` (at most the sudo password) |
| N6 | Both settings are back (D8) | `cmp configs/terminator/config ~/.config/terminator/config && gsettings get org.gnome.desktop.interface monospace-font-name` | one line: `'JetBrains Mono 11'` |
| N7 | GNOME settings backup | `ls -l ~/.local/state/linop/runs/*/backup/dconf-dump.ini` | the newest file is from step N5 and is not empty |
| N8 | Nothing left to do | `./setup.sh --profile ~/linop-native.toml apply` | `Nothing to do.` |
| N9 | A rollback that fails half-way (the folder is locked while it runs) | `chmod u-w ~/.config/terminator; ./setup.sh rollback; chmod u+w ~/.config/terminator` | the first line names the run of N5 (today's date; answer no if not); one `✗` row with its reason (`Permission denied`), the GNOME row is still undone |
| N10 | The run list knows it | `./setup.sh runs` | the run of N5 says `partly rolled back by` |
| N11 | The rollback goes on | `./setup.sh rollback` | says `1 step(s) left` and ends with a `✓` row |
| N12 | The file is as before the run | `tail -n 1 ~/.config/terminator/config` | `# native test` |
| N13 | Put your settings back: answer `y` | `./setup.sh --profile ~/linop-native.toml apply` | both rows end with `✓` |
| N14 | No network (goes off for this step): answer `y` | `nmcli networking off; ./setup.sh -m base; nmcli networking on` | stops with `no network: none of the probe hosts answered`, nothing is upgraded |
| N15 | Report after | `./setup.sh check --report` | the new file lists `terminal.terminator` and `desktop.gnome` as `completed` with today's date |

Afterwards the profile of this list can go: `rm ~/linop-native.toml`.

Anything that fails: note the run id (`./setup.sh runs`); its log is `~/.local/state/linop/logs/<run id>.jsonl`, its
journal `~/.local/state/linop/runs/<run id>/journal.jsonl`. A PASS changes the owner column of the "Desktop and
hardware" table in `docs/COMPATIBILITY_MATRIX.md` to **NATIVE TESTED** for that row only, and is recorded in
`docs/PROGRESS.md` under "Native test (owner) — <date>, commit <sha>".

### Extra checks

Not required, no order; the same rule for the result (`E3 PASS`). A step that says "real run" changes the system.

| # | Step | Command | Expected |
|---|---|---|---|
| E1 | Dark theme (D8) | `gsettings get org.gnome.desktop.interface color-scheme; gsettings get org.gnome.desktop.interface gtk-theme` | `'prefer-dark'` and the dark Yaru of your accent colour (`'Yaru-blue-dark'`); without Yaru `'adw-gtk3-dark'` or `'Adwaita-dark'` (D18) |
| E2 | Dotfiles | `./setup.sh dotfiles diff` | only D18 substitutions, one line per file |
| E3 | Owner profile, dry run | `./setup.sh --profile profiles/mrfedai.toml plan -v` | only the modules of D26; no new run in `./setup.sh runs` |
| E4 | Shell | `echo $SHELL; grep -A4 '# >>> linop >>>' ~/.zshrc` in a new terminal | zsh, agnoster, the three plugins; your lines outside the block unchanged |
| E5 | Fonts | `fc-match monospace` and a look at Terminator | the font your dotfiles ask for; Terminator shows JetBrains Mono 10 |
| E6 | Missing drivers (D38 b) | `./setup.sh --dry-run -m missing-drivers -v` | "no missing driver", or each finding with its package from the Ubuntu repositories; a graphics card finding says `reported, not installed` |
| E7 | Graphics drivers are passive (v4.7.0) | `printf '[packages]\nextra = ["nvidia-open"]\n[modules]\n"apps.install" = true\n' > /tmp/n.toml; ./setup.sh --profile /tmp/n.toml plan` | `nvidia-open: graphics drivers are not installed`; no driver package in the plan |
| E8 | Reset, dry run only | `./setup.sh --dry-run reset` | every path and package by name, no protected package, "Dry run: nothing was deleted or removed" |
| E9 | The screen by keyboard | `./setup.sh --dry-run`: Space, Enter on a `›` row, Esc twice, `★`, then `q` | Space toggles and the Start count follows; a chosen answer shows on its row; Esc goes back and never quits; `★` restores the recommended set; `q` saves nothing |
| E10 | Every open starts recommended (K-2) | change a tick, `Start`, quit, then `./setup.sh --dry-run` | the `★` row is `[x]` again; "Checking this system…" has no counter |
| E11 | List rows, 80 columns | open Optimize, Clean up, Remove apps and one Applications category | one line per row, colours readable under the cursor, then one line `N of M selected`; the row count of Remove apps = the rows in its list |
| E12 | Debloat ticks (K-4, K-7) | `./setup.sh -m debloat.gnome --dry-run` | only installed entries; the recommended ones ticked with a cyan `recommended` tag; nothing protected in the list |
| E13 | Zsh theme question (K-3) | `./setup.sh -m shell --dry-run`, pick Zsh | ONE question "Which Zsh theme?"; `none` = plain Zsh |
| E14 | powerlevel10k (K-4, real run, ONE-WAY) | `./setup.sh -m shell`, theme powerlevel10k, then a new terminal | no p10k wizard; icons only with a Nerd font |
| E15 | Apply list + progress bar (K-3, K-4, real run) | tick Applications with a few new apps, `Start` | the list opens after the sudo password; `[ ]` → spinner + time → `✓` + note; the bar shows apt's percent and speed; the end is one count line |
| E16 | Flathub is asked once (v4.6.0) | only on a machine without Flathub: tick two Flatpak apps, open and leave Applications twice, `Start` | `Add Flathub …?` appears once; after a no the report names the skipped apps |
| E17 | A failed step says why (v4.6.0) | whenever a real run shows a `✗` row | the row names the cause, not only an exit code |
| E18 | Timeshift in rsync mode (K-1) | `./setup.sh --dry-run -v` | one line says the start snapshot is skipped |
| E19 | Snapshot at the end (real run) | tick Snapshot, `Start`, then `sudo timeshift --list` | ONE new snapshot, no schedule |
| E20 | System app folder (K-6) | open the GNOME app grid | a `System` folder |
| E21 | After the next login | log out and in | the desktop starts, theme and shortcuts are as before |

## 4. VM checklist — KDE Plasma / XFCE session (D40)

**Postponed (owner 2026-12-23):** no virtual machine test for now; the KDE Plasma and XFCE rows stay NOT TESTED and hold
up no release.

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
