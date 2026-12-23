# FAI_LinOP v4.0.0 — Architecture

Status: final for 4.0.0 (M12) — every path below was checked against the repository (`ls`); what differs from the M0 design is
corrected here. Contracts every module builds on.
Decisions referenced: D1, D4–D13, D15, D18–D36. Registry ids in brackets (`fai_linop/data/features.toml`).

## 1. Principles

1. **One axis:** `fai_linop/<domain>/<provider>.py`. No `platforms/`, `interfaces/`, `services/`, `utils/` trees (D34d).
2. **Protect the owner's configuration first** (priority 1): dotfiles are deployed byte-identical except D18; never overwritten
   without diff + journaled backup (D8, D10).
3. **Every system call goes through `CommandRunner`** [SYS-020]; no `subprocess` elsewhere; argv lists only, never shell strings.
4. **Plan before apply.** Every module produces a plan (data) first; dry run prints it; apply executes it; verify checks it.
5. **Explicit registration**, no import-time discovery magic and no `if distro == …` chains: providers declare what they support.
6. **Abstraction only where there is real variation** (package managers, desktops, display back-ends). Trivial code stays functions.
7. **Linux only** (D31); runs as the normal user, elevates single commands (D15); English UI / logs / docs (D21).

## 2. Repository tree (final for v4.0.0)

```text
FAI_LinOP/
├── main.py                    thin: `python3 main.py [--dry-run|--check]` → fai_linop.cli.main (D34c)
├── setup.sh                   thin bootstrap: install uv, sync env, exec `linop` (D1, D5) — no business logic
├── pyproject.toml, uv.lock    entry point `linop` = fai_linop.cli:main; deps: rich, tomlkit (D21); Python >= 3.11 (tomllib)
├── configs/                   owner dotfiles in native formats (D8) — byte-identical, never converted
├── legacy/v2.5/               ArCoN v2.5 copy (reference, never executed)
├── profiles/mrfedai.toml      owner profile (D26)
├── scripts/verify_catalog.py  checks the package mapping against the real repositories (run in the CI containers)
├── .github/workflows/ci.yml   lint, unit (Python 3.11–3.13), containers (Arch, Debian 13, Ubuntu 24.04 / 26.04, Fedora)
├── tests/
│   ├── unit/                  FakeRunner + tmp_path only; never touch the real system
│   ├── golden/                D18 golden files (byte comparison)
│   ├── fixtures/ · data/      detection fixtures · pinned registry ids
│   └── integration/           container.toml + container_check.py (M11; refuses to run outside a container)
├── docs/
└── fai_linop/
    ├── cli.py                 argparse: menu (default), plan, apply, check, dotfiles {deploy,diff,capture}, runs, rollback, resume, reset
    ├── ui/                    menu.py · report.py · progress.py   (rich; works over SSH; no TUI — D21, D34b); the checklist lives in apps/checklist.py
    ├── core/
    │   ├── runner.py          CommandRunner, RealRunner, FakeRunner, Result
    │   ├── firmware_lock.py   commands that never run: firmware, boot loader, raw disk (SYS-055)
    │   ├── module.py          Module base class, Plan, Action, ModuleResult
    │   ├── registry.py        explicit module + provider registry, execution order
    │   ├── flow.py            staged flow (D30) and batch flow (`apply`)
    │   ├── profile.py         load (tomllib) / save (tomlkit) / validate
    │   ├── journal.py         JSON-lines journal (D6)
    │   ├── backup.py          per-file backup (first copy never overwritten)
    │   ├── state.py           paths (D29), run id, lock file
    │   ├── features.py        features.toml loader, FEATURE_REGISTRY.md generator, no-drop check (D36)
    │   ├── preflight.py       disk, network, sudo, speed, live system, root refusal
    │   ├── log.py             log file + console verbosity (D30: short by default, -v for tables)
    │   └── errors.py          exception hierarchy + exit codes
    ├── detect/                distro.py · session.py · hardware.py · gpu.py · monitor.py (EDID) · virt.py · system.py (all facts together) ·
    │                          drivers.py (missing drivers, D38 b)
    ├── package/               base.py · pacman.py · aur.py · apt.py · dnf.py · flatpak.py · mapping.py · repos.py · system.py (system.base) ·
    │                          drivers.py (hardware.drivers)
    ├── require/               resolver.py (D35)
    ├── dotfiles/              deploy.py · capture.py · diff.py · substitute.py (D18 rules)
    ├── fonts/                 manager.py · fallback.py (D34e)
    ├── terminal/              terminator.py · kitty.py · alacritty.py · zsh.py · fish.py · bash.py · starship.py
    ├── desktop/               base.py · gnome.py · hyprland.py · kde.py · xfce.py · generic.py · shortcuts.py · theme.py · wallpaper.py
    ├── display/               select.py (D13) · monitors.py (module) · mutter.py · hyprland.py · kscreen.py · xrandr.py
    ├── apps/                  catalog.py · checklist.py · install.py · services.py
    ├── security/              base.py · tools.py · scan.py · firewall.py (+ ufw.py, firewalld.py) · hardening.py · ssh.py · hardened.py ·
    │                          blackarch.py · dashboard.py
    ├── gaming/                base.py · gaming.py · drivers.py · modeset.py · report.py · arch.py · apt.py · fedora.py
    ├── optimize/              base.py · catalog.py · steps.py · cleanup.py · reports.py
    ├── debloat/               base.py · review.py · gnome.py · protected.py
    ├── recovery/              snapshot.py · rollback.py · resume.py · reset.py (D19) · runs.py · commands.py
    └── data/                  features.toml · packages.toml · apps.toml · requirements.toml · fonts.toml · shortcuts.toml ·
                               optimizations.toml · drivers.toml · profile.template.toml          (all TOML — D9, D34a)
```

