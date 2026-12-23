# Usage — FAI_LinOP 4.6

How a run works, every command and flag, examples with real output, and the modules that are out of the flow.
Install and first run: [`INSTALL.md`](INSTALL.md) · messages: [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) ·
internals: [`ARCHITECTURE.md`](ARCHITECTURE.md) §4.

From the cloned directory, `./setup.sh <arguments>` is the same as `linop <arguments>`.

## How a run works

`linop` opens ONE overview screen (D39): a `Start` row, a `★ recommended settings` row and one row per module in flow
order. The screen opens with the recommended set on every run (module ticks and the modules' own answers; Start saves the selection; `linop apply` / `plan` read the saved profile). Space ticks a module, Enter opens a `›` row
(the module's own questions) or starts, `i` shows what a row does, Esc goes back one screen, `q` or Ctrl+C quits without
saving. A module that cannot apply here (other desktop, BlackArch off Arch) is dim with its reason.

```mermaid
flowchart TD
    screen["overview screen<br/>opens with the recommended set"] --> start["Start: selection saved to the profile"]
    start --> plan["every ticked module: detect → validate → plan"]
    plan --> summary["ONE summary<br/>one line per file diff + attention block:<br/>overwrites, package removals, ONE-WAY steps"]
    summary --> review["AUR PKGBUILD reviews · Flathub yes"]
    review --> confirm{"ONE confirmation<br/>default no when the attention block is not empty"}
    confirm -- no --> stop["nothing changes, the selection stays saved"]
    confirm -- yes --> pre["preflight + snapshot (once)"]
    pre --> apply["apply every ticked module in order<br/>only the sudo password is asked"]
    apply -. records .-> journal[("journal")]
    journal -. drives .-> undo["linop rollback / linop resume"]
```

`--dry-run` stops after the summary. A failing module does not stop the next ones. Each module is re-planned right
before it applies: a new overwrite, removal or ONE-WAY step that the summary did not show is not applied and is reported.
Package installs are not promised to be rolled back (D6).

`linop -m NAME` and `linop menu` keep the staged flow (D30, D37), one module at a time:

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
```

A package removal defaults to **no**. A dry run takes no snapshot and skips verification.

## Modules, in execution order

`linop -m list` prints this table for your machine (22 modules, plus the choice groups `terminal` and `shell`).

| # | Name | Module | Notes |
|---|---|---|---|
| 1 | `base` | `system.base` | full upgrade, git and build tools |
| 2 | `missing-drivers` | `hardware.drivers` | firmware from the distribution's own repository after a yes; no driver is changed |
| 3 | `blackarch` | `security.blackarch` | Arch only; off by default; ONE-WAY |
| 4 | `apps` | `apps.install` | application list by category |
| 5 | `fonts` | `fonts.manager` | not asked in the flow: each module installs the fonts of its own dotfiles |
| 6–9 | `terminator` · `kitty` · `alacritty` · `gnome-terminal` | `terminal.*` | choice group `terminal`: one pick |
| 10, 12, 14 | `zsh` · `fish` · `bash` | `terminal.*` | choice group `shell`: one pick |
| 15 | `starship` | `terminal.starship` | prompt, after Fish / Bash only |
| 11, 13, 16, 17 | `kde` · `xfce` · `generic` · `gnome` | `desktop.*` | only the one matching the running desktop |
| 18 | `review` | `debloat.review` | read-only; not asked in the flow: its reports are part of `optimize` |
| 19 | `debloat` | `debloat.gnome` | GNOME apps to remove; off by default, its list opens with the recommended entries ticked |
| 20 | `optimize` | `optimize.steps` | Safe + Recommended steps |
| 21 | `cleanup` | `optimize.cleanup` | package cache, FAI_LinOP leftovers |
| 22 | `snapshot` | `optimize.snapshot` | one snapshot of the finished system |

Recommended set (★): System update · Applications (base + ★) · Terminator · Zsh with Oh-My-Zsh (agnoster; one question "Which Zsh theme?", `none` = plain Zsh) · settings of the
running desktop · Optimize · Clean up. Off: Snapshot, Remove apps (the list opens with the recommended entries ticked), Missing drivers, BlackArch, Starship.

Applications: one preset, ★ `recommended` = 8 apps — Google Chrome, Telegram, LibreOffice, Visual Studio Code, Vim, btop,
Fastfetch, Proton VPN (Timeshift stays in the catalog, unstarred). Every other app is listed, unticked; an installed app is never removed by deselecting it.

## Commands

| Command | What it does |
|---|---|
| `linop` (or `linop install`) | overview screen (D39): tick modules, Start → one summary with an attention block → one confirmation → apply |
| `linop --dry-run` | same screen and summary, then "Dry run: nothing was changed" |
| `linop -m NAME` | one module only, e.g. `linop -m gnome --dry-run`; `linop -m list` shows names and numbers |
| `linop menu` | numbered main menu (11 = full staged run), one module at a time: yes/no → its questions → short summary → apply; when a section finishes, Enter continues with the next one |
| `linop plan` | dry run of the saved profile, no questions; nothing is written |
| `linop apply [-y]` | apply the saved profile, one confirmation (`-y` / `--yes` skips it) |
| `linop check` (or `linop --check`) | read-only compatibility report |
| `linop check --report` | the same, and saves a text report without personal data in `~/.local/state/linop/reports/` (system, graphics, known display errors in the kernel log, last result of each module, dotfile differences); with `--dry-run` the text is only printed |
| `linop dotfiles deploy\|diff\|capture [NAME ...]` | dotfile manager: repo → home with diff + backup; read-only diff; live → repo (never automatic); `deploy` and `capture` take `-y` |
| `linop runs` | list journaled runs |
| `linop rollback [RUN] [-y]` | undo a run (default: the newest that changed something); again after a failed or interrupted rollback: only the steps that are left |
| `linop resume [RUN] [-y]` | continue an interrupted run |
| `linop clean [-y]` | delete old run folders: the last 20 runs stay, a run that rollback / resume still needs is never deleted; prints the list, one `[y/N]` |
| `linop reset [--confirm CLEAN]` | Smart Factory Reset (D19): explicit plan, verified backup first, typed confirmation |

Global flags: `-v` / `--verbose` (package names, full tables), `--profile PATH` (default `~/.config/linop/profile.toml`),
`--version`. Without the bootstrap: `python3 main.py --dry-run` and `python3 main.py --check` reach the same CLI.

Output is short by default (v4.3.2): every summary line is ONE terminal line, cut with `…` when the terminal is narrow;
everything is also written to the log file in full. The system header is one line (`Ubuntu 26.04 · GNOME (Wayland) ·
apt`; GPU and monitors with `-v` and in `linop check`). A file diff is one line per file (`~/.zshrc: +3 −7 lines`,
`1 line changed`); the GNOME settings diff is one line per changed dconf key (a list shows only the items it gains /
loses; more than 10 changed keys, as on a first run: no key list, the action line counts them). The attention block still names every overwritten file, one per line. Read-only reports are one line together
(`6 read-only reports`); each optimisation report and each package / service review prints one row, a label and its
value (`  Boot      33.8s · 0 failed`, `  Services  67 enabled · 16 essential · 0 failed`; worded to fit 60 columns,
`0 failed` green, any other count red), and the last row names the log file (`  log       ~/.local/state/linop/logs/…`,
the only line that is never cut). `-v` shows the full diffs, every report name, the long report summaries and the full
text of every line. The same holds for `linop dotfiles diff | deploy | capture`: one line per file, the full diff with
`-v` and always in the log file. Before the staged `Overwrite …?` question a dim line says `-v shows the full diff`.

Without a terminal (pipes, tests, `LINOP_NUMBERED=1`) every list is numbered: a row number toggles, `r` = recommended,
empty Enter = Start.

## Examples

| Stage | Command | What happens |
|---|---|---|
| See the modules | `linop -m list` | lists the 22 modules by number and name, plus the choice groups `terminal` and `shell` |
| Try it safely | `linop --dry-run` | opens the overview screen, prints the one summary, changes nothing |
| Preview the saved profile | `linop plan` | shows what `linop apply` would do; nothing is written |
| Run it | `linop` | overview screen → one summary → one confirmation → apply |
| Run one module | `linop -m debloat` | GNOME debloat only: installed candidates in one list (↑/↓, Space, Enter); add `--dry-run` to preview |
| Pick from a menu | `linop menu` | numbered main menu |
| Run unattended | `linop apply --yes` | applies the saved profile without asking; **this changes the system** |

Output of 4.6.0 on a simulated machine (the unit tests' fake Ubuntu 26.04 with GNOME and nothing of FAI_LinOP installed,
65 columns, no saved profile, numbered form, dry runs; `…` alone on a line = lines left out). Your numbers and rows
differ: a module that cannot apply is dim with its reason.

```text
$ linop --dry-run
FAI_LinOP 4.6.0
Ubuntu 26.04 · GNOME (Wayland) · apt

FAI_LinOP 4.6.0 — choose what to apply
  ✔ Start — 7 selected  (Enter)
  [x] ★ recommended settings  (r)
  1. [x] System update
  2. [x] Applications     8/84  ›
  3. [x] Terminal         Terminator  ›
  4. [x] Shell            Zsh  ›
  5. [x] GNOME settings
  6. [x] Optimize         8/10  ›
  7. [x] Clean up         2/2  ›
    Missing drivers — no missing driver (lspci is not available
    BlackArch — Arch only
    Starship — for Fish / Bash only
    Remove apps — nothing to remove here
    Snapshot — Timeshift is not installed
Numbers to tick / untick (1 3 5-7), o <n> = open, i <n> =
details, r = recommended, Enter = start, q = quit:
[*] Base system: 3 change(s)
  • Refresh the apt package database (sudo)
  • Install 2 package(s) with apt (sudo)
  • Upgrade all packages with apt (sudo)
[*] Applications: 1 change(s)
  • Install 13 package(s) with apt (sudo)
[*] Terminator: 4 change(s)
  • Install 2 package(s) with apt (sudo)
  • Deploy terminator/config to ~/.config/terminator/config byte…
  • Write FAI_LinOP's fontconfig fallback file ~/.config/fontcon…
  • Refresh the font cache (fc-cache -f)
…
[*] System optimisation: 8 change(s), 6 report(s)
  • 6 read-only reports
  • Journal size cap: caps system logs at 500 MB [Recommended]
…
[*] System cleanup: 1 change(s)
  • Package cache: deletes old downloads, keeps recent [Safe] (s…
   -v shows the full diff
! Attention:
!   overwrites 1 file (linop rollback restores it):
!     your GNOME settings
Flathub needs your yes for code, google-chrome, protonvpn,
telegram-desktop: asked before applying
Dry run: nothing was changed.

$ linop -m debloat --dry-run
FAI_LinOP 4.6.0
Ubuntu 26.04 · GNOME (Wayland) · apt
GNOME debloat: skipped — nothing to remove here

$ linop plan
No changes planned.
Dry run: nothing was changed.

$ linop -m gaming
! Gaming: applications and GameMode (gaming.setup): deferred:
gaming is deferred for now; the code is kept
```

Applying (v4.3.2): after the one confirmation a single `✓ preflight` line (the checks with `-v` and in the log file;
a warning or an error always shows), one line when no snapshot is taken, then the selected modules as a ticked list.
On a terminal the list is redrawn in place: waiting `[ ]` (dim), the running module with a spinner and its elapsed
time (a progress bar under it while it installs), done `✓` with a short note, failed `✗` with the reason, skipped
`–` with the reason. Without a terminal (a pipe, `LINOP_NUMBERED=1`) each module prints one line as it finishes. The
end is one count line and the failed modules; the table of results only with `-v` (never in a dry run). Example
without a terminal (from the unit tests, `tests/unit/test_apply_list.py`):

```text
✓ preflight
! no snapshot: per-file backups only (Timeshift in Applications adds snapshots)
✓ Applications — 1 installed
✗ Broken — mirror unreachable
– Later — needs KDE
1 done · 1 failed · 1 skipped
✗ Broken — mirror unreachable
```

A long step (system upgrade, application install, cache cleaning, Timeshift snapshot, Oh-My-Zsh download) draws a bar
under the running row with the package manager's own phase and percent, an ETA estimated from that percent, and a
speed only when the tool prints one; a tool that gives no percent (an AUR build) shows its stage and the elapsed
time. Nothing is drawn without a terminal (the log file has the full output). Example (an apt upgrade, 65 columns,
from a FakeRunner with recorded apt status lines):

```text
⠋ Base system  1:12
    Installing ━━━━━╸      58% ETA 0:03 Configuring firefox:amd64
[ ] Applications
[ ] Clean up
```

When this run installs Timeshift the snapshot line says so; when `Snapshot` (`optimize.snapshot`) is ticked it reads
`! no snapshot now: snapshot at the end of this run`; with a Timeshift in rsync mode and no end-of-run snapshot it reads
`! no start snapshot (Timeshift rsync is slow) · file backups`. The sudo password is asked before the list opens; if the cached
credentials run out between modules, the list steps aside for the prompt and comes back.

## Deferred modules

These modules are out of the flow (D38). Their code is kept and saved profile answers are ignored, not deleted.
`linop -m <name>` prints the reason and changes nothing.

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
yes, and no driver is changed. Profile keys of the deferred modules: [`MIGRATION.md`](MIGRATION.md).
