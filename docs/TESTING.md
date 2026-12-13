# Testing FAI_LinOP v4.0.0

Three levels run from this repository; two more need a machine. Every result is reported with the label of the
highest level that **actually ran** (CLAUDE.md rule 3) — never more.

| Label | What ran | Where | Proves |
|---|---|---|---|
| **UNIT TESTED** | pytest with `FakeRunner`, `tmp_path`, fake `/etc` `/proc` `/sys` trees | `tests/unit/`, `tests/golden/` | logic, plans, parsers, D8 / D18 bytes; nothing on a real system |
| **INTEGRATION TESTED (container)** | the real `linop` in a throw-away distro container (real package manager, real files in the container `$HOME`) | `.github/workflows/ci.yml` job `containers`, `tests/integration/` | packages, mapping names, files, idempotency, rollback on that distro |
| **VM TESTED** | a full desktop VM run (session, D-Bus, display server) | by hand, recorded in `docs/PROGRESS.md` | desktop settings, shortcuts, virtual monitors |
| **NATIVE TESTED** | the owner's real machine (D20: Arch, NVIDIA, GNOME, dual boot, 2–3 monitors) | by hand, checklist below | hardware, GPU, real monitors, gaming |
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

## 3. NATIVE checklist — owner machine (Arch + NVIDIA + GNOME, dual boot, D20)

Run on the owner's Arch side, in a terminal **inside the GNOME session**, as the normal user (never `sudo linop`).
Take a Timeshift / Snapper snapshot first if you have one. Record every step in `docs/PROGRESS.md` under
"Native test (owner) — <date>, commit <sha>": the command, the relevant output lines, PASS / FAIL. Then change the
owner column of the "Desktop and hardware" table in `docs/COMPATIBILITY_MATRIX.md` to **NATIVE TESTED** only for the
rows that passed.

| # | Step | Command | Expected |
|---|---|---|---|
| 1 | Get the code | `git -C ~/PROJECTS/FAI_LinOP pull` then `cd ~/PROJECTS/FAI_LinOP` | on the commit you test |
| 2 | Compatibility report | `./setup.sh check -v` | Arch, supported tier; GNOME Wayland session; NVIDIA GPU + driver in use; every connected monitor with vendor / model / serial; D35 dependency lines |
| 3 | Dry run of the owner profile | `./setup.sh --profile profiles/mrfedai.toml plan -v` | exit 0; only the modules of D26 planned; nothing written (`git status` clean, no new run in `./setup.sh runs`) |
| 4 | Staged run, one module at a time (D30) | `./setup.sh --profile profiles/mrfedai.toml` → main menu, then each module: yes/no → its questions → summary → confirm | every module asks only its own questions; file diffs shown before any overwrite (D10); one line per action |
| 5 | Monitor modes (D13) | after `display.monitors`: GNOME Settings → Displays, and `grep -E '<(width|height|rate)>' ~/.config/monitors.xml` | each monitor at its maximum resolution, then the highest refresh at it; layout (position, scale, primary) as in the profile; a fallback, if any, reported by linop |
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
| 20 | Debloat list (K-7) | `./setup.sh -m debloat.gnome` | the 7 new GNOME candidates among the 13 (only installed ones shown), none ticked; nothing that touches a protected package |
| 21 | Overview, first run (D39) | no profile (`--profile /tmp/new.toml`), `./setup.sh`, one Enter on `Start` | ticks = recommended set, `★` row `[x]`; one summary with an attention block; `Apply N modules?`; applies with no further question |
| 22 | Overview, second run | `./setup.sh` again | the saved ticks come back; "Nothing to do" / dedupe line "no new changes (shown above)" where modules repeat a write |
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