Every file listed exists; no placeholders. `requirements.txt` and `install.sh` of the brief are replaced by `uv.lock` and `setup.sh` (D34c).

### Dependency direction

```text
cli → ui → core.flow → modules (terminal, desktop, display, apps, security, gaming, optimize, debloat, recovery)
modules → package, dotfiles, fonts, require, detect → core (runner, journal, backup, profile, log)
```
`core` imports nothing above it. Gaming, terminal, shell and security modules never import `desktop/*` (D12, D34g); they may read
`detect.session` facts.

## 3. Core contracts

### 3.1 CommandRunner [SYS-020]

```text
Result(argv, returncode, stdout, stderr, duration, dry_run: bool)

CommandRunner
  run(argv, *, sudo=False, check=False, timeout=None, input=None, env=None, cwd=None, mutating=True) -> Result
  which(name) -> path | None
```
- `argv` is a list; no `shell=True`. `sudo=True` prefixes `sudo` (never stores a password).
- `mutating=True` + dry run → nothing executes, the call is recorded and returned as `Result(dry_run=True)`;
  read-only probes (`mutating=False`) still run in dry run so the plan is accurate.
- `core/firmware_lock.py` [SYS-055]: a command that writes firmware, the boot loader or a raw disk raises
  `ForbiddenCommand` before it runs, in dry run too, whatever `mutating` says.
- Every call is logged (argv, rc, duration); configured secrets are masked. Default timeout per call; long calls stream progress.
- `FakeRunner` (tests): scripted responses by argv pattern + a record of calls; unit tests assert on that record.
- File writes go through `core.backup` / `dotfiles.deploy`, not through ad-hoc `open()` in modules, so they are journaled too.

### 3.2 Module lifecycle [SYS-024]

```text
class Module:
    id: str                 # e.g. "terminal.zsh"
    title: str
    features: list[str]     # registry ids it implements (checked by the registry test)
    reversible: bool        # False for one-way actions (D16) — shown in the summary
    order: int              # execution order in the staged flow

    detect(ctx) -> Facts            # read-only: what exists now
    validate(ctx, answers) -> list[Problem]   # can it run here? (distro, desktop, deps) — never raises for "unsupported"
    questions(ctx, profile) -> list[Question] # D30: the module's own questions, defaults from the profile
    plan(ctx, answers) -> Plan      # list of Actions; empty plan = nothing to do (idempotency)
    apply(ctx, plan) -> ModuleResult   # executes Actions via runner/backup; journals each step
    verify(ctx, plan) -> list[Check]   # confirms the result (e.g. dconf read-back, mode active, sshd -t)
    rollback(ctx, journal_entries) -> ModuleResult   # undo what this module recorded; honest about what cannot be undone
```

