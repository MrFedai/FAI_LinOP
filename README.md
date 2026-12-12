# FAI_LinOP

Cross-distribution Linux configuration and installation framework (Python, `linop` command).
It sets up a machine step by step — packages, missing firmware, terminal and shell, fonts, desktop, security tools,
optimisation, debloat — and protects your configuration while doing it: every change is planned first, every overwritten file is diffed and
backed up, every run is journaled so it can be rolled back or resumed.

- **Linux only** (D31). Targets: Arch, Debian 13, Ubuntu 24.04 / 26.04 LTS, current Fedora; known derivatives run as
  "experimental"; an unknown Linux gets a compatibility report, not a crash. Other systems exit with "Linux only".
- Runs as your **normal user**; single commands are elevated with `sudo`. Root is refused (D15).
- Dotfiles in `configs/` stay in their native formats and are deployed byte-identical except the listed substitutions (D8, D18).
- Test status is labelled honestly: see [`docs/COMPATIBILITY_MATRIX.md`](docs/COMPATIBILITY_MATRIX.md). Desktop, monitor, GPU
  and gaming behaviour is NOT TESTED outside the owner's machine.

## Install

```bash
git clone https://github.com/MrFedai/FAI_LinOP.git
cd FAI_LinOP
./setup.sh
```

`setup.sh` is a thin bootstrap: it makes sure `uv` exists (from PyPI into a private venv, never `curl | sh`), syncs the
environment and runs `linop`. Everything after the first word is passed on, so `./setup.sh plan` works too.
Details: [`docs/INSTALL.md`](docs/INSTALL.md).

## How a run works

`linop` walks the modules one at a time, in a fixed order (D30, D37). Nothing is asked for a module before the previous
one has finished.

```mermaid
flowchart TD
    boot["./setup.sh<br/>bootstrap: uv, environment, linop"] --> detect["Detection<br/>distro, session, hardware"]
    detect --> m1

    subgraph order["Modules, in execution order"]
        direction TB
        m1["1 base"] --> m2["2 missing-drivers"] --> m3["3 blackarch"] --> m4["4 apps"] --> m5["5 fonts"]
        m5 --> term["terminal: one numbered pick<br/>6 terminator · 7 kitty · 8 alacritty · 9 gnome-terminal"]
        term --> m10
        subgraph mixed["Shell (one numbered pick) and desktop (the one matching your session)"]
            direction TB
            m10["10 zsh (shell)"] --> m11["11 kde (desktop)"] --> m12["12 fish (shell)"] --> m13["13 xfce (desktop)"]
            m13 --> m14["14 bash (shell)"] --> m15["15 starship (prompt, after Fish / Bash)"]
            m15 --> m16["16 generic (desktop)"] --> m17["17 gnome (desktop)"]
        end
        m17 --> m18["18 review"] --> m19["19 debloat"] --> m20["20 optimize"] --> m21["21 cleanup"]
    end
```

Every module goes through the same loop. A module that cannot apply here (other desktop, BlackArch off Arch) is skipped
with a reason.

```mermaid
flowchart TD
    ask{"yes / no<br/>(or the numbered pick)"} -- no --> next["next module"]
    ask -- yes --> questions["module questions"]
    questions --> summary["short summary of what changes"]
    summary --> confirm{"second confirmation, only for<br/>package removal, file overwrite<br/>or a ONE-WAY step"}
    confirm -- declined --> save
    confirm -- "confirmed or not needed" --> first{"first module of the run<br/>that really changes something?"}
    first -- yes --> pre["preflight + snapshot<br/>(once per run)"]
    first -- no --> apply
    pre --> apply["apply"]
    apply --> verify["verify"]
    verify --> save["save answers to the profile"]
    save --> next
    apply -. records .-> journal[("journal")]
    journal -. drives .-> undo["linop rollback / linop resume"]
```

A package removal defaults to **no**. A dry run takes no snapshot and skips verification. Package installs are not
promised to be rolled back (D6).

### Examples

From the cloned directory, `./setup.sh <arguments>` is the same as `linop <arguments>`.

| Stage | Command | What happens |
|---|---|---|
| See the modules | `linop -m list` | lists the 21 modules by number and name, plus the choice groups `terminal` and `shell` |
| Try it safely | `linop --dry-run` | opens the overview screen, prints the one summary, changes nothing |
| Preview the saved profile | `linop plan` | shows what `linop apply` would do; nothing is written |
| Run it | `linop` | overview screen → one summary → one confirmation → apply (D39) |
| Run one module | `linop -m debloat` | GNOME debloat only: installed candidates in one list (↑/↓, Space, Enter); add `--dry-run` to preview |
| Pick from a menu | `linop menu` | numbered main menu |
| Run unattended | `linop apply --yes` | applies the saved profile without asking; **this changes the system** |

Real output on the owner's machine (Ubuntu 26.04, GNOME, Wayland; dry runs, abridged with `…`):