`Action` = `{id, description (one line, D30), kind (command|file|package|service|dconf|…), reversible, needs_reboot, one_way}`.
`ctx` carries `runner`, `detect` facts, `profile`, `journal`, `log`, `dry_run`, `verbose`.

Rules: `plan()` never mutates; `apply()` re-checks and skips Actions already satisfied (idempotent re-runs, resume);
`verify()` failures are reported, not hidden; `rollback()` never claims package removal it did not verify (D6).

### 3.3 Registry [SYS-024]

`core/registry.py` lists modules and providers explicitly (one import line each). Providers declare
`supports(facts) -> bool` (e.g. `AptProvider` for `ID_LIKE` debian/ubuntu, D4). Selection = first provider that supports the
facts; none → "unsupported" in the compatibility report (never a crash, D34j).

**Deferred modules (D38 e, v4.1.0).** One set in the registry, `DEFERRED` (module id → reason), no per-module `if`:
`gaming.setup`, `gaming.drivers` (with the NVIDIA modeset step), `desktop.hyprland`, `display.monitors`,
`security.firewall`, `security.hardening`, `security.ssh`, `security.hardened`, `security.scan`, `security.tools`
(D38 h: security tools are picked in the application list). They stay registered
(`get()` finds them, so `linop rollback` of an older run still works; `all_modules()` lists them for feature claims and
profile keys) but `modules()` / `for_menu()` leave them out: no staged run, menu, `plan` / `apply` or `-m list` sees them.
`linop -m <id or short name>` prints `deferred (D38): <reason>` and exits 0 before the profile is loaded or anything is
detected (zero commands). A menu section whose modules are all deferred says "deferred — D38"; `linop check` names the
set in one line. Profile keys of deferred modules (`[modules]`, `[display]` / `[[display.monitors]]`, `[gaming]`,
`[security]`, `["<id>"]` answers) stay valid, are ignored and are never deleted by a rewrite. Code and module tests stay.

## 4. Flows

### 4.1 Staged flow — `linop` (D30) [SYS-015, SYS-016]

```text
linop
 ├─ refuse root (D15) · Linux only (D31) · load profile · detect (read-only) · show system header (SYS-014)
 ├─ `linop -m NAME` (D37; since v4.3.0 interactive `linop` uses the overview screen, §4.1a): the loop below; `linop menu` (numbered, brief §8):
 │   pick a section (then Enter = next section, n = back) or 11 "full run"
 └─ for module in execution order:
      1. one dim detail line (what the module does), then a short question (D37: ≤ 50 characters, one verb, no brackets;
         one yes/no; default from profile)
      2. module.questions()      (only now — nothing is asked for a module before the previous one finished)
      3. plan = module.plan()   → short summary (one line per action; -v: package names, full tables; diffs ALWAYS shown, D10)
      4. the module applies at once; a second confirmation only when the plan overwrites a file (the question names it,
         e.g. "Overwrite ~/.zshrc?"), has a ONE-WAY step (D16) or removes packages (default no). In a dry run there is
         no second question: the plan prints a "would overwrite" line instead (K-3)
      5. first mutating module only: preflight (disk, network, sudo) + snapshot (D6, SYS-033)
      6. apply → verify → journal → save answers to the profile (tomlkit, keeps comments)
      7. next module
 end: report from the journal (SYS-030) · reboot prompt only if an applied action needs it (SYS-031)
```
Mid-module prompts only when unavoidable: sudo password, AUR PKGBUILD review (D14 remnant). The review (K-201) prints the
PKGBUILD and asks "Build and install from the AUR?" (default no); batch (`linop apply`) and `--yes` skip the AUR package.

### 4.1a Overview flow — `linop`, `linop install`, `linop --dry-run` (D39) [SYS-053, SYS-054]

`OverviewFlow` (`core/flow.py`, a `BatchFlow` subclass) is driven by the `ui/overview.py` screen (↑/↓ + Space / Enter, numbered
without a terminal; the `★` row comes from `core/recommended.py` + `data/recommended.toml`). Start saves the selection, every
ticked module runs detect → validate → plan, ONE summary (with an attention block: overwrites, removals, ONE-WAY; repeated writes /
commands shown once, `ui/report.py`) and the AUR PKGBUILD reviews come before ONE confirmation; then preflight + snapshot once and
every module applies with no question. Stale-plan guard: each module is re-planned right before it applies; a NEW overwrite /
removal / ONE-WAY step not in the summary is not applied and is reported ("changed since the summary — run again"). Journal flow
name `overview` (resume knows it).

### 4.2 Batch flow — `linop apply` [SYS-017]

Saved profile → all module plans → one combined summary → one confirmation (or `--yes`) → apply in order. Opt-in sections stay off
unless the profile enables them (D23, D26).

### 4.3 Dry run — `linop plan`, `python3 main.py --dry-run` [SYS-018]

Same as batch up to the summary; `RealRunner` in dry-run mode; **no system file is written**: profile, journal, state and backups
are not (only the log file of the run is, D14 remnant).

### 4.4 Check — `python3 main.py --check` [SYS-019]

Read-only compatibility report: detection, providers, per-module `validate()`, D35 dependency resolution preview, security state.

## 5. Recovery model (D6) [REC-009…REC-013]

| Piece | Where | Behaviour |
|---|---|---|
| Journal | `~/.local/state/linop/runs/<run-id>/journal.jsonl` | one JSON object per step: `{ts, module, action, kind, status, before, after, backup, reversible}`; always written (except dry run) |
| File backup | `~/.local/state/linop/runs/<run-id>/backup/<abs path>` | before any write; first backup of a path in a run is never overwritten; root files copied via sudo; mode / owner preserved |
| Snapshot | `recovery/snapshot.py` | Btrfs / Snapper / Timeshift when available, once before the first mutating module |
| Rollback | `linop rollback [run-id]` | snapshot restore if one exists, else per-file restore + module `rollback()` in reverse order; package installs reported as "not rolled back" unless verified; a rollback that failed or was interrupted is continued by the next one (finished undo steps are journaled, v4.5.0) |
| Resume | `linop resume` | replays the journal: completed actions skipped, the interrupted module re-planned (no line-number resume); a resume of a resume reads the whole chain (v4.5.0) |
| Reset | `linop reset` (D19) | explicit path / package list in the plan, protected list, verified backup incl. `dconf dump /`, typed `CLEAN` |

## 6. Dotfile pipeline (D8, D10, D11, D18) [CFG-001…CFG-004]

```text
configs/<file> ──read bytes──▶ substitute (only D18 rules for that file) ──▶ rendered bytes
                                                                        │
live file ──read──▶ diff(rendered, live) ──shown always──▶ confirm ──▶ backup(live) + journal ──▶ write ──▶ verify (read back)
```
- D18 rules live in `dotfiles/substitute.py` as a closed table: gno.conf `USER_PLACEHOLDER` + wallpaper keys (+ Ubuntu: gtk-theme / icon-theme → dark Yaru);
  hyprland.conf generated monitor block between the markers; hyprlock.conf Ax-Shell → `linop-colors.conf` source line.
- Golden files in `tests/golden/` assert that rendered − repo = exactly those substitutions (acceptance test of D8).
- `gno.conf` is applied with `dconf load /` in the user's D-Bus session after `dconf dump /` backup; the app-folders reset is scoped
  to `/org/gnome/desktop/app-folders/` (as v2.5).
- `capture` copies live → `configs/` after diff + one confirmation; never automatic (D11).

## 7. Configuration dependency resolver (D35) [CFG-007…CFG-011]

`data/requirements.toml` — per dotfile, a list of requirements:

```toml
[[requirement]]
dotfile = "configs/terminator/config"
kind = "font"            # font | gtk-theme | icon-theme | extension | app | path
name = "Adwaita Mono"
packages = "adwaita-fonts"   # logical id → data/packages.toml mapping (M3)
fallback = "monospace"       # fonts: resolved through the D34e fontconfig chain
```
Resolution per requirement and distro: **native package → Flatpak (where it makes sense, D22) → fallback → "unsupported" report**.
No external downloads for appearance dependencies in v4.0 (owner 2026-11-29). The summary always shows how each one was
satisfied (installed / already present / Flatpak / fallback: X / unsupported). Missing mapping = reported, never guessed.