```text
$ linop --dry-run
Operating System: Ubuntu
Version: 26.04
Desktop: GNOME
…
   full upgrade, git and build tools
>> Update the system? [y/n] (y): n
Missing drivers: skipped — no missing driver
BlackArch: skipped — Arch only (pacman repository)
   pick by category; recommended apps are marked
>> Install applications? [y/n] (n): n
   the fonts your terminal, prompt and desktop use; a fallback when one is missing
>> Set up fonts? [y/n] (y): n
>> Which terminal emulator do you want to install / use?
   1) Terminator  (advanced tiling, your saved config)
   2) Kitty  (GPU accelerated, themes)
   3) Alacritty  (fastest, minimal, themes)
   4) GNOME Terminal  (GNOME's own, no extra settings)
   5) Skip
Select [1-5] (1):

$ linop -m debloat --dry-run
…
GNOME debloat: skipped — nothing to remove here

$ linop plan
[*] Terminator: 1 change(s)
  • Deploy terminator/config to ~/.config/terminator/config byte-identical
      --- live:~/.config/terminator/config
      +++ repo:configs/terminator/config (rendered)
…
[*] GNOME settings: 2 change(s)
  • Install 1 package(s) with apt (sudo)
  • Load gno.conf into dconf: 8 of 78 keys change; 3 app-folder key(s) not in gno.conf removed (scoped reset
    of /org/gnome/desktop/app-folders/) (dconf dump / backup first)

$ linop -m gaming
! Gaming: applications and GameMode (gaming.setup): deferred: gaming is deferred for now; the code is kept
```

### Deferred (D38)

These modules are out of the flow. Their code is kept and saved profile answers are ignored, not deleted.

| Module | Why |
|---|---|
| `desktop.hyprland` | out of the flow; `configs/hypr` stays byte-identical in the repository |
| `display.monitors` | monitors are set in GNOME Settings; detection and the report stay (`linop check`) |
| `security.firewall` | the firewall could break the system; configure it manually |
| `security.hardening` | sysctl / Firejail hardening could break the system; configure it manually |
| `security.ssh` | SSH hardening could break the system; configure it manually |
| `security.hardened` | Hardened Mode (OpenSnitch, USBGuard) could break the system; configure it manually |
| `security.scan` | the security scans could break the system; configure them manually |
| `gaming.drivers` | FAI_LinOP does not install, change or remove drivers (NVIDIA modeset included) |
| `gaming.setup` | gaming is deferred for now |
| `security.tools` | security tools are picked in the application list (Cybersecurity category, v4.1.1) |

Missing drivers are handled by `hardware.drivers`: it installs firmware from the distribution's own repository after a
yes, and no driver is changed.

## Commands

| Command | What it does |
|---|---|
| `linop` | overview screen (D39): tick modules (`★` = recommended set), Start → one summary with an attention block → one confirmation → apply; `--dry-run` stops after the summary |
| `linop -m NAME` | one module only, e.g. `linop -m gnome --dry-run`; `linop -m list` shows names and numbers |
| `linop menu` | numbered main menu (11 = full run), one module at a time: yes/no → its questions → short summary → one confirmation → apply (D30); when a section finishes, Enter continues with the next one (v2.5 flow); choices are numbered, one per line with an example in brackets |
| `linop plan` (or `linop --dry-run`) | dry run of the saved profile; nothing is written |
| `linop apply [-y]` | apply the saved profile, one confirmation (`-y` / `--yes` skips it) |
| `linop check` (or `linop --check`) | read-only compatibility report |
| `linop dotfiles deploy\|diff\|capture [NAME ...] [-y]` | dotfile manager: repo → home with diff + backup; read-only diff; live → repo (never automatic) |
| `linop runs` | list journaled runs |
| `linop rollback [RUN] [-y]` | undo a run (default: the newest that changed something) |
| `linop resume [RUN] [-y]` | continue an interrupted run |
| `linop clean` | delete old run folders: the last 20 runs stay, a run that rollback / resume still needs is never deleted; prints the list, one `[y/N]` |
| `linop reset [--confirm CLEAN]` | Smart Factory Reset (D19): explicit plan, verified backup first, typed confirmation |

Global flags: `-v` / `--verbose` (package names, full tables), `--profile PATH` (default `~/.config/linop/profile.toml`),
`--version`. Without the bootstrap: `python3 main.py --dry-run` and `python3 main.py --check` reach the same CLI.

Output is short by default (one line per action); everything is also written to the log file. The GNOME settings diff is
short too: one line per changed dconf key (a list shows only the items it gains / loses); the full diff comes with `-v`
and is always in the log file. File diffs are always shown.

Applications: one preset, ★ `recommended` = 8 apps — Google Chrome, Telegram, LibreOffice, Visual Studio Code, Vim, btop,
Fastfetch, Proton VPN. Every other app is listed, unticked; an installed app is never removed by deselecting it.

## Documentation

- [`docs/INSTALL.md`](docs/INSTALL.md) — requirements, first run, where files live
- [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) — common messages and what to do
- [`docs/MIGRATION.md`](docs/MIGRATION.md) — from ArCoN v2.5 and FAI_LinOP v3.1.0
- [`docs/RELEASE_NOTES.md`](docs/RELEASE_NOTES.md) · [`CHANGELOG.md`](CHANGELOG.md)
- [`docs/COMPATIBILITY_MATRIX.md`](docs/COMPATIBILITY_MATRIX.md) · [`docs/TESTING.md`](docs/TESTING.md)
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/FEATURE_REGISTRY.md`](docs/FEATURE_REGISTRY.md) · [`docs/FINAL_AUDIT.md`](docs/FINAL_AUDIT.md)
- [`docs/SPEC.md`](docs/SPEC.md) — the owner's brief

## Lineage

FAI_LinOP 4.0 is a rebuild. Predecessors: ArCoN v2.5 (the original Bash tool,
[MrFedai/ArCoN](https://github.com/MrFedai/ArCoN), kept in `legacy/v2.5/`) and FAI_LinOP v3.1.0 (earlier Python line, tag
`v3.1.0`). License: see `LICENSE`.