## 8. Fonts (D34e) [TRM-020…TRM-022]

`fonts/manager.py` detects installed families (`fc-list`), installs mapped packages, runs `fc-cache`, verifies with `fc-match`.
`fonts/fallback.py` writes FAI_LinOP's own file `~/.config/fontconfig/conf.d/50-linop-fallback.conf`:

```xml
<alias binding="same">
  <family>Adwaita Mono</family>          <!-- requested by a dotfile -->
  <accept><family>JetBrains Mono</family><family>Noto Sans Mono</family><family>DejaVu Sans Mono</family></accept>
</alias>
```
The requested font wins when installed; otherwise the profile's preference order (`fonts.monospace`, `fonts.sans`) applies.
No dotfile is changed; no new D18 substitution. The file is journaled and removable by rollback.

## 9. Packages (M3) [SYS-034…SYS-046]

- `package/base.py`: `PackageProvider` — `refresh`, `install(names)`, `remove(names)`, `is_installed`, `exists`, `info` (sizes),
  `search`, `upgrade`, `clean_cache(keep)`, `orphans()`, `impact(names)`.
- Providers: `pacman`, `aur` (yay, optional paru; PKGBUILD review), `apt` (Debian + Ubuntu, one provider, D4), `dnf`, `flatpak`.
- `data/packages.toml`: logical id → per distro a method (`repo`, `aur`, `flatpak`, `ppa`, `copr`, `unavailable` with a reason).
  Names are checked against real repositories by `scripts/verify_catalog.py` in the CI containers.
- `package/repos.py`: third-party repositories (AUR, PPA, COPR, BlackArch, Flathub, multilib) are separate Actions with explicit
  intent and a backup of the file they change (rule 4).

### 9.1 Missing drivers — `hardware.drivers` (D38 b, v4.1.0 1.3) [SYS-052]

FAI_LinOP never installs, changes or removes a driver (D38 a); the one exception is a device that has none.

- Place: order 120, right after `system.base` (later modules may need Wi-Fi / Bluetooth); menu "Applications";
  `linop -m missing-drivers` (`drivers` stays the deferred `gaming.drivers`, which prints its D38 reason).
- `detect/drivers.py` (read-only, CommandRunner probes, sysfs under a root): unbound PCI devices (`lspci -k -nn -D`,
  classes from the table), unbound USB interfaces (`lsusb` + `lsusb -t`; "Vendor Specific Class" only for a vendor a
  rule names — such devices are often driven from user space), firmware load failures in this boot's kernel log
  (`journalctl -k -b`, else `dmesg`; a failure counts only while neither the file nor a file of the same stem is in
  `/usr/lib/firmware` / `/lib/firmware`), Wi-Fi controllers without an ieee80211 phy, Bluetooth controllers without an
  hci. Missing tools / an unreadable log are reported, never a crash.
- `data/drivers.toml`: rules (firmware prefix · PCI vendor/class · USB vendor/class) → one package per column
  (arch / debian / ubuntu / fedora). No rule / no column = "no package known, reported"; a name the repositories do
  not offer is reported (no repository added, no AUR, no Flathub). No GPU device rule: the open driver ships with the
  kernel; nouveau-driven NVIDIA is not missing. Graphics firmware rules (`report_only`) are reported, never installed;
  a graphics driver in `packages.extra` / `packages.custom_file` is reported by `apps.install`, never queued (v4.7.0).
  Ubuntu's `ubuntu-drivers` is not a source (proprietary GPU / DKMS).
- Flow: nothing missing → passed over with "no missing driver" (`skip_reason`, nothing asked); missing but nothing
  installable → passed over with the report; otherwise one yes (default no) naming the packages → one native install
  (`needs_reboot`) → verify (installed; "reboot needed" while the device still waits). Only installs: `removes` is
  empty, `debloat/protected.py` is untouched. Not reversible (D6).

## 10. Desktop and display

- `desktop/base.py`: `DesktopAdapter` — `apply_theme`, `apply_shortcuts(model)`, `apply_fonts`, `instructions()` (generic fallback).
  GNOME and Hyprland deploy their native files (D8); KDE / XFCE generate from the portable shortcut model (D34f, D34g).
- `desktop/shortcuts.py`: the model is extracted from gno.conf + hyprland.conf into the profile; a unit test checks the model
  against both files; conflicts are detected and never overwritten without consent.
- `display/select.py` (D13): monitors matched by EDID identity; mode = maximum supported, tie-break resolution first
  (profile `display.tie_break = "resolution"|"refresh"`); apply via `mutter.py` (D-Bus DisplayConfig; Mutter persists `monitors.xml`),
  `hyprland.py` (generated block, D18 #2), `kscreen.py`, `xrandr.py`; verify active mode, fall back to the next best, report.
  Layout (position, scale, primary) comes from the profile; rollback re-applies the captured previous layout.
- v4.1.0 (D38 e): `display.monitors` and `desktop.hyprland` are deferred (§3.3) — monitors are set in GNOME Settings;
  monitor detection and the system header / `linop check` report stay. `desktop.gnome` never depended on the monitor
  module (it applies gno.conf with no monitor step). The code above and its tests are kept.

## 11. Profile (D9, D21, D26)

`profiles/<name>.toml`, read with `tomllib`, rewritten with `tomlkit` (comments and order kept). Sections: `[modules]` (on/off),
`[packages]` (groups, extra, custom_file), `[terminal]`, `[shell]`, `[fonts]`, `[desktop]`, `[display]` (monitors, tie_break),
`[shortcuts]`, `[wallpaper]` (default none → solid black, `repo`), `[security]`, `[gaming]`, `[cleanup]`, plus `[profile]`, `[apps]`,
`[theme]`. Module ids in `[modules]` are of the form `"terminal.zsh"`. No hardware assumptions:
monitors are referenced by identity, not connector. `data/profile.template.toml` documents every key.

## 12. Paths and names (D29)

| What | Path |
|---|---|
| user config | `~/.config/linop/` |
| state, journal, backups, logs | `~/.local/state/linop/` |
| fontconfig fallback | `~/.config/fontconfig/conf.d/50-linop-fallback.conf` |
| Hyprlock fallback colours | `~/.config/hypr/linop-colors.conf` |
| sysctl drop-in | `/etc/sysctl.d/99-linop-security.conf` |
| sshd drop-in | `/etc/ssh/sshd_config.d/10-linop.conf` |
| environment variables | `LINOP_*` |

## 13. Errors, exit codes, output

Exceptions derive from `LinopError` (`errors.py`): `UnsupportedSystem`, `PreflightFailed` (→ `RootRefused`), `PlanError`,
`ApplyError` (→ `CommandFailed`), `BackupError`, `ProfileError`, `UserAbort`; `AlreadyRunning` (run lock) lives in `state.py`. Exit codes: 0 ok · 1 failure · 2 usage · 3 partial (some actions failed) · 4 unsupported system · 130 aborted.
A planning error is a failure (exit ≠ 0). Console output is short by default (one line per action); `-v` adds package names and
tables; everything is also written to the log file (D30).

## 14. Testing strategy (rule 3)

| Level | What | Where |
|---|---|---|
| UNIT | every module with FakeRunner + `tmp_path`; golden D18 files; registry no-drop test; profile round-trip | `tests/unit`, `tests/golden` |
| INTEGRATION | real runs in Arch / Debian 13 / Ubuntu 24.04 / 26.04 / Fedora containers (packages, files) | `tests/integration` (M11) |
| VM | desktop sessions (GNOME, Hyprland, KDE, XFCE) | manual / scripted, labelled |
| NATIVE | owner's Ubuntu 26.04 laptop, GNOME on Wayland, AMD + NVIDIA (D20): desktop, hardware detection, monitors | owner-run checklist |

Containers never validate hardware, GPU, monitors, gaming or desktop behaviour. Labels in `COMPATIBILITY_MATRIX.md` only from runs.
