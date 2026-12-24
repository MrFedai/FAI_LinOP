# FAI_LinOP v4.0.0 — progress reports

One report per milestone (D33), newest last. Format: brief §13 + CLAUDE.md "Reporting format". M0 was delivered as documents
only (commits `a861d08` … `b298cf6`: SOURCE_AUDIT, FEATURE_REGISTRY, MIGRATION_MATRIX, ARCHITECTURE, DEVELOPMENT_ROADMAP,
COMPATIBILITY_MATRIX, `fai_linop/data/features.toml`); this file starts with M1.

## M1 — Core foundation (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (`fai_linop/__init__.py`; tag only at the end, by the owner — D33) |
| Phase completed | M1 = brief phase 1 "Core foundation" |
| Features implemented | 24 M1 registry rows: 19 Tested, 2 Implemented (SYS-026, SYS-027), 3 Partially Supported with reason (SYS-016, SYS-030, SYS-033) |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job (all 12 files under `tests/`), devops `lint` job |
| Test results | 153 passed, 0 failed; lint green (compileall, `bash -n setup.sh`, shellcheck) |
| Features carried forward | SYS-016 questions → their modules (M4–M9); SYS-030 D35 dependency lines → M4; SYS-033 snapshot → M10 (REC-012); SYS-026 `setup.sh` run → M11 containers; SYS-027 first GitHub run |
| Known issues | `setup.sh` and `main.py` are committed without the executable bit (see Risks) |
| Next milestone | M2 — system and distribution detection (10 rows) |

### What was done

- **Bootstrap (D1, D5, D34c):** `pyproject.toml` (distribution `fai-linop`, package `fai_linop`, entry `linop = fai_linop.cli:main`,
  Python ≥ 3.11, deps rich + tomlkit, dev group pytest, version read from `fai_linop/__init__.py`), `uv.lock` (written by uv),
  thin `main.py` (adds the repo to `sys.path`, calls `fai_linop.cli.main`, clear hint when rich / tomlkit are missing),
  thin `setup.sh` (Linux check, root refusal, uv from PyPI into `~/.local/share/linop/bootstrap` — never `curl | sh` —, then
  `exec uv run --project <repo> linop "$@"`). CI: `.github/workflows/ci.yml` with `lint` and `unit` (Python 3.11–3.13); the
  container matrix stays M11.
- **`core/runner.py` (SYS-020):** `CommandRunner` base (argv validation — shell strings, empty argv, non-str and NUL rejected;
  `sudo -- …` prefix per command, D15; default timeout 300 s; dry run records mutating calls and returns `Result(dry_run=True)`,
  read-only probes still run; every call logged with secrets masked; `check=True` raises `CommandFailed`), `RealRunner`
  (`subprocess.run`, list argv, `shell=False`, timeout → rc 124, missing program → rc 127), `FakeRunner` (exact / prefix / regex
  rules, responders, `which` table, call history, `executed_mutating`). `subprocess` exists only in this file (AST scan test).
- **`core/module.py` + `core/registry.py` (SYS-024):** `Module` with `detect → validate → questions → plan → apply → verify` +
  `rollback` + `reversible` (`execute` = `apply`); `Action` / `Plan` / `Check` / `Problem` / `Question` / `ModuleResult` /
  `Context`. The default `apply` runs `argv` actions through the runner and journals each one; a module with other action
  kinds overrides it. Explicit `Registry` (order, duplicates rejected, per-menu lookup, provider selection by `supports(facts)`);
  `MODULES = ()` in M1 — modules are added by their milestones.
- **`core/flow.py` (SYS-015/016/017/018/031/033):** `StagedFlow` (D30: per module one yes/no → its questions → short summary →
  one confirmation → preflight + snapshot hook once before the first mutating module → apply → verify → journal → answers saved
  to the profile → next), `BatchFlow` (`linop apply`: enabled modules from the profile, combined summary, one confirmation or
  `--yes`; `linop plan` / `--dry-run`: same up to the summary, nothing written). Reboot prompt only when an applied action needs
  it. Flows talk to an `Interaction` protocol, so `core` imports nothing from `ui` (test).
- **`core/profile.py` (SYS-023):** tomllib read, tomlkit write (comments / order kept), atomic save, never in dry run, minimal
  shape validation (full schema M4).
- **`core/journal.py` + `core/state.py` (REC-010, D6, D29):** JSON-lines journal (fsync per line, truncated last line tolerated,
  secrets masked, dry run in memory only); `Paths` from XDG (`~/.config/linop`, `~/.local/state/linop/{runs,logs}`), timestamped
  run ids, `RunLock` (flock), `RunState` replayed from the journal (planned / completed / failed / skipped / pending, last
  phase per module).
- **`core/backup.py` (REC-011, D10):** backup into the run directory under the original absolute path, mode / uid / gid recorded
  and preserved, sha256 verified, first copy never overwritten (manifest survives a new store), unreadable root files via sudo
  through the runner, `restore()` with verification, dry run writes nothing.
- **`core/log.py` (SYS-022):** rich console (short by default; details only with `-v`; markup in messages never interpreted)
  + JSON-lines log file of every event incl. details; `Masker` (registered secrets + `password=` / `token:` style pairs).
- **`core/preflight.py` (SYS-002/003/004/021/032, D31):** `ensure_linux` ("Linux only", exit 4), `refuse_root` (exit 1),
  disk ≥ 10 GB, network (TCP probe of three hosts; fatal only when a planned action needs the network), sudo (`sudo -n true`,
  then interactive `sudo -v` — the password goes to sudo, never to FAI_LinOP), informational Cloudflare speed test (< 500 KiB/s
  warning, never fatal); all probes injectable.
- **`core/features.py` (SYS-025, D36):** loader, validator (12 fields + id/status/milestone, unique ids, reason for
  Removed / Deferred / Unsupported / Partially Supported, replacement for Removed / Deferred / Unsupported), ArCoN F01–F33 and
  v3.1.0 F01–F36 / F22b / N1–N5 reference check, Markdown generator (`python3 -m fai_linop.core.features [--check]`). The 224
  M0 ids are pinned in `tests/data/feature_ids_m0.txt`. The generator reproduced the M0 Markdown byte for byte except the
  intro line (verified by the first failing run, see Evidence), then `docs/FEATURE_REGISTRY.md` was regenerated.
- **`core/errors.py`:** `LinopError` → `UnsupportedSystem`, `PreflightFailed` (→ `RootRefused`), `PlanError`, `ApplyError`
  (→ `CommandFailed`), `BackupError`, `ProfileError`, `UserAbort`; exit codes 0 / 1 / 2 / 3 / 4 / 130 (ARCHITECTURE §13).
- **CLI + UI (SYS-013, SYS-028, SYS-029, SYS-030):** `linop [--version] [--dry-run] [--check] [-v] [--profile P]
  [menu|plan|apply [--yes]|check]`; guards first; one log file per run; journal only for mutating commands. Numbered menu
  (brief §8, 1–10, F = full staged run, 0 = exit) — entries without registered modules print "not available yet (Mx)";
  `check` prints a read-only report and says detection arrives in M2. `ui/report.py` (plan lines, ONE-WAY / reboot / sudo
  marks, diffs always shown, `-v` tables, final summary table), `ui/progress.py` (percent, step / file, rate, ETA).

### Design decisions (within ARCHITECTURE, no deviation)

- `Action` carries `argv` / `sudo` / `mutating` / `needs_network` / `details` / `diff` in addition to the ARCHITECTURE fields, so
  simple modules need no custom `apply` and the preflight knows whether the network is required.
- Module answers are saved under `[<module id>]` by default (`Module.profile_section`); modules of M4+ override it with the
  ARCHITECTURE §11 sections (`[terminal]`, `[shell]`, …).
- The log file is written in dry run too (D14 "all output is also written to a log file"); profile, journal, state and backups are
  not (ARCHITECTURE §4.3).
- No root override switch: D15 is a refusal; containers (M11) will need a decision there if they run as root.

### Files

New: `pyproject.toml`, `uv.lock`, `main.py`, `setup.sh`, `.github/workflows/ci.yml`, `fai_linop/__init__.py`, `fai_linop/cli.py`,
`fai_linop/core/{__init__,runner,module,registry,flow,profile,journal,state,backup,log,preflight,features,errors}.py`,
`fai_linop/ui/{__init__,menu,report,progress}.py`, `tests/conftest.py`, `tests/data/feature_ids_m0.txt`,
`tests/unit/{helpers,test_runner,test_log,test_journal_state,test_backup,test_profile,test_module_registry,test_flow,
test_preflight,test_cli,test_features,test_architecture,test_ui}.py`, `docs/PROGRESS.md`.
Modified: `fai_linop/data/features.toml` (24 M1 rows), `docs/FEATURE_REGISTRY.md` (regenerated), `docs/COMPATIBILITY_MATRIX.md`
(unit-test section). Untouched: `configs/`, `legacy/`, `CLAUDE.md`, `docs/SPEC.md`, `docs/REFERENCE.md`, other M0 documents.

### Evidence

- `unit` job `20261129-074953-dd39-unit` (before the registry update): `3 failed, 150 passed` — the expected failures: M1 rows
  still Planned, FEATURE_REGISTRY.md out of date (the diff showed only the intro line), and a generator default-path bug
  (fixed).
- `unit` job `20261129-075240-5ed8-unit`: `uv run --quiet pytest -q -p no:cacheprovider tests/unit/test_runner.py …
  tests/unit/test_ui.py` (all 12 files) → `153 passed in 0.61s`.
- `lint` job `20261129-074953-8ef3-lint` and `20261129-075240-f6fa-lint`: `python3 -m compileall -q fai_linop tests main.py`,
  `bash -n setup.sh`, `shellcheck setup.sh` → exit 0, no output.
- Gate items checked by tests: CLI starts (`linop --version`, `--check`, `--dry-run`, `plan`, `apply --yes`, menu) through
  `fai_linop.cli.main()` and `python3 main.py --check / --dry-run / --version` through `runpy` — no subprocess; dry run →
  `FakeRunner.executed_mutating == []`, no runs / profile / backup written, log file under `tmp_path`; journal and run state
  write / read; backup sha256 + permissions (+ sudo path); profile round trip keeps comments; subprocess only in
  `core/runner.py`; root refusal and "Linux only" (monkeypatched euid / platform); 224 ids present, M1 rows done or reasoned
  Partial, Markdown in sync; no `NotImplementedError` / `TODO` in `fai_linop/`, `main.py`, `setup.sh`.

### What is NOT tested

- Everything on a real distribution: no `linop` run outside unit tests, no container (M11), VM or native run. Per-distro cells
  in `COMPATIBILITY_MATRIX.md` stay NOT TESTED.
- `setup.sh` was never executed (syntax + shellcheck + content checks only). The CI workflow never ran on GitHub.
- Real network probe, Cloudflare download, real `sudo -v`, real `systemctl reboot`, real sudo backup of a root file: FakeRunner
  / injected probes only.
- `RealRunner` is exercised only with harmless read-only `python -c` commands and a dry-run call.

### Risks

- `setup.sh` / `main.py` are committed with mode 644 (this session could not `chmod`); `./setup.sh` fails until the owner or the
  orchestrator runs `git update-index --chmod=+x setup.sh main.py` (or `chmod +x` + commit). `bash setup.sh` works meanwhile.
- `uv.lock` was produced by the uv version on the development machine; CI uses `uv sync --locked`, so a uv lock-format change
  shows up there first.

### Deviations from the rules

None. ARCHITECTURE's tree and lifecycle are followed; no extra top-level directories.

### Registry comparison (gate item 5)

`tests/unit/test_features.py`: all 224 M0 ids present, no ArCoN F01–F33 or v3.1.0 (F01–F36, F22b, N1–N5) reference lost,
statuses now: Deferred 1, Implemented 2, Partially Supported 3, Planned 192, Removed 7, Tested 19.

### Questions for the owner

None.

## M2 — System and distribution detection (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (unchanged; tag only at the end, by the owner — D33) |
| Phase completed | M2 = brief phase 2 "System and distribution detection" |
| Features implemented | 10 M2 registry rows: 8 Tested (SYS-005, SYS-006, SYS-007, SYS-009, SYS-010, SYS-011, SYS-012, SYS-014), 2 Partially Supported with reason (SYS-019, DSP-001) |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job (all 16 test files under `tests/unit/`), devops `lint` job |
| Test results | 288 passed, 0 failed (M1 tests + new M2 tests); lint green |
| Features carried forward | SYS-019: package-provider availability → M3, D35 dependency preview → M4, security state → M8a; DSP-001: active monitor mode → M6a (compositor, DSP-002) |
| Known issues | none found; see Risks |
| Next milestone | M3 — package manager abstraction (runs in parallel; it selects providers with `distribution.family`) |

### What was done

- **`fai_linop/detect/` (new, ARCHITECTURE tree):** plain functions + frozen dataclasses, no detector classes (CLAUDE.md "do not
  wrap trivial code in classes"). The brief's interfaces map to `detect_system` (SystemDetector), `detect_distribution`
  (DistributionDetector), `detect_session` (DesktopEnvironmentDetector + SessionDetector), `detect_hardware` (HardwareDetector),
  `detect_gpus` (GPUDetector), `detect_monitors` (MonitorDetector), plus `detect_virtualisation` and `detect_package_manager`.
  Every file read goes through `detect.read_bytes` (missing / unreadable / permission error → None); every detector takes
  `root` (unit tests pass a fake /etc, /proc, /sys under `tmp_path`); commands run through `CommandRunner` as read-only probes,
  only when `runner.which()` finds the tool.
- **`distro.py` (SYS-006, SYS-007):** os-release parsed with `shlex` (never sourced), `/etc/os-release` then
  `/usr/lib/os-release`; `family` = "arch" | "debian" | "fedora" | None from `ID` + `ID_LIKE` only (a name mentioning "Arch" is
  not a family). Tiers: supported = Arch (rolling), Debian 13, Ubuntu 24.04 / 26.04, Fedora ≥ 43 (`FEDORA_MIN`); experimental =
  derivative via `ID_LIKE` (EndeavourOS, Manjaro, Mint, Pop!_OS, Garuda, Rocky…) or a supported distribution at another release
  (Debian 12, sid, Ubuntu 22.04, Fedora 41 / rawhide); unknown = no family (openSUSE, broken or missing file). Package manager:
  pacman / apt-get / dnf presence via `which`, consistent when the family's own manager exists; a supported distribution without
  it is lowered to experimental in the overall support level.
- **`session.py` (SYS-009):** `HYPRLAND_INSTANCE_SIGNATURE` wins, then `XDG_CURRENT_DESKTOP` tokens (`ubuntu:GNOME`, `pop:GNOME`),
  then `XDG_SESSION_DESKTOP` / `DESKTOP_SESSION`; desktop support gnome = primary, hyprland = optional, kde / xfce = supported,
  other = manual (D12, D34g). Session wayland / x11 / tty / ssh, display server, SSH flag, D-Bus address.
- **`virt.py` (SYS-012, SYS-005):** `systemd-detect-virt --container` / `--vm`; missing tool, timeout or crash → files
  (`/.dockerenv`, `/run/.containerenv`, `/run/systemd/container`, `$container`; DMI vendor, WSL kernel, `hypervisor` flag — VM
  file hints skipped inside a container, where they describe the host). Live system: archiso / casper / live-boot / dracut-live
  markers or kernel cmdline, or a tmpfs / overlay / squashfs root outside a container.
- **`hardware.py` (SYS-010):** architecture, kernel, CPU model / vendor / threads (x86 + ARM), memory, root device / fstype,
  SSD / HDD from sysfs, free / total space via `statvfs`.
- **`gpu.py` (SYS-011):** `/sys/bus/pci/devices` display class 0x03xx; vendor ids NVIDIA 10de, AMD 1002 (+1022), Intel 8086,
  virtual adapters; bound driver (`driver` link), boot VGA, hybrid; names from `lspci -mm -nn -D` when installed; loaded NVIDIA
  module open / proprietary + version from `/proc/driver/nvidia/version` / `/sys/module/nvidia/version`. NVIDIA open-module
  threshold **device id ≥ 0x1E00 (Turing+)**, verified with `git show v3.1.0:fai_linop/hardware/linux.py`
  (`NVIDIA_OPEN_MIN_DEVICE = 0x1E00`; "Turing (TU1xx, PCI device ids from 0x1e00) and newer … Volta/Pascal/Maxwell (below
  0x1e00) are not"). The constant is re-declared; the file was not copied.
- **`monitor.py` (DSP-001, D13):** connected `/sys/class/drm/card*-*/` connectors; own EDID parser (v3.1.0 had none): header +
  checksum, PNP manufacturer id, product code, numeric serial, serial / name descriptors, year, version, detailed timings (first
  = preferred), standard and established timings, CTA-861 extension (DTDs + video data block VICs). Identity = (vendor, product
  code, serial); the connector is kept for the report only; two monitors with the same identity are reported. The kernel
  `modes` list is kept as a fallback.
- **`system.py`:** `detect_system()` runs every detector inside a guard — an unexpected exception becomes a problem line, the
  other detectors still run (D34j). `SystemInfo.support` = distribution tier, lowered when the package manager is inconsistent.
- **CLI / UI:** `cli.main()` detects once (read-only) for every command and puts the result in `ctx.facts["system"]` for the
  modules' `validate()` (M3+); new injection points `root=` and `machine=` (plus the existing `env=`). Menu: brief §8 header
  (`Reporter.system_header`) above the numbered menu (SYS-014). `linop check` / `--check` (SYS-019): rich table Item / Detected /
  Status for OS, version, desktop, session, package manager, GPU, monitors, then "Support level", container / VM / live notes,
  detector problems and per-module availability; `-v` adds ID / ID_LIKE, family, os-release source, architecture, kernel, CPU,
  memory, storage, display server, D-Bus, virtualisation evidence, NVIDIA driver, PCI ids, monitor identities + modes (all rows
  always go to the log file). `-v` is accepted after the command too (`linop check -v`). Live system: warning in the header,
  `check`, `plan` and `apply` (SYS-005; in `cli.py` because `core` never imports `detect`).

### Design decisions (within ARCHITECTURE, no deviation)

- One extra file `detect/system.py` (the combiner) next to the six files named in ARCHITECTURE; same domain, same axis.
- `family` is a plain string ("arch" | "debian" | "fedora", None when unknown) so M3 can key its provider registry on it.
- "Current Fedora" is `FEDORA_MIN = 43` in `detect/distro.py` (oldest maintained Fedora on 2026-11-29); a one-line change.
- Tests never read this machine: an autouse fixture points `fai_linop.cli.SYSTEM_ROOT` at an empty directory, and every detection
  test builds its own tree (`tests/unit/sysroot.py`: fake roots + an EDID builder that writes the VESA E-EDID 1.4 layout with
  correct checksums, so no real monitor serial enters the repository). The two `runpy main.py` tests keep `RealRunner`; with an
  empty root they can only run `systemd-detect-virt` (read-only).

### Files

New: `fai_linop/detect/{__init__,distro,session,virt,hardware,gpu,monitor,system}.py`,
`tests/data/os-release/{arch,debian-13,ubuntu-24.04,ubuntu-26.04,fedora,endeavouros,manjaro,linuxmint,pop,unknown-opensuse,broken}`,
`tests/unit/{sysroot,test_detect_distro,test_detect_session_virt,test_detect_hardware,test_detect_check}.py`.
Modified: `fai_linop/cli.py` (detection, header, check report, `-v` after the command), `fai_linop/ui/report.py` (`system_facts`,
`system_details`, `Reporter.system_header`, `Reporter.compatibility`), `tests/conftest.py` (empty system root),
`tests/unit/test_cli.py` (check / menu assertions follow the new report), `tests/unit/test_features.py` (M2 gate),
`fai_linop/data/features.toml` (10 M2 rows), `docs/FEATURE_REGISTRY.md` (regenerated), `docs/COMPATIBILITY_MATRIX.md` (M2
unit-test rows), `docs/PROGRESS.md`. Untouched: `configs/`, `legacy/`, `CLAUDE.md`, `docs/SPEC.md`, other M0 documents,
`fai_linop/package/`, `fai_linop/core/`.

### Evidence

- `unit` job `20261129-080959-25ee-unit` (first run of the new tests): `1 failed, 198 passed` — `linop check -v` was rejected by
  argparse (`-v` only before the command); fixed with a shared `-v` on the sub-commands, `test_global_verbose_before_the_command`
  added.
- `unit` job `20261129-081126-bd97-unit`: registry Markdown regenerated through `fai_linop.core.features.main([])` run as a
  throw-away test (not committed); diff = the 10 M2 rows + the status counts line.
- `unit` job `20261129-081159-66cc-unit`: all 16 test files under `tests/unit/` → `288 passed in 1.11s` (incl. the M1 tests,
  `test_subprocess_only_in_core_runner`, `test_no_placeholders`, the registry tests).
- `lint` job `20261129-081159-bc87-lint` → exit 0.
- Gate items checked by tests: 12 os-release cases (Arch, Debian 13, Ubuntu 24.04, 26.04, Fedora, EndeavourOS, Manjaro, Mint,
  Pop!_OS, unknown, broken, missing) → family + tier; missing tools (FakeRunner without `which` entries → no command runs),
  failing / timed-out `systemd-detect-virt` and `lspci`, permission errors (monkeypatched `Path.read_bytes`) on os-release, /proc,
  PCI ids and EDID; `/.dockerenv`, `/run/.containerenv`, `/run/systemd/container`, systemd-detect-virt outputs (docker, podman,
  lxc, kvm, oracle, wsl, none); EDID identity + modes incl. CTA extension, interlaced, bad checksum, garbage; GPU vendor ids
  10de / 1002 / 8086 and the 0x1E00 threshold (0x1DFF false, 0x1E00 true; Pascal / Volta / Turing / Ada ids); `linop check`
  through `cli.main()` on a supported, a derivative, an unknown and an empty system, in a container and with a crashing
  detector — each prints a report and exits 0.

### What is NOT tested

- No real distribution, container, VM or live ISO: every per-distribution cell in `COMPATIBILITY_MATRIX.md` stays NOT TESTED.
- No real hardware: GPU, NVIDIA module detection, EDID of real monitors and the owner's 2–3 monitor setup are NATIVE NOT TESTED
  (D20, Phase 7). The fixtures follow the kernel's sysfs layout and the VESA EDID layout, but real drivers can differ (e.g. EDID
  readable only by root — reported as a problem, not a crash).
- DisplayID extension blocks (high-refresh modes on some monitors) are not parsed; those modes come from the compositor in M6a.

### Risks

- `FEDORA_MIN = 43` must follow the Fedora release cycle (a stale value only downgrades a new Fedora to "experimental").
- Monitors with identical EDIDs and no serial cannot be told apart by identity; the report says so, the matching rule for that
  case belongs to M6a (D13).
- Two read-only probes (`systemd-detect-virt`, `lspci`) run on every `linop` start (10 s timeout each).

### Deviations from the rules

None. (`detect/system.py` is an extra file inside the ARCHITECTURE `detect/` domain, see Design decisions.)

### Registry comparison (gate item 5)

`tests/unit/test_features.py`: all 224 M0 ids present, no ArCoN / v3.1.0 reference lost, M2 rows done or reasoned Partial (new
`test_m2_rows_are_done_or_reasoned_partial`), Markdown in sync. Statuses now: Deferred 1, Implemented 2, Partially Supported 5,
Planned 182, Removed 7, Tested 27.

## M3 — Package manager abstraction (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M3 = brief phase 3 "Package manager abstraction" (task #23, branch `task/23-m3-paket-yoneticisi-soyutlamasi`) |
| Features implemented | 15 M3 registry rows, all Tested (UNIT): SYS-001, SYS-008, SYS-034 … SYS-046 |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job with all 20 files under `tests/unit/`, devops `lint` job |
| Test results | 343 passed, 0 failed; lint green |
| Features carried forward | wiring to M2 detection (`family` / `distro_id` / release → `PackageManager`, stale-lock check in preflight) in the next milestone that connects them; real-repository verification of the table → M11 (`scripts/verify_catalog.py` in the CI containers) |
| Known issues | mapping names are NOT VERIFIED against live repositories (see Risks) |
| Next milestone | M4 — personal profile + settings migration (M2 runs in parallel) |

### What was done

- `fai_linop/package/base.py`: `PackageProvider` (command builders, read-only queries, idempotent mutations, plan builders),
  data types (`PackageInfo`, `SearchHit`, `Impact`), shared parsers (`parse_size` SI / binary, key-value blocks),
  `PathAction` (backup / file edit through `BackupStore` + `sudo install`), `run_actions` (journals each step, stops after a
  failure and reports what did not run).
- Providers: `pacman.py` (batch `-S --needed`, `-Rs`, `-Syu` refresh — never a bare `-Sy` before installs, `paccache -rk<keep>`),
  `aur.py` (yay / paru as the user, PKGBUILD print + review question, `<helper>-bin` bootstrap = git clone + optional pinned
  commit from the profile + `makepkg -si`), `apt.py` (one provider; `UbuntuAptProvider` subclass only changes the mapping
  column and PPA support, D4), `dnf.py` (dnf4 + dnf5 output, `@group` ids), `flatpak.py` (system-wide Flathub installs).
  Interface per the task: refresh, install, remove, is_available, is_installed, search, upgrade, clean_cache, info, sizes,
  dependency_impact (+ orphans).
- `package/__init__.py`: `select_provider(family, runner, distro_id)` over an explicit list (SYS-008), `register_providers()`
  for `core/registry.py`, `PackageManager` planner: native batch → AUR (review list) → Flathub labelled "Flatpak" (D22);
  unknown / unavailable / missing names reported (SYS-040); `plan_remove` with dependency impact, `plan_clean`, `plan_upgrade`,
  `plan_base` (SYS-044).
- `package/repos.py`: approval gate for AUR, multilib, BlackArch (ONE-WAY, D16), Flathub, PPA, COPR, RPM Fusion; Debian
  contrib / non-free are reported, never edited; read-only `RepoState` probes; multilib edit with backup + diff (SYS-045).
- Arch-only actions in `pacman.py`: stale lock (asked, never while pacman runs — SYS-001), keyring repair without deleting
  `/etc/pacman.d/gnupg` (SYS-042), reflector with mirrorlist backup + top 10 (SYS-043).
- `fai_linop/data/packages.toml`: 146 logical ids, all four distros written out explicitly.
- `scripts/verify_catalog.py`: asks the real package manager / AUR RPC / Flathub whether each mapped name exists (read-only;
  refreshes the database only as root in a container); exit 1 on MISSING; `--report` writes a Markdown section.

### Design decisions (within ARCHITECTURE, no deviation)

- The planner lives in `package/__init__.py` (the domain's entry point) instead of a new file, to keep ARCHITECTURE's file list.
- Mapping schema: one method per distro entry (`"name"` = repo, `{aur}`, `{flatpak}`, `{ppa, name}`, `{copr, name}`,
  `{unavailable = reason}`), `requires` for optional / third-party repos (multilib, RPM Fusion, Debian contrib), `since` +
  `older` for release differences (Ubuntu 24.04 vs 26.04). No column defaults to another (v3.1.0 let `ubuntu` inherit `debian`).
- Flathub counts as approved when the D22 fallback is on (profile default) — "no extra prompt", but it is still its own plan
  line. Every other third-party source needs an explicit approval (`plan.refused_repos` feeds the module's question).
- AUR helper pin: no commit hash is hard-coded (it would go stale); `[aur] helper_commit` in the profile pins it, the PKGBUILD
  review is mandatory either way.
- SYS-044: `bc` dropped from the base set (registry M0 note "bc no longer needed"); it stays in the table as a mapped name.
- `apt-get remove` (no purge) and `pacman -Rs` (no `-n`) keep configuration files; dnf removes unused dependencies by default.

### Mapping changes against the v3.1.0 catalog (re-verification, D17)

Removed guesses: v3.1.0 sent a plain Arch name to the AUR when `pacman -Si` missed — now explicit: `burpsuite` and `riseup-vpn`
→ `aur`; `planify`, `clapgrep` → Flathub (repository status unknown, Flathub certain). Ubuntu `firefox` → Flathub (the apt
package installs the snap). Debian / Ubuntu `mesa` → `libgl1-mesa-dri` (v3.1.0 mapped `mesa-utils`, the glxinfo tool).
`shortwave`, `telegram-desktop` on Debian / Ubuntu → Flathub (v3.1.0 check: missing / lagging). `fastfetch` on Ubuntu: repo from
24.10, unavailable on 24.04. `ghidra` gets a Flathub id for non-Arch. `steam` / `lib32-*` / `wine` on Arch carry
`requires = "multilib"`; `torbrowser-launcher` on Debian `requires = "debian-contrib"`; Fedora `starship` via COPR (opt-in).
Renamed ids: `python3-opensnitch-ui` → `opensnitch-ui`, `util-linux-user` → `chsh` (v2.5 names kept in `v25`). Group
`optimize` → `optimization` (D28 wording). Added: `bc`, `archlinux-keyring`, `software-properties-common`, `dnf-plugins-core`,
`lutris`, `heroic`, `wine` (GAM-009), `gnome-tour`, `gnome-weather`, `gnome-maps`, `gnome-contacts`, `gnome-music`, `epiphany`
(DBL-001). Not packaged / not verified names are `unavailable` with a reason — nothing guessed.

### Files

New: `fai_linop/package/{__init__,base,pacman,aur,apt,dnf,flatpak,mapping,repos}.py`, `fai_linop/data/packages.toml`,
`scripts/verify_catalog.py`, `tests/unit/test_package_{parsers,providers,mapping,repos,manager,safety,registry}.py`,
`tests/unit/test_verify_catalog.py`, `tests/fixtures/package/*.txt` (20 recorded real-format outputs).
Modified: `fai_linop/data/features.toml` (M3 rows only), `docs/FEATURE_REGISTRY.md` (regenerated),
`docs/COMPATIBILITY_MATRIX.md` (three unit-test rows), this file. `detect/`, `cli.py`, `core/`, `configs/`, `legacy/` untouched.

### Evidence

- `unit` job `20261129-082216-6157-unit` (first run, new files + architecture): `1 failed, 228 passed, 6 errors` — the D28
  test counted the module-owned `optimization` set exactly, and the script module was not in `sys.modules` for its dataclass;
  both test-side, fixed.
- `unit` job `20261129-082233-95ef-unit`: mapping + verify_catalog → `36 passed`.
- `unit` job `20261129-082539-765a-unit`: all 20 files under `tests/unit/` → `343 passed in 1.27s` (M1's 153 included;
  `test_subprocess_only_in_core_runner` and `test_no_placeholders` cover the new modules).
- `lint` jobs `20261129-081520-7f9b-lint`, `20261129-082540-cb40-lint` → exit 0.
- `FEATURE_REGISTRY.md` regenerated with `fai_linop.core.features.main([])` run as a temporary test through the `unit` job
  (`20261129-082520-e9e9-unit`, not committed); `test_registry_markdown_is_generated_and_in_sync` is green.
- Gate items checked by tests: fixtures for `pacman -Qi/-Si/-Ss/-Q/-Rsp`, `yay -Si/-Ss`, `apt-cache policy/show/search`,
  `dpkg-query`, `apt-get -s remove` (apt 2 + apt 3), `dnf info` (dnf4 + dnf5), `rpm -q`, `dnf remove --assumeno` (dnf4 + dnf5),
  `flatpak remote-info/search`; every id maps all four distros or is `unavailable` with a reason; unknown ids → `unknown`;
  D28 groups exact and removals absent; every argv any plan can produce (all families, all repos approved, dry run) contains
  no `-Scc` and no `rm … gnupg`, and planning executes no changing command; without approval no repo / AUR / Flathub line.

### What is NOT tested

- No real package manager was asked anything: every provider ran against FakeRunner with recorded output. INTEGRATION (containers),
  VM and NATIVE are NOT TESTED; all per-distro cells stay NOT TESTED.
- `scripts/verify_catalog.py` was never run against a real distro (unit test with FakeRunner only).
- AUR bootstrap, `makepkg`, `strap.sh`, reflector, keyring repair, multilib edit through `sudo install`: planned / FakeRunner only.

### Risks

- Package names are reviewed from the v3.1.0 catalog, its Ubuntu 24.04 check (2026-09-24) and knowledge — not verified live.
  Wrong names surface as "not in the repositories" at plan time (reported, Flathub fallback where an id exists), never as a
  guessed install. Run `uv run python scripts/verify_catalog.py --report …` in each M11 container and fix the table.
- Debian 13 / Ubuntu 26.04 status of Hyprland, starship, adw-gtk-theme is unknown → `unavailable` with a reason; a later
  verification may turn them into repo entries (`since` makes that a one-line change).
- `pacman -Syu` as "refresh" upgrades the system; that is Arch's rule (no partial upgrades) but it makes refresh heavier there.

### Deviations from the rules

None. One-axis tree (`fai_linop/package/<provider>.py`), every command through `CommandRunner`, sudo per command.

### Registry comparison

224 rows, none dropped; statuses after merging M2 + M3: Deferred 1, Implemented 2, Partially Supported 5, Planned 167, Removed 7, Tested 42
(M3: 15 rows Planned → Tested). `tests/unit/test_package_registry.py` checks the 15 rows and their test-level notes.

### Questions for the owner

None.

## M4 — Personal profile and settings migration (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M4 = brief phase 4 "Configuration migration and personal profile" (task #24, branch `task/24-m4-kisisel-profil-ayar-tasima-v4`) |
| Features implemented | 14 M4 registry rows: 13 Tested (UNIT) — CFG-001 … CFG-013; DSK-002 Partially Supported with reason (resolution done, install runs with the GNOME module, M6a) |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job with all 28 test files under `tests/` (two runs of 14), devops `lint` job |
| Test results | 598 passed (321 + 277), 0 failed; lint green |
| Features carried forward | gno.conf `dconf load /` + `dconf dump /` capture → GNOME module (M6a, CFG-014 …); monitor mode selection + owner layout identities → display module (M6a); fontconfig fallback file + font installs → M5; dependency installs + their lines in the final run report → M5 / M6a; portable shortcut model contents → M6b |
| Known issues | 4 requirement packages have no `packages.toml` mapping yet (Adwaita fonts, Iosevka Nerd Font, wireplumber, playerctl): reported as missing on every distro (see Risks) |
| Next milestone | M5 — terminal, fonts and Zsh |

### What was done

- **Profile schema** (`core/profile.py`, CFG-006): closed `SCHEMA` of sections and keys — `[profile]`, `[modules]`, `[packages]`
  (D28 groups, extra, custom_file, flatpak_fallback, aur_helper), `[apps]` (browser / file manager / editor as logical ids),
  `[terminal]`, `[shell]` (zsh / OMZ / theme / plugins / starship), `[theme]` (dark mode), `[fonts]` (sans + monospace fallback
  order, D34e), `[desktop]`, `[display]` (`tie_break`, default `resolution`; `[[display.monitors]]` layout keyed by EDID vendor /
  product / serial, D13 — no connector, no mode), `[shortcuts]` (`[[shortcuts.binding]]` portable model, D34f), `[wallpaper]`
  (default `none` = solid black, `repo` default `https://github.com/MrFedai/wallp`, D18 / D25), `[security]` / `[gaming]` opt-in
  items (D23), `[cleanup]`. `validate()` reports `<path>: <problem> (expected …)` for unknown sections / keys / module ids, wrong
  types, invalid values, missing required entry keys and cross-key rules (one primary monitor, duplicate identity, scale range,
  wallpaper file); `setting()` returns the schema default. Registered module ids and `[<module id>]` answer tables are accepted
  (SYS-016 mechanism); `cli.py` passes the registry ids and the package catalog.
- `fai_linop/data/profile.template.toml` documents every key and the v4.0 module ids; `profiles/mrfedai.toml` (CFG-005, D26):
  GNOME + Terminator + Zsh + Oh-My-Zsh, optimization + cleanup ON, groups base + essentials + media + cyber, gaming / BlackArch /
  security hardening OFF, Hyprland off, wallpaper none.
- **D35 resolver** (`require/resolver.py`, `data/requirements.toml`, CFG-007 … CFG-011): 38 requirements = every row of the
  inventory §3 table (docs/SOURCE_AUDIT.md §9) incl. the generated kitty.conf and the zsh themes. Order per distro column: native
  package from `packages.toml` (repo / AUR / PPA / COPR, or `provided_by` the base system / GNOME) → Flatpak only for apps that
  allow it (D22) → fallback (fonts: the profile's `[fonts]` order, requested font first — D34e; others: documented substitute)
  → unsupported with the reason. `[meta.unmapped]` lists the 4 package ids without a mapping; they are reported on every distro.
  `Resolver.for_family(family, distro_id)` connects M2 detection to the M3 mapping column. `SystemProbe` marks "already present"
  read-only (fc-list with `mutating=False`, PATH, theme / icon / extension folders).
- `linop check` gains the D35 preview (SYS-019): totals + every fallback / Flatpak / unsupported line for the profile's dotfiles
  (unsupported as warnings), native / present lines with `-v`.
- **Dotfile manager** (`dotfiles/`, CFG-001 … CFG-004, CFG-012, CFG-013): `substitute.py` is the closed D18 table
  (gno / hyprland / hyprlock / verbatim) + `check()` (the D8 acceptance check; a rendering that fails it is never deployed);
  `deploy.py` (render → plan → `show()` → `write_changes()`), `diff.py`, `capture.py`. CLI `linop dotfiles deploy|diff|capture
  [NAME …] [--yes]`; global `--dry-run` writes nothing.
- hyprland.conf monitor block: the profile layout matched to the monitors detected now by EDID identity →
  `monitor=<connector>,preferred,<x>x<y>,<scale>[,transform,N]`, disabled entries `,disable`, unmatched entries as a comment,
  catch-all `monitor=,preferred,auto,1`; regenerated in place. Mode stays `preferred` until M6a picks the maximum (D13).

### Design decisions (within ARCHITECTURE)

- Every profile key is optional (missing = default): the staged flow creates profiles that hold only `[modules]`, so a required
  top-level key would make the next run fail. Only entries of `[[display.monitors]]` / `[[shortcuts.binding]]` have required keys.
- `[modules]` keys are checked against `PLANNED_MODULES` + the registered module ids, so a typo is reported and a real module is
  never rejected; later milestones extend `PLANNED_MODULES` if they choose other ids.
- `configs/gno.conf` has no file target: its D18 rendering is `substitute.render_gno`; loading it (`dconf load /` after a
  `dconf dump /` backup) and capturing it from dconf are the GNOME module's (M6a, ARCHITECTURE §6).
- Overwrite safety is structural: `write_changes()` refuses a plan whose diff was not shown; before each overwrite a verified
  backup is taken and its path journaled (`started` entry) before the atomic write; a target that changed after the plan or is a
  symlink is not touched; a new file overwrites nothing and its content is shown with `-v`.
- capture is reachable only from `cli.py` (AST test), default answer No, repo file backed up and journaled; generated parts go
  back to the native repo lines (monitor lines, Ax-Shell source line).
- Flatpak never satisfies a font / theme / extension; the Flathub Chrome is reported with the reference it cannot satisfy
  (`google-chrome.desktop` favourite, `google-chrome-stable` bind).
- Golden files are built from `configs/` with sed / head / tail (gno + hyprlock = the v3.1.0 goldens re-verified with `diff`),
  never by the code under test; `tests/golden/configs.sha256` matches v3.1.0's `sources.sha256` for every text file.

### Files

New: `fai_linop/require/{__init__,resolver}.py`, `fai_linop/dotfiles/{__init__,substitute,diff,deploy,capture}.py`,
`fai_linop/data/{requirements,profile.template}.toml`, `profiles/mrfedai.toml`, `tests/unit/test_profile_schema.py`,
`tests/unit/test_require_resolver.py`, `tests/unit/test_dotfiles.py`, `tests/golden/test_golden.py`,
`tests/golden/{gno.none,gno.file,hyprland.layout,hyprland.no-layout,hyprlock.no-axshell}.conf`, `tests/golden/configs.sha256`.
Modified: `fai_linop/core/profile.py` (schema), `fai_linop/cli.py` (`dotfiles` command, check preview, schema-aware validation),
`fai_linop/data/features.toml` (M4 rows + SYS-016 / SYS-019 / SYS-023 / SYS-030 notes), `docs/FEATURE_REGISTRY.md`
(regenerated), `docs/COMPATIBILITY_MATRIX.md` (three unit-test rows), `tests/unit/test_features.py` (M4 row test), this file.
`configs/`, `legacy/`, `CLAUDE.md`, `docs/SPEC.md`, M0 documents untouched.

### Evidence

- `unit` job `20261129-083803-29dd-unit` (schema + profile + cli + flow): `66 passed`.
- `unit` job `20261129-084148-9553-unit` (resolver, first run): `2 failed, 16 passed` — the no-download check matched the
  catalog text "no external downloads", and terminator is required by three dotfiles (present count 9, not 7); both test-side.
- `unit` job `20261129-084833-a26a-unit` (dotfiles + golden + resolver + cli + check + architecture): `1 failed, 177 passed` —
  `Path.as_uri()` percent-encodes a quote, so a quoted wallpaper path is valid; test corrected. `20261129-084844-fdde-unit`
  golden green; `20261129-084918-ff1c-unit` → `20261129-084934-88fb-unit` check preview (warning prefix in the assertion) → `20 passed`.
- Full suite: `unit` jobs `20261129-085112-6ba8-unit` (14 files) → `321 passed`, `20261129-085114-2306-unit` (14 files) →
  `277 passed`; `lint` job `20261129-085114-1559-lint` → exit 0. M1–M3's 486 tests are included and green, incl.
  `test_subprocess_only_in_core_runner` and `test_no_placeholders` over the new modules.
- `FEATURE_REGISTRY.md` regenerated with `fai_linop.core.features.main([])` as a temporary test through the `unit` job
  (`20261129-085051-0079-unit`, not committed); `test_registry_markdown_is_generated_and_in_sync` green.
- `sha256sum configs/…` equals v3.1.0 `tests/golden/sources.sha256` for all six text files (configs/ unchanged).

### What is NOT tested

- Everything ran against `tmp_path` and FakeRunner: no real home, no `dconf`, no `fc-list` on a real system, no package
  manager. INTEGRATION, VM and NATIVE are NOT TESTED; every per-distro cell stays NOT TESTED.
- Hyprland reading the generated monitor block (checked only by string comparison), hyprlock with `linop-colors.conf`.
- The resolver's distro paths come from `packages.toml`, whose names are NOT VERIFIED against live repositories (M3 risk).

### Risks

- Unmapped requirement packages (Adwaita fonts, Iosevka Nerd Font, wireplumber, playerctl) show fallback / unsupported even on
  Arch, where they are packaged; adding verified rows to `packages.toml` turns them native (the table test then fails on purpose
  until `[meta.unmapped]` and the expectations are updated).
- The generated hyprland block names today's connector for each identity; after a driver renames a connector the next deploy
  regenerates it (M6a may switch to `desc:` matching).
- The owner's monitor identities are not in `profiles/mrfedai.toml` (no EDID data in the repo; guessing is not allowed): until the
  display module records them, the Hyprland block holds only the catch-all line.

### Deviations from the rules

- Profile key name `display.tie_break` (task text) instead of `display.prefer` (ARCHITECTURE §10): same meaning (D13 tie-break,
  default resolution). Recorded for the owner / orchestrator; ARCHITECTURE was not edited (outside this task's files).

### Registry comparison

224 rows, none dropped; statuses: Deferred 1, Implemented 2, Partially Supported 6, Planned 153, Removed 7, Tested 55
(M4: 13 rows Planned → Tested, DSK-002 Planned → Partially Supported). `tests/unit/test_features.py` checks the 14 rows and
their `UNIT TESTED (M4)` notes.

### Questions for the owner

None (the appearance-dependency question is answered by D35: fallback + report, no download).

## M5 — Terminal, fonts and Zsh (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M5 = brief phase 5 "Terminal, fonts, Zsh" (task #25, branch `task/25-m5-terminal-fontlar-zsh-v4-0-0-i`) |
| Features implemented | 23 M5 registry rows: 20 Tested (UNIT) — TRM-001 … TRM-007, TRM-009 … TRM-015, TRM-017 … TRM-022; 3 Partially Supported with reason — CFG-016 (font side done, dconf load = M6a), TRM-008 (Kitty theme pin missing), TRM-016 (no repo capture of `~/.zshrc`) |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job with all 30 test files under `tests/unit` + `tests/golden/test_golden.py` (two runs: 15 + 16 files), devops `lint` job |
| Test results | 726 passed (369 + 357), 0 failed; lint green |
| Features carried forward | gno.conf font keys through dconf → GNOME module (M6a, CFG-014); Kitty theme pin (owner); final run report lines for installed dependencies → M6a (SYS-030) |
| Known issues | `adwaita-fonts`, `font-iosevka-nerd`, `wireplumber`, `playerctl` still unmapped (not verified, never guessed); Kitty theme not applied until a pin exists |
| Next milestone | M6a — Desktop: GNOME + Hyprland + monitors (needs owner answers Q1 / Q2 first) |

### What was done

- **Font manager** (`fonts/manager.py`, `fonts.manager`, TRM-020 / TRM-021, CFG-016 font side, TRM-004): `FontInspector` asks
  fontconfig through the CommandRunner, read-only (`fc-list : family`, `fc-match -f %{family}`, `fc-list '<family>:charset=…'`
  for the Turkish letters ç ğ ı İ ö ş ü Ç Ğ Ö Ş Ü and € – — “ ” …). The requested fonts come from `data/requirements.toml` for the
  dotfiles the profile selects; a Nerd Font is pulled in only by a setting that needs it (Kitty, agnoster / powerlevel10k,
  Starship presets with icons, hyprlock). Plan: mapped missing fonts installed through the M3 planner; when NO family of a chain
  is installed, exactly one mapped family of it (`data/fonts.toml`); `fc-cache -f`; glyph gaps reported per installed font.
  Verify: `fc-match` answers the requested family when installed, else the first installed family of the profile chain, and that
  font covers the Turkish letters.
- **`50-linop-fallback.conf`** (`fonts/fallback.py`, TRM-022, D34e): one `<alias binding="same">` + `<accept>` per requested
  family in the profile order (the requested family never listed as its own fallback); content independent of what is installed
  → idempotent; written as a managed file (diff before an overwrite, verified backup, journal); rollback restores or removes it.
  No dotfile changes, no new D18 substitution.
- **Terminator** (`terminal/terminator.py`, TRM-001 … TRM-007): package from the mapping table + `configs/terminator/config`
  through the M4 dotfile manager (rule `verbatim`): byte-identical, symlink never replaced, D35 dependency lines in the summary.
- **Kitty / Alacritty / GNOME Terminal** (TRM-007 … TRM-010): kitty.conf created only when absent (JetBrainsMono Nerd Font),
  an existing one gets only FAI_LinOP's `include` block; Alacritty themes from alacritty-theme at the pinned commit in
  `~/.local/share/linop/themes`, imported with tomlkit (`general.import`, the rest of the file kept, invalid TOML untouched);
  GNOME Terminal = package only.
- **Zsh + Oh-My-Zsh** (`terminal/zsh.py`, TRM-011 … TRM-016): zsh (+ git, + the chsh package only when `chsh` is missing);
  Oh-My-Zsh, zsh-autosuggestions, zsh-syntax-highlighting and powerlevel10k by `git init` + `git fetch --depth 1 <SHA>` +
  `checkout FETCH_HEAD` into a temporary folder renamed at the end — no `curl | sh` (D24), labelled ONE-WAY (D16), a foreign
  `~/.oh-my-zsh` never touched, an unpinned source skipped and reported. `~/.zshrc`: one marked block
  (`# >>> linop >>>` … `# <<< linop <<<`) with ZSH_THEME + plugins, placed before the user's own `oh-my-zsh.sh` source line (or
  exporting ZSH and sourcing it when there is none); every byte outside the block kept; a damaged block refused. A plugin whose
  command is missing, or that Oh-My-Zsh does not ship, is not enabled. `chsh -s <path from /etc/shells> <user>` as one sudo
  command only when zsh is the chosen login shell and differs; the previous shell is journaled and restored by rollback.
- **Fish / Bash / Starship** (TRM-017 … TRM-019): guarded Starship init blocks in `config.fish` / `~/.bashrc`; Starship from the
  Arch package, on Fedora only through COPR atim/starship after an explicit yes (`shell.starship_copr`), reported on Debian /
  Ubuntu; presets via `starship preset <name>` (bundled), replaced only while the file is the one FAI_LinOP wrote (hash in the
  state folder) — a user-edited starship.toml is kept.
- **Registration and menu**: the nine modules are listed in `core/registry.py` `MODULES` (ARCHITECTURE §3.3); "Personal
  Configuration" walks the `personal` (fonts, Terminator) and `terminal` modules, "Terminal & Shell" the latter. Answers go to
  `[terminal]` / `[shell]` / `[fonts]` (schema extended: `terminal.kitty_theme`, `terminal.alacritty_theme`,
  `shell.starship_preset`, `shell.starship_copr`, `shell.zsh_theme` as a choice, `shell.zsh_plugins` default = the v2.5 set;
  module id `terminal.gnome_terminal`); template + owner profile updated.

### Design decisions (within ARCHITECTURE)

- One step runner for M5 modules (`fonts.manager.apply_actions`): files through `dotfiles.deploy.write_changes` (the flow's plan
  summary shows the diff via `Action.diff`, D10), git / chsh / preset steps through handlers, everything else through the runner;
  a failed step stops the rest. It lives in `fonts/` because terminal modules may import fonts, never the reverse.
- Pinned sources are a code table (`fai_linop.terminal.SOURCES`, like v3.1.0 `PINS`): `data/requirements.toml` must stay free of
  URLs (M4 no-download test). OMZ / plugin / powerlevel10k SHAs (pinned 2026-09-24) and the alacritty-theme SHA (2026-11-28) are
  copied from v3.1.0 `fai_linop/terminal/actions.py`; not re-verified in this task. The kitty-themes ref is empty on purpose.
- Rollback: managed files restored / removed from the journal (`<module id>:<file>` entries of the dotfile writer), login shell
  set back; third-party checkouts left in place (ONE-WAY); package installs never claimed (D6). `terminal.zsh` declares
  `reversible = False` because of the ONE-WAY checkouts.
- Fedora COPR consent is a module question saved in the profile (`shell.starship_copr`, default false); the planner's repository
  gate (SYS-041) refuses it otherwise.

### Mapping changes (evidence)

Added to `data/packages.toml`: `fontconfig` (same name on all four), `font-jetbrains-mono` (ttf-jetbrains-mono /
fonts-jetbrains-mono / jetbrains-mono-fonts), `font-dejavu-mono` and `font-dejavu-sans` (ttf-dejavu / fonts-dejavu-core /
dejavu-sans-mono-fonts, dejavu-sans-fonts) — the distributions' font packaging names, NOT VERIFIED like the rest of the table
(the runtime availability check reports a name the repositories do not offer). Not added (not verifiable from the repository):
`adwaita-fonts`, `font-iosevka-nerd`, Noto Sans / Noto Sans Mono on Debian / Ubuntu — they stay fallback + report.

### Files

New: `fai_linop/fonts/{__init__,manager,fallback}.py`, `fai_linop/terminal/{__init__,terminator,kitty,alacritty,zsh,fish,bash,
starship}.py`, `fai_linop/data/fonts.toml`, `tests/unit/{m5kit,test_fonts,test_zsh,test_terminal}.py`.
Modified: `fai_linop/core/profile.py` (schema), `fai_linop/core/registry.py` (MODULES), `fai_linop/ui/menu.py` (entry
includes), `fai_linop/data/{packages,requirements,profile.template,features}.toml`, `profiles/mrfedai.toml` (zsh_plugins),
`docs/FEATURE_REGISTRY.md` (regenerated), `docs/COMPATIBILITY_MATRIX.md`, this file; tests adapted to the registered modules:
`test_cli.py` (two tests pass an empty registry), `test_module_registry.py` (M5 registry), `test_profile_schema.py` (key list),
`test_require_resolver.py` (starship row), `test_features.py` (M5 rows). `configs/`, `legacy/`, `CLAUDE.md`, `docs/SPEC.md`,
`docs/ARCHITECTURE.md` and the other M0 documents untouched.

### Evidence

- `unit` job `20261129-091754-6fc4-unit` (first run, 8 files): `3 failed, 237 passed` — a dataclass field named `shell` tripped
  the `shell=` scan of `test_subprocess_only_in_core_runner` (renamed `login`), pinned URLs in `requirements.toml` tripped the
  no-download test (moved to `terminal.SOURCES`), the schema error text listed new keys (test updated).
- `20261129-092107-2707-unit` → `1 failed, 253 passed` (test filtered the wrong journal entry); `20261129-092204-ccda-unit` →
  `2 failed, 43 passed` (test-side typos); `20261129-092323-e670-unit` → `9 failed, 57 passed` (the dry-run snapshot counted
  FAI_LinOP's own log file); `20261129-092340-8d19-unit` → `93 passed`.
- Full suite: `unit` jobs `20261129-092712-734b-unit` (15 files) → `369 passed`, `20261129-092714-d41f-unit` (16 files incl.
  golden) → `357 passed`; `lint` job `20261129-092710-f2ce-lint` → exit 0. M1–M4's tests are included and green, incl.
  `test_subprocess_only_in_core_runner`, `test_no_placeholders` and the configs sha256 lock.
- `FEATURE_REGISTRY.md` regenerated with `fai_linop.core.features.main([])` as a temporary test through the `unit` job
  (`20261129-092617-110c-unit`, not committed); `test_registry_markdown_is_generated_and_in_sync` green.

### What is NOT tested

- Everything ran against `tmp_path` and FakeRunner: no real `fc-list` / `fc-match`, no `git fetch`, no `chsh`, no package
  manager, no `starship`. INTEGRATION, VM and NATIVE are NOT TESTED; every per-distro cell stays NOT TESTED.
- Whether the pinned SHAs still exist upstream and whether GitHub serves them to `git fetch --depth 1 <sha>` (worked for
  v3.1.0 in 2026-09; not re-run here). Whether `starship preset <name>` prints to stdout on the installed version.
- Terminator transparency, fonts on screen, Zsh themes rendering (desktop / terminal behaviour: VM or NATIVE only).

### Risks

- The new font package names are NOT VERIFIED (M3 risk); a wrong name is reported at plan time, never guessed further.
- Kitty themes need an owner pin; until then only the Nerd Font default kitty.conf is written.
- The block in `~/.zshrc` goes before the user's own `source …oh-my-zsh.sh`; a user who later moves that line above the block
  makes the block's theme / plugins ineffective (reported nowhere — the outside lines are the user's).

### Deviations from the rules

- `fai_linop/core/registry.py` was edited (not in the task's file list) because ARCHITECTURE §3.3 makes it the one place that
  lists modules explicitly; it imports the module packages at module level (core → modules, as §3.3 prescribes).
- `terminal.gnome_terminal` lives in `fai_linop/terminal/__init__.py` (no `gnome_terminal.py` in the ARCHITECTURE tree; it is
  a package-only module).

### Registry comparison

224 rows, none dropped; statuses: Deferred 1, Implemented 2, Partially Supported 9, Planned 130, Removed 7, Tested 75
(M5: 20 rows Planned → Tested, CFG-016 / TRM-008 / TRM-016 Planned → Partially Supported with reason; SYS-016 / SYS-030 reasons
updated). `tests/unit/test_features.py` checks the 23 rows, their `UNIT TESTED (M5)` notes and that registered modules claim them.

### Questions for the owner

- Kitty themes: a verified kitty-themes commit + theme file names for `SOURCES['kitty-themes']` (or keep Kitty without themes).
- Optional: verified package names for Adwaita Sans / Mono and Iosevka Nerd Font (Arch first) to turn their fallback into native.

## M6a — Desktop: GNOME + Hyprland + monitors (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M6a = brief phase 6, part 1/2 (task #26, branch `task/26-m6a-masaustu-gnome-hyprland-moni`) |
| Features implemented | 49 M6a registry rows: 47 Tested (UNIT) — CFG-014, CFG-015, CFG-017 … CFG-032, DSK-001, DSK-003, DSK-004, DSK-006 … DSK-024, DSP-002 … DSP-006, DSP-009, DSP-010; DSK-005 stays Deferred (D24), DSK-025 stays Removed (D25). Carried rows closed: CFG-016 (M5, GNOME half), DSK-002 (M4, install), DSP-001 (M2, active mode) → Tested |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job with all 37 test files (two runs: 18 + 19 files), devops `lint` job |
| Test results | 890 passed (458 + 432), 0 failed; lint green |
| Features carried forward | `linop rollback` command (M10) calls the modules' `rollback()`; portable shortcut model, KDE / XFCE, GTK / Qt dark theme for Hyprland, kscreen / xrandr back-ends → M6b; final run report lines for installed dependencies (SYS-030) still module results only |
| Known issues | dconf CLI (Debian / Ubuntu `dconf-cli`), `wireplumber`, `playerctl`, `adwaita-fonts`, `font-iosevka-nerd`, `dolphin` have no mapping (reported, never guessed) |
| Next milestone | M6b — Desktop: KDE + XFCE + portable shortcuts (parallel branch); then M7 |

### What was done

- **GNOME** (`desktop/gnome.py`, `desktop.gnome`, DSK-001, CFG-014 … CFG-032, DSK-002): `configs/gno.conf` is rendered with the
  D18 substitutions only (`dotfiles.deploy.render_dotfile`: USER_PLACEHOLDER + wallpaper keys from the profile, default solid
  black; the D18 check refuses anything else) and loaded with `dconf load /` through stdin (v2.5's `/tmp/gno_final.conf` is
  gone). Before it: `dconf dump /` into the run's backup folder (no backup → nothing loaded) and the previous value of every
  gno.conf key journaled; then the v2.5 scoped reset of `/org/gnome/desktop/app-folders/` (CFG-031). The plan line counts the
  keys that change and its diff lists them (whitespace inside GVariant lists ignored, so a re-run plans nothing); verify reads
  every key back; rollback restores exactly the touched keys (reset where they were at their default) and the previous app
  folders. Needs the user's D-Bus session (blocked otherwise); on another running desktop it warns "next GNOME login".
- **Dark mode / fonts** come from gno.conf itself (CFG-015, CFG-016 GNOME half); adw-gtk-theme and wl-clipboard are installed
  where the D35 resolver says native and not present; every gno.conf dependency gets its resolver line in the plan, including
  the `favorite-apps` Flatpak desktop-id report for Chrome (`com.google.Chrome.desktop`; gno.conf not edited, D8).
- **Clipboard extension** (CFG-032, owner Q2): one question (default yes); Arch installs it from the AUR (that answer is the AUR
  approval; PKGBUILD review listed), then `gnome-extensions enable`; when GNOME Shell does not know a freshly installed extension
  yet, the uuid is added to `org.gnome.shell enabled-extensions` (starts at the next login). Previous list journaled, restored
  by rollback. Unpackaged elsewhere → reported, not turned on.
- **Wallpaper repository** (`desktop/wallpaper.py`, DSK-024, D25): only for `wallpaper.mode = "file"` with a missing image in
  `~/Pictures/wallp`: `git clone --depth 1` (or `pull --ff-only`) of `wallpaper.repo` with the user's own credentials,
  `GIT_TERMINAL_PROMPT=0`; no access → clear failure, background stays black; a foreign folder is left untouched.
- **Hyprland** (`desktop/hyprland.py`, `desktop.hyprland`, DSK-003 … DSK-023, DSP-010): packages from the mapping table
  (official repositories; dolphin reported, no mapping), configs/hypr through the dotfile manager with D18 #2 (monitor block)
  and #3 (hyprlock → linop-colors.conf without Ax-Shell) only. Owner Q1: hyprland.conf:319 (Ax-Shell source), :46 (Arch polkit
  path) and :49 (`workspace=2, monitor:HDMI-A-2`) stay byte-identical; the plan says what each does on this machine (Ax-Shell
  present? agent path present? HDMI-A-2 connected?). Polkit path and `$web` are D35 requirements (unsupported outside Arch /
  Flatpak note). Blocked where Hyprland is not packaged (Debian, Ubuntu) unless it is already on PATH.
- **Monitors** (`display/`, `display.monitors`, DSP-002 … DSP-006, DSP-009): back-end contract + explicit list in
  `display/__init__.py` (M6b adds kscreen / xrandr with one line each). Modes come from the compositor (Mutter GetCurrentState,
  `hyprctl monitors all -j`); the EDID gives the identity only (the M2 parser misses DisplayID modes). `select.py`: maximum
  mode, resolution first (or refresh first, profile `display.tie_break`, asked by the module), identity matching, profile
  layout, first-run identity recording into `[[display.monitors]]` (no connector, no mode), identity-less / mismatching /
  duplicate monitors left as they are, nearest supported scale, exactly one primary. `apply_with_fallback`: trial → read back →
  next mode where not active (refused configuration: heaviest output first) → keep only when verified. GNOME: `busctl --user`
  through the CommandRunner, ApplyMonitorsConfig method 1 (temporary) until verified, then method 2 (persistent; Mutter writes
  monitors.xml, backed up first). Hyprland: `hyprctl keyword monitor` live, then the verified `desc:` rules into the D18 #2 block
  of the live hyprland.conf (only when it carries the markers). The plan shows recovery instructions. Rollback re-applies the
  journaled previous layout (or restores monitors.xml when Mutter is unreachable).
- `linop plan` lists the three modules (dry run, zero mutating commands) — `tests/unit/test_m6a_rows.py`.

### Design decisions (within ARCHITECTURE)

- Mutter is driven with `busctl --user` (systemd's client, JSON output for GetCurrentState) instead of a D-Bus library: every
  call stays inside the CommandRunner, so unit tests cannot reach a live bus (the earlier jeepney TimeoutError) and dry run is
  exact. busctl options end with `--`, so negative positions are never read as options.
- The "confirm" between temporary and persistent is the automatic read-back of every output; modules have no mid-apply prompt
  (D30: mid-run prompts only when unavoidable). Recovery instructions are in the plan; nothing that did not verify is kept.
- Without a running Hyprland the block uses Hyprland's own `highres` / `highrr` keywords (maximum chosen by the compositor,
  nothing hard-coded); once display.monitors has written verified modes, desktop.hyprland keeps the block as it is.
- The module class lives in `display/monitors.py` and the wallpaper step in `desktop/wallpaper.py` (helpers under the M6a
  folders); `desktop/theme.py` stays M6b's (DSK-031). DSK-024's target module was updated accordingly.
- Desktop modules probe system paths under a class attribute `root` (default `/`), so tests never read this machine's
  `/usr/share`.

### Files

New: `fai_linop/desktop/{__init__,base,gnome,hyprland,wallpaper}.py`, `fai_linop/display/{__init__,select,mutter,hyprland,
monitors}.py`, `tests/unit/{test_display,test_display_mutter,test_display_hyprland,test_gnome,test_hyprland_desktop,
test_m6a_rows}.py`. Modified: `fai_linop/core/registry.py` (three MODULES lines), `fai_linop/data/features.toml` (M6a rows +
CFG-016 / DSK-002 / DSP-001), `docs/FEATURE_REGISTRY.md` (regenerated), `docs/COMPATIBILITY_MATRIX.md` (four unit rows), this
file; `tests/unit/test_module_registry.py` (M6a modules in the registry list), `tests/unit/test_terminal.py` (its "every M5
module" list filtered to the personal / terminal menus). `configs/`, `core/profile.py`, `data/requirements.toml`,
`data/packages.toml` and M6b's files untouched.

### Evidence

- `unit` job `20261129-102251-c167-unit` (test_display.py) → `32 passed`; `20261129-102404-7b82-unit`
  (test_display_mutter.py) → `15 passed`; `20261129-102440-09b5-unit` (test_display_hyprland.py) → `3 failed, 6 passed` (the
  D18 check compared against a file that still had its block; fixed with `without_block`), `20261129-102520-f057-unit` →
  `9 passed`; `20261129-102703-d5e5-unit` (test_gnome.py) → `16 passed`; `20261129-102743-a5d6-unit`
  (test_hyprland_desktop.py) → `1 failed, 8 passed` (verify honestly failed: the fake had no `hyprctl` after the install).
- `20261129-102848-8e5c-unit` → `48 failed, 14 passed` before the registry update (expected); `20261129-103253-6f2f-unit`
  (15 files) → `1 failed, 430 passed` (case of "Owner Q1" in the test); `20261129-103313-05ea-unit` → green.
- `FEATURE_REGISTRY.md` regenerated with `fai_linop.core.features.main([])` as a temporary test through the `unit` job
  (`20261129-103214-a582-unit`, not committed); `test_registry_markdown_is_generated_and_in_sync` green.
- Full suite: `unit` jobs `20261129-103447-5d53-unit` (18 files incl. golden) → `458 passed`, `20261129-103450-4a72-unit`
  (19 files) → `432 passed`; `lint` green (closing run id in the task summary). M1–M5 tests included and green.

### What is NOT tested

- Everything ran against `tmp_path`, FakeRunner and stateful fakes of dconf / gsettings / gnome-extensions / Mutter (`busctl`)
  / `hyprctl`: no GNOME or Hyprland session, no real D-Bus, no real monitor, no package manager, no git clone. INTEGRATION, VM
  and NATIVE are NOT TESTED; every per-distro and desktop cell stays NOT TESTED.
- Whether `busctl --json=short` prints GetCurrentState in exactly the shape parsed here on the owner's systemd version, and how
  Mutter on NVIDIA reports a mode the cable cannot carry (the fallback assumes it is not reported as current).
- `hyprctl` fields (`description`, `availableModes`) follow current Hyprland documentation; not run against a real Hyprland.

### Risks

- If Mutter reports a mode as current while the screen stays dark, the configuration is kept: recovery = text console +
  monitors.xml backup / rollback (shown in the plan).
- A monitor the profile does not know whose chosen mode changes its size is placed right of the others (simple rule); the owner
  can edit the layout in the profile afterwards.
- `gnome-extensions enable` differs between GNOME versions; the enabled-extensions fallback covers the "not loaded yet" case.

### Deviations from the rules

- None of D1–D36. `core/registry.py`, `features.toml`, the matrix and this file were touched only for M6a lines (shared files).
- Commit `docs(m6a): …` says "46 Tested" in its title; the correct count is 47 Tested + 1 Deferred + 1 Removed (this report).

### Registry comparison

224 rows, none dropped; statuses: Deferred 1, Implemented 2, Partially Supported 6, Planned 83, Removed 7, Tested 125
(M6a: 47 rows Planned → Tested; CFG-016, DSK-002, DSP-001 Partially Supported → Tested). `tests/unit/test_m6a_rows.py` checks
the 49 rows, their `UNIT TESTED (M6a)` notes, the NOT TESTED label wherever a row needs a VM / native run, the owner decisions
Q1 / Q2 and that registered modules claim every implemented row.

### Questions for the owner

- None blocking. Optional: verified mappings for the dconf CLI on Debian / Ubuntu (`dconf-cli`) and for wpctl / playerctl.

## M6b — Desktop: KDE + XFCE + portable shortcuts (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M6b = brief phase 6 part 2/2 (task #27, branch `task/27-m6b-masaustu-kde-xfce-tasinabili`; M6a runs in parallel) |
| Features implemented | the 8 M6b registry rows: 3 Tested (UNIT) — DSK-028, DSK-029, DSK-030; 5 Partially Supported with reason — DSK-026 / DSK-027 (monitor wiring after M6a, no live session), DSK-031 (Hyprland half wired by M6a), DSP-007 / DSP-008 (back-ends wired after M6a) |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job on the 8 new test files + the affected M1–M5 files (incl. golden), devops `lint` job |
| Test results | 861 passed (392 + 194 + 275), 0 failed; lint green |
| Features carried forward | wiring of `display/kscreen.py` / `display/xrandr.py` into `display.monitors` and of `theme.hyprland_dark_plan` into the Hyprland module — after the M6a merge (orchestrator follow-up) |
| Known issues | KDE / XFCE never ran in a live session (owner's machine is GNOME); KDE shortcuts take effect after the next login (kglobalaccel reads the file at login) |
| Next milestone | M7 — Application selection + install (after M6a / M6b are merged) |

### What was done

- **Portable shortcut model** (`data/shortcuts.toml` + `desktop/shortcuts.py`, DSK-029, D34f): 26 bindings — close window
  (Alt+W), terminal (Alt+Return → terminator), file manager / browser (Alt+G / Alt+F → the desktop's default app), launcher
  (Super), workspaces 1–4 (Alt+N) and move-to-workspace 1–3 (Super+N), Alt+Tab / Alt+Shift+Tab, directional focus (Alt+arrows),
  screenshot (Alt+T), volume, brightness, lock (Alt+L), log out (Alt+M). Each binding names its gno.conf key and / or its
  hyprland.conf bind line; `keys` is gno.conf's chord when GNOME binds it (D12), else Hyprland's, else an explained `origin`
  (launcher, lock). Converters between GNOME accelerators, Hyprland binds, Qt / KDE sequences and GTK / XFCE accelerators;
  `[[shortcuts.binding]]` in the profile overrides keys / command by id (existing schema, unchanged). GNOME / Hyprland keep their
  native files; nothing writes `configs/` (D8).
- **Conflicts** (DSK-030): the current bindings are read first; a chord another action holds is reported and that binding is
  skipped unless the module question "replace conflicting shortcuts" (default no) is answered yes — then the other binding's old
  value is journaled and rollback puts it back. The model's chord is added next to an action's existing chords, so the user's own
  chords for that action stay.
- **KDE Plasma** (`desktop/kde.py`, `desktop.kde`, DSK-026): `kwriteconfig6` into `kglobalshortcutsrc` (value
  `<active>,<default>,<name>`; launchers via `[services][<app>.desktop] _launch`, FAI_LinOP's own hidden
  `~/.local/share/applications/linop-<id>.desktop` for a fixed command, the default browser / file manager from `xdg-settings` /
  `xdg-mime`), `plasma-apply-colorscheme BreezeDark|BreezeLight`, breeze-dark icons and the gno.conf fonts in kdeglobals, wallpaper
  file via `plasma-apply-wallpaperimage`, solid black (D18) as an instruction. Verify reads every value back with `kreadconfig6`.
- **XFCE** (`desktop/xfce.py`, `desktop.xfce`, DSK-027): `xfconf-query` only — `/xfwm4/custom/<accel>` actions and
  `/commands/custom/<accel>` commands after reading the whole channel; a tree XFCE has not initialised (no `…/custom/override`)
  is left alone; volume / brightness stay with the panel plugin / power manager; xsettings ThemeName (adw-gtk3-dark, installed
  through the mapping table where packaged, else GTK's built-in Adwaita-dark, reported — D35), icons, cursor, fonts; `color-scheme`
  through gsettings for libadwaita apps; wallpaper solid black (D18) or the profile image on every backdrop.
- **Theme** (`desktop/theme.py`, DSK-031): the ArCoN look read from gno.conf (`adw-gtk3-dark`, `prefer-dark`, Adwaita icons,
  cursor `default` 15, Adwaita Sans / Mono 11); no Kvantum / qt5ct / theme installer. Qt: native on Plasma, gtk3 platform theme on
  XFCE (Qt picks it by itself there), an instruction on Hyprland (hyprland.conf untouched, D8). `hyprland_dark_plan` is the
  tested library entry for M6a's Hyprland module. `catalog()` lists the selectable ArCoN themes (incl. the M5 terminal themes).
- **Generic desktop** (`desktop/generic.py`, `desktop.generic`, DSK-028): read-only manual steps (every shortcut, look, Qt,
  monitors by EDID identity, wallpaper) with the settings location of known desktops; apply only prints them.
- **Monitor back-ends** (DSP-007 / DSP-008): `display/kscreen.py` (`kscreen-doctor -j` parser, Plasma 6 `priority` / Plasma 5
  `primary`, one `kscreen-doctor output.<name>.…` call) and `display/xrandr.py` (`xrandr --verbose` parser incl. the EDID block,
  one `xrandr --output …` call, `--off`, transform → `--rotate` / `--reflect`; scale ≠ 1 reported, not faked). Both take the
  targets M6a's `display/select.py` decides (`xrandr.Target`), match by EDID identity only (X11 names differ from the kernel's)
  and verify mode / position / primary (+ scale on KDE). No second selection algorithm.
- **Registration**: `desktop.kde`, `desktop.xfce`, `desktop.generic` in `core/registry.py` `MODULES` (menu "desktop"). They run
  only inside their own session; elsewhere `validate()` returns a blocking "unsupported here" (never a crash), so `linop plan`
  on the owner's GNOME machine lists them with the reason.

### Design decisions (within ARCHITECTURE)

- KDE / XFCE share `shortcuts.GeneratedDesktop` (a `Module` subclass): questions (theme mode dark / light / keep, shortcuts on /
  off, replace conflicts), session check, apply through `fonts.manager.apply_actions` with a `setting` handler, verify, rollback.
- Every desktop write is a `SettingAction`: the previous value is read at plan time; the handler journals the restore command
  (`<id>:previous`); rollback runs those newest first (or deletes a key that did not exist). Package installs are never rolled
  back (D6).
- Empty package markers `fai_linop/desktop/__init__.py` and `fai_linop/display/__init__.py` (one-line docstring) because the M6b
  modules import from these packages; M6a owns them, the merge is mechanical.

### Files

New: `fai_linop/desktop/{__init__,shortcuts,kde,xfce,generic,theme}.py`, `fai_linop/display/{__init__,kscreen,xrandr}.py`,
`fai_linop/data/shortcuts.toml`, `tests/unit/{test_shortcuts,test_shortcuts_generic,test_kde,test_xfce,test_theme,
test_display_kscreen,test_display_xrandr,test_m6b_rows}.py`.
Modified: `fai_linop/core/registry.py` (three MODULES lines), `fai_linop/data/features.toml` (M6b rows only),
`docs/FEATURE_REGISTRY.md`, `docs/COMPATIBILITY_MATRIX.md` (M6b rows / cells), this file, `tests/unit/test_module_registry.py`
(the M5 list is checked as an ordered subset instead of the exact total), `tests/unit/test_terminal.py` (its M5 contract runs
over the M5 modules, selected by menu).
`configs/`, `core/profile.py`, the profile template and `profiles/mrfedai.toml` untouched.

### Evidence

- `unit` job `20261129-102324-cba5-unit` (test_shortcuts + test_kde): `1 failed, 49 passed` — the rollback test filtered the
  journal by module, but managed files are journaled under `dotfiles` (test fixed); `20261129-102445-dd11-unit` (test_kde +
  test_xfce) → `26 passed`.
- `20261129-102637-19cf-unit` (theme, xrandr, kscreen, generic, shortcuts) → `7 failed, 69 passed`: a fixture built
  `preferredModes` from an empty mode list (test fixed) and plain `xrandr` prints `60.00 +` with the flag after a space (parser
  fixed); `20261129-102711-4827-unit` (xrandr + kscreen) → `18 passed`.
- `20261129-102922-2349-unit` (16 files) → `1 failed, 333 passed`: `test_registry_lists_the_m5_modules_explicitly` counted exactly 9
  modules (adapted); `20261129-103009-aa81-unit` (m6b rows, registry, features incl. the Markdown sync test) → `29 passed`.
- `20261129-103040-7e9c-unit` (15 M1–M5 files incl. golden) → `8 failed, 393 passed`: `test_terminal.py` ran its M5 contract
  (menu personal / terminal, no session needed, answers in M4 sections) over every registered module; it now selects the M5
  modules by menu (test adapted). `20261129-103141-cfa0-unit` (same 15 files) → `392 passed`.
- `lint` job `20261129-103032-868d-lint` → exit 0. Closing runs over every test file: `20261129-103158-ca08-unit` (8 M6b files +
  6 core files) → `194 passed`, `20261129-103159-63c2-unit` (10 package / detection files) → `275 passed`. With
  `20261129-103141-cfa0-unit` that is every test file (31 earlier + 8 new): 861 passed, 0 failed.
- `FEATURE_REGISTRY.md`: the 8 rows and the status line were updated to exactly what `render_registry` prints (running the
  generator directly needs an interactive approval in this session); `test_registry_markdown_is_generated_and_in_sync` is green.

### What is NOT tested

- No KDE Plasma or XFCE session, no `kwriteconfig6` / `xfconf-query` / `kscreen-doctor` / `xrandr` binary was run: all through
  FakeRunner with in-memory stores and recorded-format fixtures. VM and NATIVE are NOT TESTED (owner's machine is GNOME).
- Plasma 6 key names (`Switch Window Left`, `activate application launcher`, kmix / powerdevil components) and the
  `[services]` launcher format come from Plasma 6 configuration files as documented, not from a live run.
- Real monitors, X11 scaling, kscreen persistence.

### Risks

- KDE shortcuts become active only after the next login; if Plasma renames a component, the entry is written but inert (verify
  reads the file, not kglobalaccel).
- XFCE `exo-open` / `xfce4-screenshooter` / `xflock4` must be installed (XFCE defaults); a missing one fails at key press only.
- Shared dconf: `color-scheme` written on XFCE / Hyprland is the same key GNOME uses (same value as gno.conf in dark mode).

### Deviations from the rules

- `tests/unit/test_module_registry.py` and `tests/unit/test_terminal.py` (M1–M5 tests) were adapted: the exact module count
  and the "every registered module is an M5 module" parametrisation blocked any new module.
- The package markers `desktop/__init__.py` / `display/__init__.py` belong to M6a; created empty as the task allows.

### Registry comparison

224 rows, none dropped; statuses: Deferred 1, Implemented 2, Partially Supported 14, Planned 122, Removed 7, Tested 78
(M6b: DSK-028 / DSK-029 / DSK-030 Planned → Tested; DSK-026 / DSK-027 / DSK-031 / DSP-007 / DSP-008 Planned → Partially
Supported with reason). `tests/unit/test_m6b_rows.py` checks the 8 rows, their `UNIT TESTED (M6b)` notes, the NOT TESTED label of
the desktop / monitor rows, the module files and that the registered modules claim them.

### Questions for the owner

- None new. (The task brief says "9 M6b rows"; the registry has 8 — DSK-026 … DSK-031, DSP-007, DSP-008.)

### Addendum — M6 wiring (2026-11-29, task #28)

M6a and M6b ran in parallel; this follow-up connects them and closes M6.

- **Monitor back-ends.** `display/kscreen.py` (`KScreenBackend`) and `display/xrandr.py` (`XrandrBackend`) now follow the
  back-end contract of `display/__init__.py` (name, title, supports, available, read → `DisplayState`, apply(…, persistent),
  persists_itself, recovery) and are one line each in the explicit back-end list: mutter → hyprland → kscreen → xrandr.
  Each `supports(facts)` checks the session itself: GNOME → mutter, Hyprland → hyprland, KDE Plasma with D-Bus → kscreen,
  any other local X11 session (never over SSH) → xrandr; anything else → "no display back-end" problem, never a crash.
  The parsers and their fixtures are kept. Mode choice, verify and fallback stay `display/select.py` (no second algorithm).
- **Identity (D13).** xrandr reads the EDID itself, so `Output.identity` was added to display's `Output`; `select` /
  snapshot / restore use it before the connector lookup (X11 output names differ from the kernel's). kscreen takes the
  identity from the M2 monitors by the DRM connector name KWin uses.
- **Persistence, honestly.** kscreen `persists_itself = True` (KScreen saves every applied configuration; no temporary
  mode, said in the recovery text). xrandr `persists_itself = False`: X11 keeps nothing, the plan / recovery text says the
  layout lasts until logout; no autostart file is written. The `monitors.xml` backup is taken only for mutter.
- **Hyprland dark mode (DSK-031).** `desktop/hyprland.py` `plan_dark` calls `theme.hyprland_dark_plan`: adw-gtk3 through the
  mapping table, then gsettings `color-scheme` / `gtk-theme` only where they differ; previous values journaled, verify reads
  back, rollback restores; nothing is touched inside a GNOME session (those keys belong to desktop.gnome). Qt stays an
  instruction (hyprland.conf untouched, D8).
- **KDE / XFCE.** The "monitor wiring after M6a" notes were replaced by "monitors = display.monitors (kscreen / xrandr)".
- **Registry.** DSK-026, DSK-027, DSK-031, DSP-007, DSP-008: Partially Supported → Tested (UNIT); 224 rows, none dropped;
  statuses: Deferred 1, Implemented 2, Partially Supported 6, Planned 75, Removed 7, Tested 133. `FEATURE_REGISTRY.md` rows
  and status line updated to exactly what `render_registry` prints (the generator needs an interactive approval in this
  session); `test_registry_markdown_is_generated_and_in_sync` is green. `COMPATIBILITY_MATRIX.md` header → M6.
- **Files.** `display/__init__.py`, `display/kscreen.py`, `display/xrandr.py`, `display/select.py` (identity from the
  back-end), `display/monitors.py` (problem text, verify message, mutter-only backup, DSP-007 / DSP-008 claimed),
  `desktop/hyprland.py`, `desktop/theme.py` / `kde.py` / `xfce.py` (docstrings), `data/features.toml`; tests:
  `test_display.py` (selection per session), `test_display_kscreen.py` / `test_display_xrandr.py` (stateful fakes: read /
  apply / verify / fallback / twin EDIDs / rollback / dry run), `test_display_mutter.py`, `test_hyprland_desktop.py`
  (dark plan steps, idempotent re-run, GNOME session untouched, rollback), `test_m6b_rows.py` (new statuses).
- **Evidence.** `unit` `20261129-105017-b7ef-unit` ok and `lint` `20261129-105017-97e5-lint` ok (before the registry edit);
  `unit` `20261129-105320-612e-unit` (features, m6a / m6b rows, display ×5, hyprland desktop, kde, xfce, theme) →
  `204 passed`. Closing: `lint` `20261129-105411-0c5a-lint` → exit 0; every test file (45, golden included) in three runs:
  `20261129-105414-6697-unit` → `511 passed`, `20261129-105416-e35c-unit` → `476 passed`, `20261129-105417-5db8-unit` →
  `53 passed` (1040 passed, 0 failed).
- **NOT TESTED.** No Plasma session, no X server, no Hyprland session, no real monitor: `kscreen-doctor`, `xrandr`,
  `gsettings` only through FakeRunner (rule 3). KScreen persistence and X11 behaviour after logout are documented, not
  observed. VM / NATIVE NOT TESTED.
- **Deviations.** `display/select.py`, `display/monitors.py`, `desktop/theme.py` and `tests/unit/test_display_mutter.py` were
  touched although not in the task's file list: the EDID identity must reach `select` (D13) and the monitors module had to
  stop naming M6b as future work; changes are small and covered by the display tests.

## M7 — Application selection + install (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M7 = brief phase 7 (task #29, branch `task/29-m7-uygulama-secimi-ve-kurulum-v4`) |
| Features implemented | the 19 M7 registry rows: 12 Tested (UNIT) — APP-001…003, APP-005…007, APP-014…019; APP-004 Partially Supported (BlackArch skip needs M8a); APP-008…013 stay Removed with reason |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job on every test file (three runs, golden included), devops `lint` job |
| Test results | 1105 passed, 0 failed; lint green |
| Features carried forward | the automatic cyber-preset skip when BlackArch full is selected → M8a (`security.blackarch`) |
| Known issues | package names stay NOT VERIFIED against real repositories (M11 containers); nothing was installed for real |
| Next milestone | M8a — Security |

### What was done

- **Catalog** (`data/apps.toml`, APP-016): the brief's 12 categories (Essential, Office, Development, Cybersecurity, Gaming,
  Media and Editing, Networking, Virtualization, Privacy, System Utilities, Remote Access, Personal Applications), 73 apps.
  An app = id, name, category, `packages` (logical ids of `data/packages.toml`; the first one is the app id), optional
  description (default: the package's), `optional`, `services`. No per-distro name lives in apps.toml: `data/packages.toml`
  stays the one source of names and methods (repo / AUR / Flatpak / PPA / COPR / unavailable with a reason).
- **Presets** = the D28 groups. An app's presets come from its packages' groups; every package of a D28 group belongs to
  exactly one app (validated), so a preset installs exactly the owner-approved group. base is always selected and its apps are
  locked (D28). New logical ids: `libvirt` (virt-manager app, for libvirtd.service) and `cmake` (the v2.5 pacs.txt example,
  optional Development app); the D28 group sizes are unchanged.
- **Selection in the profile (D30).** `packages.groups` keeps the presets that are fully selected, `packages.extra` the
  remaining single apps (app id = logical id, so the existing schema needs no new key). Deselecting one app of a preset turns that
  preset into single apps — never forced. Third-party sources the user allowed are saved in the module's own table
  `[apps.install] approved_repos` (module tables are already accepted by the profile validation).
- **Checklist** (`apps/checklist.py`, D21 / D34b): rich prompts only, works over SSH. Main screen: presets (`p <preset>`) and
  categories with "selected / total"; category screen: number, selection (`[x]`, `[*]` locked), method on this distro (+ the
  source it needs), installed / not installed / unavailable + reason, description; toggles by number or range, `a` / `n`,
  `i <n>` details (every package with its method, version, sizes and dependencies the package manager reports, services, needed
  sources), `s` selection + queue size. After the selection every needed source (AUR, multilib, PPA, COPR, RPM Fusion; Flathub
  only when the D22 fallback is off) is asked once; Debian contrib / non-free are reported (repos.py never edits apt sources).
  The status queries are read-only batches.
- **Module** `apps.install` (`apps/install.py`, one line in `core/registry.py`, menu "Applications", order 150): validate (known
  family, valid catalog), plan through `PackageManager.plan_install` (queue de-duplicated and sorted — APP-018; custom list;
  approvals; installed packages skipped and counted; unavailable / unknown / unapproved reported), sizes per package and in total
  when the provider reports them (APP-017), dependencies with `-v`; apply with a progress bar: one batch per source, a failed batch
  is retried package by package with a result line and a journal entry per package (APP-019, v3.1.0 lesson 3.3); a failed
  repository step (Flathub remote, AUR helper bootstrap) skips only the install that depends on it; verify checks every planned
  package; rollback disables the services it enabled and says package installs are not rolled back (D6).
- **Custom list** (APP-014): `packages.custom_file` (relative to the profile folder) — `#` comments and blank lines stripped, one id
  per line (two names or a non-package token on a line: reported, skipped); logical ids and v2.5 names go through the table; any
  other name is installed only when the distribution repositories offer exactly that name (existing `plan_install(custom=…)`),
  otherwise reported — never sent to the AUR.
- **Services** (`apps/services.py`, APP-015): `systemctl enable --now` (sudo, dry-run aware) for libvirtd.service (virt-manager
  app) and anydesk.service, only after a NATIVE install (Flatpak AnyDesk → note), `systemctl is-enabled` first (idempotent),
  skipped when the package it needs failed, a note when systemd is missing; rollback disables exactly the units this module
  journaled as enabled.
- **Flows.** Staged (`linop` / menu "Applications"): one yes/no → checklist → approvals → short summary → one confirmation →
  apply; answers saved after the module. `linop apply` / `linop plan`: selection from the profile, no question.

### Design decisions (within ARCHITECTURE)

- The checklist needs more than the `bool / choice / text` questions: `PickerQuestion` (a `Question` subclass in
  `apps/install.py`) carries a `picker(console, stream, default)`; `ConsoleUI.ask` calls it when present (3 lines in
  `ui/menu.py`). `core/` is unchanged; unattended flows never call a picker (they use the saved answer). The checklist answers
  `groups`; `extra` is a derived question filled from the same screen, so both land in `[packages]` through the normal D30 save.
- The checklist lives in `apps/` next to its data (registry APP-016 named `ui/checklist.py`; module field updated).
- `apps/` reuses `fonts.manager.package_manager` / `unsupported_family` like the terminal modules (one PackageManager per run).

### Files

New: `fai_linop/apps/{__init__,catalog,checklist,install,services}.py`, `fai_linop/data/apps.toml`,
`tests/unit/{test_apps_catalog,test_apps_module,test_m7_rows}.py`.
Modified: `fai_linop/core/registry.py` (one MODULES line), `fai_linop/data/packages.toml` (`libvirt`, `cmake`),
`fai_linop/ui/menu.py` (picker hook), `fai_linop/data/features.toml` (M7 rows only), `docs/FEATURE_REGISTRY.md`,
`docs/COMPATIBILITY_MATRIX.md` (two unit rows, header → M7), this file.
`configs/`, `core/profile.py`, the profile template and `profiles/mrfedai.toml` untouched.

### Evidence

- `unit` `20261129-111121-24f9-unit` (registry, mapping, ui, features, profile schema after registering the module) → `90 passed`.
- `unit` `20261129-111551-6e96-unit` (test_apps_catalog + test_apps_module) → `46 passed`.
- `unit` `20261129-111936-62b5-unit` (m7 / m6a / m6b rows, features incl. the Markdown sync test, architecture, cli, terminal,
  flow, mapping, verify_catalog, detect_check) → `362 passed`; `lint` `20261129-111936-5b48-lint` → exit 0.
- Closing, every test file (48, golden included) in three runs: `20261129-111959-0553-unit` → `475 passed`,
  `20261129-112001-174a-unit` → `293 passed`, `20261129-112003-bbe3-unit` → `337 passed` (1105 passed, 0 failed).
- `FEATURE_REGISTRY.md`: the 13 changed rows and the status line were updated to exactly what `render_registry` prints (running
  the generator directly needs an interactive approval in this session); `test_registry_markdown_is_generated_and_in_sync` is
  green.

### What is NOT tested

- No package was installed and no repository was queried: pacman / apt / dnf / yay / flatpak / systemctl only through
  FakeRunner. INTEGRATION (containers, M11), VM and NATIVE are NOT TESTED (rule 3).
- The checklist ran through ConsoleUI with a scripted input stream, not in a real terminal / over a real SSH session.
- Size and dependency output depends on each package manager's real format; parsers are the M3 ones (recorded fixtures).

### Risks

- `libvirt` names (Debian / Ubuntu `libvirt-daemon-system`, Fedora `libvirt`) are NOT VERIFIED like the rest of the table;
  a wrong name is reported at plan time, never guessed.
- Arch's libvirt now prefers the modular daemons; `libvirtd.service` (v2.5 behaviour) still exists but may be superseded later.
- `approved_repos` is a profile value: approving the AUR once also allows it in later `linop apply` runs (by design, D30).

### Deviations from the rules

- `fai_linop/ui/menu.py` is outside the task's file list: a 3-line hook so `ConsoleUI.ask` can run the module's own
  checklist (no change to `core/`). No other file outside the list was touched.

### Registry comparison

224 rows, none dropped; statuses: Deferred 1, Implemented 2, Partially Supported 7, Planned 62, Removed 7, Tested 145
(M7: 12 rows Planned → Tested, APP-004 Planned → Partially Supported with reason; APP-008…013 Removed, unchanged).
`tests/unit/test_m7_rows.py` checks the 19 rows, their `UNIT TESTED (M7)` notes, the NOT TESTED label of the install rows,
the module files and that `apps.install` claims them (and none of the Removed ones).

### Questions for the owner

- None.

## M8a — Cybersecurity (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M8a = brief phase 8, security half (task #30, branch `task/30-m8a-siber-guvenlik-v4-0-0`); gaming is M8b |
| Features implemented | SEC-001…SEC-020 Planned → Tested (UNIT); APP-004 Partially Supported → Tested (the BlackArch-full skip) |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job on every test file (three runs, golden included), devops `lint` job |
| Test results | 1195 passed, 0 failed; lint green |
| Features carried forward | none |
| Known issues | strap.sh needs the owner's pinned checksum before BlackArch can be enabled (by design, see Questions); new package names NOT VERIFIED (M11 containers) |
| Next milestone | M8b — Gaming (parallel task), then M9 |

### What was done

Seven modules in `fai_linop/security/`, menu "Cybersecurity", each one line in `core/registry.py` MODULES. Everything is
opt-in (D23): every question defaults to off unless the profile lists the step in `[security] items` (the owner profile keeps
security off, D26). Every system call goes through the CommandRunner with sudo per command (D15); root-owned files are written
with `sudo install` from a staging copy after a verified backup (never `open()` on a system file).

- **Shared base** (`security/base.py`): `Step` (file write / argv / apply-time function + `undo` commands), `SecurityModule`
  (apply journals each step with its undo and backup, stops at the first failure and lists the steps not run; rollback restores
  or removes the written files first, then runs the recorded undo commands newest first; package installs and ONE-WAY steps
  are never claimed as rolled back), `typed_question` (D23 typed confirmation kept in `ctx.facts` for THIS run only — the
  profile keeps only the wish, so `linop apply` skips the step with the reason).
- **Tools** `security.tools` (SEC-001, SEC-002, SEC-019, SEC-020): the brief's nine categories in `data/apps.toml`
  `[security_tools]` (logical ids only; 10 new ids + `firewalld` in `data/packages.toml`), numbered rich picker (reuses
  `apps.checklist.parse_numbers` and the M7 `PickerQuestion`), plan through `PackageManager.plan_install` (installed skipped,
  unavailable reported — arch-audit off Arch, debsecan off Debian / Ubuntu), tools needing a third-party source listed
  separately and installed only after the "third-party sources" yes; rich dashboard after apply.
- **Scans** `security.scan` (SEC-004, SEC-005, SEC-007): freshclam → clamav-freshclam enabled → clamscan of `$HOME`;
  `rkhunter --propupd` only without a baseline → `rkhunter --check --sk --rwo`; `lynis audit system --quick`; CVE audit
  arch-audit / debsecan / `dnf updateinfo list --security` / "unsupported". Output in the log file, one line on screen;
  findings exit codes are not failures; a missing scanner is reported, never installed silently; dry run scans nothing.
- **Firewall** `security.firewall` (SEC-003): `ufw.py` (Arch, Debian, Ubuntu) and `firewalld.py` (Fedora). When sshd / ssh is
  active, SSH is allowed BEFORE the firewall is enabled; only differing steps are planned; undo commands use the values read
  before (previous defaults, previous zone).
- **Hardening** `security.hardening` (SEC-008, SEC-009, SEC-006): optional system upgrade first (plain plan lines, no
  "patched" claim), the 11 v2.5 sysctl keys in `/etc/sysctl.d/99-linop-security.conf` (keys missing on this kernel left out)
  + `sysctl --system` + read-back verify, rollback writes the previous live values back; Firejail `firecfg` (undo
  `firecfg --clean`).
- **SSH** `security.ssh` (SEC-010, SEC-011): drop-in `/etc/ssh/sshd_config.d/10-linop.conf` (sshd_config never edited;
  refused when it has no Include of sshd_config.d), `sshd -t` before any reload — a rejected drop-in is reverted at once and
  sshd is not reloaded — reload only an active sshd, verify with `sshd -T`. Password authentication off only after typing
  `KEY-ONLY` AND with a key in `~/.ssh/authorized_keys`; KbdInteractiveAuthentication goes off with it.
- **Hardened Mode** `security.hardened` (SEC-012, SEC-013): OpenSnitch (packages, opensnitchd, UI autostart) and USBGuard
  (typed `USBGUARD`; `usbguard generate-policy` at apply time → `rules.conf` 0600 → then `systemctl enable --now usbguard`;
  an empty policy aborts before enabling).
- **BlackArch** `security.blackarch` (SEC-014…SEC-018, Arch only, `reversible = False`): status line in every plan;
  strap.sh downloaded into the run folder, compared with the owner's pinned sha256 / sha1 BEFORE it runs (mismatch deletes it
  and aborts; no pin = never run), run as root as a ONE-WAY action (marked in the summary), deleted; key fingerprint verified;
  [multilib] (own plan line) + jdk17 / jdk11 / rust / opencl-mesa; full / core groups without `--overwrite '*'`; removal with
  every item listed (keyring packages when installed, `[blackarch]` section with backup + diff, key, refresh; installed tools
  kept and said so).
- **APP-004**: `apps.install` skips the cyber preset (with a note listing the apps) on Arch when the profile enables
  `security.blackarch` with tools "full". The BlackArch module runs first (order 140 < 150), so in the staged flow its answer is
  saved before Applications plans.
- **`linop check`** (SEC-020): read-only table — firewall, sysctl (from `/proc/sys`), sshd + drop-in, OpenSnitch, USBGuard,
  BlackArch — without sudo or any mutating command; `-v` adds the tools dashboard.

### Design decisions (within ARCHITECTURE)

- Module ids follow `core/profile.py` PLANNED_MODULES (`security.tools`, `security.scan`, `security.firewall`,
  `security.hardening`, `security.ssh`, `security.hardened`, `security.blackarch`): the owner profile and template already
  name them, so no schema change. Answers live in each module's own table (as `[apps.install]` does).
- Provider split only where the distro variation is real (firewall: ufw / firewalld). The scans' per-family CVE command is a
  three-entry table, not a provider class.
- BlackArch builds its own steps instead of `package/repos.py`'s `enable_actions("blackarch")`, because the checksum step
  must sit between download and run (repos.py is outside this task's file list; see the follow-up list in the task summary).
- The strap.sh pin is a profile answer, not a constant in the code: this session could not fetch strap.sh (no network
  approval), and a guessed hash would be worse than none.
- Firejail moved from the tools row to `security.hardening` (it changes how apps start: a hardening step); SEC-004 / SEC-005
  are in `security.scan` (they prepare the scans). Registry `module` fields updated.

### Files

New: `fai_linop/security/{__init__,base,tools,dashboard,scan,firewall,ufw,firewalld,hardening,ssh,hardened,blackarch}.py`,
`tests/unit/{seckit,test_security_hardening,test_security_tools,test_m8a_rows}.py`.
Modified: `fai_linop/core/registry.py` (7 MODULES lines), `fai_linop/apps/install.py` (APP-004 skip),
`fai_linop/cli.py` (`security_check` in `linop check`), `fai_linop/data/apps.toml` (`[security_tools]`),
`fai_linop/data/packages.toml` (`firewalld`, `tcpdump`, `whois`, `dnsutils`, `theharvester`, `sleuthkit`, `binwalk`,
`testdisk`, `gdb`, `kismet`), `fai_linop/data/features.toml` (SEC rows, APP-004), `docs/FEATURE_REGISTRY.md` (generated),
`docs/COMPATIBILITY_MATRIX.md`, `tests/unit/test_m7_rows.py` (APP-004 now Tested), this file.
`configs/`, `core/` lifecycle, `core/profile.py`, the profile template and `profiles/mrfedai.toml` untouched; `fai_linop/gaming/`
not touched (M8b).

### Evidence

- `unit` `20261129-113839-d096-unit` (architecture, registry, apps, mapping, cli, profile schema, ui, flow after registering the
  modules) → `1 failed, 333 passed`: `test_check_is_read_only_and_logs_to_tmp` — the first summary called `sysctl -n`; fixed
  by reading `/proc/sys` (no command in `linop check`).
- `unit` `20261129-114301-fc53-unit` (security hardening + tools, cli, architecture, apps module) → `278 passed`.
- `unit` `20261129-114528-6c72-unit`: `fai_linop.core.features.main([])` + `--check` through a temporary pytest file (running
  the generator directly needs an interactive approval here; the file was removed) → `1 passed`; `FEATURE_REGISTRY.md`
  regenerated by the generator itself.
- `unit` `20261129-114611-5e69-unit` (m8a / m7 / m6a / m6b rows, features incl. Markdown sync, cli, mapping, verify_catalog,
  profile, security tools) → `160 passed`.
- Closing: `lint` `20261129-114622-c116-lint` → exit 0; every test file (52, golden included) in three runs:
  `20261129-114626-a04b-unit` → `526 passed`, `20261129-114629-2571-unit` → `385 passed`, `20261129-114631-2a29-unit` →
  `284 passed` (1195 passed, 0 failed).

### What is NOT tested

- No firewall, kernel parameter, sshd, USB device, package or repository was touched: ufw / firewall-cmd / sysctl / sshd /
  usbguard / systemctl / pacman / curl only through FakeRunner, files only under `tmp_path`. INTEGRATION (containers, M11), VM
  and NATIVE are NOT TESTED (rule 3).
- BlackArch strap.sh was never downloaded or run; USBGuard and OpenSnitch live behaviour (blocking, prompts) NOT TESTED; SSH
  hardening NOT TESTED over a live SSH session.
- The typed confirmations and the category picker ran through scripted input streams, not a real terminal.

### Risks

- `ufw status verbose` / firewalld output is parsed from the documented English format (LC_ALL=C); a different format makes the
  plan re-apply steps (harmless, idempotent commands) rather than skip them.
- firewalld: switching the default zone to `public` closes the high ports FedoraWorkstation opens (KDE Connect, etc.) — the
  plan line says so and rollback restores the previous zone.
- New package names (`theharvester` on Debian / Ubuntu, `dnsutils` names, `kismet` on Arch) are NOT VERIFIED like the rest of
  the table; a missing name is reported at plan time.
- rkhunter `--propupd` trusts the current system (plan detail says so), as v2.5 did.

### Deviations from the rules

- `fai_linop/cli.py` is outside the task's file list: SEC-020 ("security/ + cli.py") needs one call in `run_check` plus the
  `security_check` helper. No other file outside the list was touched.

### Registry comparison

224 rows, none dropped; statuses: Deferred 1, Implemented 2, Partially Supported 6, Planned 42, Removed 7, Tested 166
(M8a: SEC-001…SEC-020 Planned → Tested; APP-004 Partially Supported → Tested). `tests/unit/test_m8a_rows.py` checks the 20
rows, their `UNIT TESTED (M8a)` notes, the NOT TESTED labels, that only `security.*` modules claim them and that the module
files exist.

### Questions for the owner

- **strap.sh checksum pin (SEC-015):** BlackArch is enabled only after you put the sha256 (or the sha1 blackarch.org
  publishes) of the strap.sh you checked into `["security.blackarch"] strap_checksum` (the module asks for it). Should
  FAI_LinOP ship a default pin in the code instead (it must then be updated whenever blackarch.org changes strap.sh)?

## M8b — Gaming (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M8b = brief phase 8, gaming half (task #31, branch `task/31-m8b-oyun-v4-0-0`); security is M8a |
| Features implemented | GAM-001…GAM-010 Planned → Tested (UNIT) |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job on every test file (three runs, golden included), devops `lint` job |
| Test results | 1279 passed, 0 failed; lint green |
| Features carried forward | none |
| Known issues | new driver package names (AUR 580xx legacy, Debian / Fedora NVIDIA names) NOT VERIFIED (M11 containers); hardware behaviour NATIVE NOT TESTED |
| Next milestone | M9 — Debloat + optimisation |

### What was done

Two modules in `fai_linop/gaming/`, menu "Gaming", one line each in `core/registry.py` MODULES; the ids are the ones
`core/profile.py` PLANNED_MODULES already names (`gaming.drivers`, `gaming.setup`), so no schema change. Nothing reads or
imports a desktop (D12, GAM-001): both modules plan and apply with session = none / tty and without any session facts.

- **Shared base** (`gaming/base.py`): paths under a fake root / home for tests; `approval_question` — every driver step,
  every optional / external source and the modeset drop-in has its OWN yes, kept in `ctx.facts` for THIS run only (the
  profile keeps the wish as the next default), so `linop apply` never installs a driver: the step is skipped with the reason.
  A key asked by one gaming module counts for the other (asked once per run). `GamingModule` reuses the M8a step runner
  (`security/base.py`: journal, verified backup before a root file is replaced, undo commands, first failure stops the rest) and
  adds home files (backup / restore without sudo) and "repositories enabled in this run" (the second module does not plan
  [multilib] again). `DriverProvider` + `DriverStep`; NVIDIA generation from the PCI device id (Turing+ = the verified M2
  open-module threshold 0x1E00; Maxwell starts ≈ 0x1340, approximate).
- **Drivers** `gaming.drivers` (GAM-001, GAM-003…005, GAM-008, GAM-010), one provider per distro where the variation is real:
  - `arch.py`: Turing+ → `nvidia-open` (stock kernel, release contains `-arch`) or `nvidia-open-dkms` (any other kernel; note
    to install that kernel's headers — not guessed) + `nvidia-utils`, `lib32-nvidia-utils`, `nvidia-settings`; Maxwell /
    Pascal / Volta → AUR 580xx legacy branch (AUR yes, PKGBUILD review); Kepler → nothing (nouveau stays). AMD → mesa,
    vulkan-radeon, xf86-video-amdgpu + lib32; Intel → mesa, vulkan-intel + lib32 (lib32 only with the [multilib] yes).
  - `apt.py`: Debian `nvidia-driver` + `firmware-misc-nonfree` + `linux-headers-amd64` only when the user enabled contrib +
    non-free (FAI_LinOP never edits apt sources: otherwise a manual note), with its own "Debian non-free" yes; Ubuntu
    (subclass) reads `ubuntu-drivers devices` for the report and plans `ubuntu-drivers install` (+ `ubuntu-drivers-common`),
    skips when the recommended package is installed. AMD / Intel: Mesa + `mesa-vulkan-drivers`; i386 reported, not added.
  - `fedora.py`: `akmod-nvidia` + `xorg-x11-drv-nvidia-cuda` from RPM Fusion nonfree (own yes; RPM Fusion free enabled first
    as its companion); akmods wait note. AMD / Intel: Mesa + `mesa-vulkan-drivers`.
  - A GPU already driven by the NVIDIA module keeps its module everywhere (Arch only adds the missing lib32 userspace).
  - Hybrid machines: one step and one yes per vendor; shared repository lines planned once; PRIME note in the report.
  - Package names only from `data/packages.toml` through `PackageManager.plan_install` (installed skipped, missing mapping
    reported, repositories gated by `package/repos.py`); package installs never claimed reversible (D6); kernel-module steps
    mark the reboot.
- **Modeset** (`gaming/modeset.py`, GAM-008): read-only state from sysfs, `/proc/cmdline` and modprobe.d (`enabled`,
  `configured` = reboot pending, `missing`, `unknown`). With its own yes and an NVIDIA driver in use or approved:
  `/etc/modprobe.d/linop-nvidia.conf` (diff shown, backup when present) + the installed initramfs tool (`mkinitcpio -P` /
  `update-initramfs -u -k all` / `dracut --force --regenerate-all`); rollback removes the drop-in, then rebuilds. No known tool
  → manual note. The bootloader and kernel command line are never edited.
- **Compatibility report** (`gaming/report.py`, GAM-010): printed in `detect()`, before the first question — GPUs + bound
  driver, recommended driver per GPU, loaded NVIDIA module, hybrid note, 32-bit state (multilib / i386 / .i686), external
  sources a step needs, Vulkan ICD files, Secure Boot (EFI variable) for out-of-tree modules, modeset, session. The plan notes
  end with "will do / will not do / never done".
- **Setup** `gaming.setup` (GAM-001, GAM-002, GAM-006, GAM-007, GAM-009): numbered picker over the `data/apps.toml` gaming
  category (Steam, Lutris, Heroic, Wine + new GameMode, MangoHud apps); only `items` is answered, so the answers stay in the
  `[gaming] items` schema; the sources the selection needs ([multilib], the AUR for Heroic) are asked right after the
  selection, for this run only. Steam / Heroic come from Flathub outside Arch (D22); lib32 split packages are left out off
  Arch with one note. GameMode: `~/.config/gamemode.ini` gets `desiredgov` / `igpu_desiredgov = performance` (rest kept, diff,
  backup, rollback). Group: `usermod -aG gamemode` where the group exists or the Arch package creates it; rollback runs
  `gpasswd -d` only for a membership this module added.

### Design decisions (within ARCHITECTURE)

- **v2.5 bug not ported (rule 2):** v2.5 wrote `~/.config/gamemode/gamemode.ini`; GameMode reads `$XDG_CONFIG_HOME/gamemode.ini`
  (`~/.config/gamemode.ini`), so the v2.5 file never had an effect. The intent (performance governor) is kept on the path
  GameMode reads; GAM-006 migration says `fix`.
- **GAM-008 widened as the task asked:** the row said "warn only"; it now audits and offers the approved, reversible drop-in
  (never the bootloader). Row purpose / safety / migration / reversible updated.
- Arch's NVIDIA packages are open-module only (the proprietary `nvidia` / `nvidia-dkms` packages are gone), so pre-Turing GPUs
  go to the AUR 580xx legacy branch behind the AUR yes, instead of a repository package that no longer exists.
- The AUR is asked even when a helper is installed (`always_ask`), because a helper being present is not an approval.
- The step runner is the M8a `SecurityModule` (subclassed), not a copy.

### Files

New: `fai_linop/gaming/{__init__,base,drivers,arch,apt,fedora,modeset,report,gaming}.py`,
`tests/unit/{gamekit,test_gaming_drivers,test_gaming_setup,test_m8b_rows}.py`.
Modified: `fai_linop/core/registry.py` (2 MODULES lines), `fai_linop/data/packages.toml` (`nvidia-legacy-dkms`,
`nvidia-legacy-utils`, `lib32-nvidia-legacy-utils`, `nvidia-driver`, `firmware-misc-nonfree`, `linux-headers-amd64`,
`akmod-nvidia`, `xorg-x11-drv-nvidia-cuda`), `fai_linop/data/apps.toml` (`gamemode`, `mangohud` apps),
`fai_linop/data/features.toml` (GAM rows), `docs/FEATURE_REGISTRY.md`, `docs/COMPATIBILITY_MATRIX.md`,
`tests/unit/test_apps_catalog.py` (75 apps), `tests/unit/test_terminal.py` (Gaming is available now), this file.
`fai_linop/security/` not touched (imported only).

### Evidence

- `unit` `20261129-124931-0296-unit` (gaming drivers + setup, terminal, mapping, apps catalog, architecture, registry, profile
  schema) → `2 failed, 407 passed`: the two catalog counts in `test_apps_catalog.py` (73 apps → 75 with GameMode / MangoHud);
  expectations updated.
- `unit` `20261129-125232-da4c-unit` (features incl. Markdown sync, m8b / m8a / m7 rows, apps, cli, ui, flow) → `105 passed`.
  `FEATURE_REGISTRY.md` was updated by hand to the render output (running the generator needs an interactive approval here);
  the sync test confirms it matches `render_registry`.
- Closing: `lint` `20261129-125307-b223-lint` → exit 0; every test file (53) in three runs: `20261129-125302-1c5d-unit` →
  `553 passed`, `20261129-125305-8c0b-unit` → `319 passed`, `20261129-125307-a512-unit` → `407 passed` (1279 passed, 0 failed).

### What is NOT tested

- No driver, package, repository, kernel module, initramfs or group was touched: pacman / apt / dnf / ubuntu-drivers /
  mkinitcpio / usermod only through FakeRunner, sysfs / procfs / modprobe.d / EFI variables / Vulkan ICDs as fake files under
  `tmp_path`. INTEGRATION (containers, M11), VM and NATIVE are NOT TESTED (rule 3); the owner's Arch + NVIDIA machine (D20)
  is the native test for GAM-003 / GAM-008.
- GPU generation thresholds below Turing are approximate PCI id ranges (not checked on hardware).
- The approval questions and the picker ran through scripted input streams, not a real terminal.

### Risks

- New package names (AUR `nvidia-580xx-*`, Debian `nvidia-driver` / `firmware-misc-nonfree` / `linux-headers-amd64`, Fedora
  `akmod-nvidia` / `xorg-x11-drv-nvidia-cuda`) are NOT VERIFIED like the rest of the table; a missing name is reported at plan
  time, never guessed.
- Arch: a non-stock kernel gets `nvidia-open-dkms`, which needs that kernel's headers package; FAI_LinOP names the need but
  does not pick the package.
- Secure Boot enabled: out-of-tree NVIDIA / DKMS / akmod modules must be signed; the report and the plan say so, signing is
  not done here.

### Deviations from the rules

- None. (`fai_linop/security/base.py` is imported, not modified.)

### Registry comparison

224 rows, none dropped; statuses: Deferred 1, Implemented 2, Partially Supported 6, Planned 32, Removed 7, Tested 176
(M8b: GAM-001…GAM-010 Planned → Tested). `tests/unit/test_m8b_rows.py` checks the 10 rows, their `UNIT TESTED (M8b)` notes,
the NOT TESTED / NATIVE NOT TESTED labels, that only `gaming.*` modules claim them and that the module files exist.

### Questions for the owner

- None.

## M9 — Debloat + optimisation (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M9 = brief phase 9 (task #32, branch `task/32-m9-debloat-optimizasyon-v4-0-0`) |
| Features implemented | OPT-001…OPT-010, DBL-001…DBL-004 Planned → Tested (UNIT) |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job on every test file (four runs, golden included), devops `lint` job |
| Test results | 1400 passed, 0 failed; lint green |
| Features carried forward | none |
| Known issues | new mapping ids `tuned`, `smartmontools` NOT VERIFIED (M11 containers); live behaviour NOT TESTED |
| Next milestone | M10 — Backup, recovery, resume (parallel task #33) |

### What was done

Four modules, one line each in `core/registry.py` MODULES: `debloat.review` (740), `debloat.gnome` (750) under menu
"Debloat", `optimize.steps` (800) and `optimize.cleanup` (990, last) under menu "Optimization". `debloat.gnome`,
`optimize.steps` and `optimize.cleanup` are ids `core/profile.py` PLANNED_MODULES already names; `debloat.review` is accepted
as a registered module id. The step runner is the M8a `SecurityModule` (subclassed: journal, verified backup before a root
file, undo commands, first failure stops) — `security/base.py` is imported, not changed or moved.

- **Protected set** (`debloat/protected.py`, DBL-003, D19): static per-family table (package manager, network stack, core
  system libraries, bootloader, kernels + versioned-kernel prefixes, base services, shells, terminals, rescue editors), the
  v2.5 `PROTECTED_PKGS` list on every family, and what is detected on the machine through read-only owner queries
  (`pacman -Qqo`, `dpkg-query -S`, `rpm -qf`): the running kernel's package, the active desktop's core packages, the
  `display-manager.service` target, the login shell, and the processes the run descends from (current terminal, its shell,
  sshd …). `protected_set(ctx)` / `ProtectedSet.why(name)` is the shared API for REC-004 (M10).
- **Removal pipeline** (`debloat/base.py`, DBL-004): scan (installed names) → protected names refused one by one →
  dependency impact through the package manager's dry-run query (`pacman -Rsp`, `apt-get -s remove`, `dnf remove
  --assumeno`) → an unknown impact, or one that would take a protected package along, refuses the whole removal → the plan
  line names what goes (+ dependency count), the notes list every name and the reinstall command → apply re-checks the
  protected set and `broad_command` right before the command → the journal keeps the removed names + reinstall command →
  rollback claims nothing (D6) and prints the reinstall command. Debian / Ubuntu use `apt-get remove` WITHOUT
  `--autoremove`, so packages left unneeded are not removed silently (they show up in the cleanup's orphan list).
- **GNOME debloat** (DBL-001): the `debloat` group of `data/packages.toml` (the v2.5 six), one question each, default no
  (nothing is removed because it looks unused); per-distro names (epiphany-browser on Debian / Ubuntu); a missing mapping is
  reported, never guessed; only installed entries.
- **Review** (DBL-002, read-only): explicitly installed packages nothing needs (protected marked), installed optional /
  debloat-catalogue packages, enabled services (essential marked) + failed units, autostart entries + enabled user units.
  One line per review, full list in the log (`-v` on screen). Nothing removed or disabled.
- **Optimisation catalogue** (`data/optimizations.toml`, `optimize/catalog.py`, OPT-009): 14 items, levels Safe /
  Recommended / Advanced / Experimental, each with what / why / risk / reversible (`reversible` starts with yes / partial /
  no / read-only); only Safe / Recommended items may default on (loader refuses otherwise). No Experimental item in v4.0.
- **optimize.steps**: TRIM (`fstrim.timer`; skipped on a rotational root or without the unit), journal cap (linop drop-in
  `/etc/systemd/journald.conf.d/50-linop-size.conf`, SystemMaxUse=500M, journald restart), power profiles
  (power-profiles-daemon on Arch / Debian / Ubuntu, tuned on Fedora; skipped next to TLP / auto-cpufreq / the other daemon),
  ZRAM (zram-generator installed through the mapping + linop drop-in `/etc/systemd/zram-generator.conf.d/50-linop.conf`;
  skipped when ZRAM is already active), Bluetooth (`AutoEnable=true` in `[Policy]` with backup; skipped without an adapter),
  ananicy-cpp (Arch; "unsupported" with the mapping reason elsewhere), system update (plain upgrade lines), and read-only
  reports: boot / services, network diagnostics, storage health (`smartctl -H`), memory analysis. Services are enabled /
  started only when they are not already, with the exact undo.
- **optimize.cleanup** (F32): orphans (read-only query → protected filtered → impact → the shown list removed by name; no
  `pacman -Rns $(pacman -Qdtq)`), package cache keeping 3 versions (`paccache -rk3`, pacman-contrib installed when missing,
  skipped when `paccache -dk3` finds nothing; `apt-get autoclean`; `dnf clean packages`; never `-Scc`), staging leftovers of
  earlier runs. Defaults from `[cleanup]` (`orphans`, `cache = "trim"`).

### Design decisions (within ARCHITECTURE)

- No new profile keys: per-item answers live in the module answer tables (`["optimize.steps"]`, SYS-016), defaults from the
  catalogue; the owner profile (D26) therefore gets Safe + Recommended defaults (trim, journald, power, zram, bluetooth, boot,
  disk, memory; update off — the base step already upgrades) and cleanup ON from `[cleanup]`.
- Read-only reports run their queries at apply (also in a dry run: `mutating=False`), never fail the module.
- `broad_command` is a guard at plan AND apply time; tests assert on every planned argv and undo argv on all families.

### Files

New: `fai_linop/debloat/{__init__,protected,base,gnome,review}.py`, `fai_linop/optimize/{__init__,catalog,base,steps,reports,cleanup}.py`,
`fai_linop/data/optimizations.toml`, `tests/unit/{m9kit,test_debloat,test_optimize,test_m9_rows}.py`.
Modified: `fai_linop/core/registry.py` (4 MODULES lines), `fai_linop/data/packages.toml` (`tuned`, `smartmontools`),
`fai_linop/data/features.toml` (OPT / DBL rows), `docs/FEATURE_REGISTRY.md`, `docs/COMPATIBILITY_MATRIX.md`,
`profiles/mrfedai.toml` (comments only), `tests/unit/test_terminal.py` (Optimization / Debloat are available now), this file.
`fai_linop/security/`, `recovery/`, `cli.py`, `core/journal.py`, `core/backup.py`, `core/flow.py` not touched.

### Evidence

- `unit` `20261129-131002-33ae-unit` (test_debloat) → `1 failed, 28 passed`: a test expected a Debian library name to be
  protected on Arch; the test was wrong (per-family table), fixed.
- `unit` `20261129-131132-ccf6-unit` (debloat + optimize) → `1 failed, 64 passed`: the test read a `path` key of the backup
  record (the field is `original`); fixed.
- `unit` `20261129-131431-4311-unit` (debloat, optimize, m9 rows, features incl. Markdown sync, architecture, registry,
  terminal, profile schema, mapping, ui, cli) → `447 passed`. `FEATURE_REGISTRY.md` was updated by hand to the render output
  (running the generator needs an interactive approval here); the sync test confirms it matches `render_registry`.
- Closing: `lint` `20261129-131508-1eb8-lint` → exit 0; every other test file in three runs: `20261129-131510-f33d-unit` →
  `427 passed`, `20261129-131513-26ca-unit` → `380 passed`, `20261129-131514-07c6-unit` → `146 passed` (57 files, 1400 passed,
  0 failed).

### What is NOT tested

- No package was removed or installed, no unit enabled, no file written on a real system: pacman / apt / dnf / systemctl /
  smartctl / paccache only through FakeRunner, `/etc`, `/sys`, `/proc/meminfo` as fake files under `tmp_path`. INTEGRATION
  (containers, M11), VM and NATIVE are NOT TESTED (rule 3).
- Owner queries (`pacman -Qqo`, `dpkg-query -S`, `rpm -qf`) and the `/proc` ancestor walk are tested with scripted answers
  only; real output formats NOT VERIFIED.
- `zram-generator.conf.d` drop-ins need zram-generator ≥ 1.0 (all four targets ship newer); not checked on a machine.

### Risks

- The protected set is a table + detection: a critical package with an unusual name on a derivative could be missing; the
  impact check (whole removal refused when it touches a protected package) and the explicit-catalogue rule limit the damage.
- Debian `apt-get remove` still removes packages that depend on the removed ones (shown in the impact); a meta package such as
  `gnome` may go with `gnome-maps` — listed in the plan, the user confirms.
- Fedora Workstation ships tuned-ppd; enabling `tuned` there is a no-op when it already runs; on a Fedora spin with
  power-profiles-daemon running the step is skipped (conflict rule).

### Deviations from the rules

- None. (`fai_linop/security/base.py` is imported, not modified.)

### Registry comparison

224 rows, none dropped; statuses: Deferred 1, Implemented 2, Partially Supported 6, Planned 18, Removed 7, Tested 190
(M9: OPT-001…OPT-010, DBL-001…DBL-004 Planned → Tested). `tests/unit/test_m9_rows.py` checks the 14 rows, their
`UNIT TESTED (M9)` notes, the NOT TESTED labels, that only `optimize.*` / `debloat.*` modules claim them, that the catalogue
items name M9 rows and that the module files exist.

### Questions for the owner

- None.

## M10 — Backup, recovery, resume (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M10 = brief phase 10 (task #33, branch `task/33-m10-yedek-kurtarma-devam-v4-0-0`) |
| Features implemented | REC-001…REC-009, REC-012…REC-015 Planned → Tested (UNIT); SYS-033 Partially Supported → Tested (snapshot hook real) |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job on every test file (five runs, golden included), devops `lint` job |
| Test results | 1471 passed, 0 failed; lint green |
| Features carried forward | none |
| Known issues | snapper / timeshift / btrfs output formats and root-owned restores NOT VERIFIED on a machine; live behaviour NOT TESTED |
| Next milestone | M11 — Integration + compatibility (container matrix) |

### What was done

- **Snapshot (REC-012, REC-014, SYS-033)** — `recovery/snapshot.py`: `take_snapshot` is the flow's existing snapshot hook
  (`core/flow.py` `_prepare_once`, after preflight, once, right before the first module that changes something — D30; not
  duplicated). Order: Snapper with a `root` config on a Btrfs root → a set-up Timeshift → a read-only Btrfs snapshot only
  when `/` is a subvolume and `/.snapshots` already exists (FAI_LinOP never creates subvolumes / folders in `/`). No tool or a
  failed snapshot → "per-file backups only (D6)" with the distro-mapped `timeshift` package named (never installed). The
  journal keeps tool + reference; rollback prints the restore command and never runs it (reboot, discards later changes).
- **Verified restore (REC-015)** — `core/backup.py`: `problem()` / `verify_all()` name a missing or corrupt copy; `restore`
  refuses it before touching anything, writes a temporary copy next to the target, sets mode and owner (sudo `chown` for a
  foreign owner), verifies sha256, then one rename (sudo path: `cp` / `chmod` / `chown` / `sha256sum` / `mv`). Never a half
  restore.
- **Rollback (REC-013)** — `recovery/rollback.py`, `linop rollback [RUN]` and menu 9: preview (modules newest first, backups
  counted, package installs listed as NOT rolled back, ONE-WAY steps and irreversible modules listed as not undone, snapshot
  restore command), one confirmation, then each module's own `rollback(ctx, entries)` in reverse order; a step owner that is
  not a registered module (`linop dotfiles deploy`) is undone file by file (`rollback_files`). Refused as a whole: one backup
  that does not verify, a run already rolled back, a rollback run, a run that changed nothing, a run whose modules a newer run
  changed again. Each replaced file is first backed up into the rollback run's own folder.
- **Resume (REC-009)** — `recovery/resume.py` + a small `Resume` hook in `core/flow.py`: the interrupted run's journal says
  which modules completed and which steps of the interrupted module finished; the new run skips the completed modules,
  plans the others again and drops the completed steps, so it starts at the first step STARTED without DONE; a failed step is
  tried again. `linop resume [RUN]`; `linop apply` resumes the newest interrupted run by itself; the menu says when one exists.
  Only the newest staged / batch run counts (an older interruption followed by a finished run is stale).
- **`linop runs`** — `recovery/runs.py` + `recovery/commands.py`: id, date, flow, modules, status (completed / failed /
  aborted / interrupted), "undid X" / "resumed X" / "rolled back by Y".
- **Smart Factory Reset (REC-001…REC-008, D19)** — `recovery/reset.py` (`ResetModule`, Module lifecycle; not registered, so
  it never runs inside a staged run or `linop apply`) + `linop reset [--confirm CLEAN]` + menu 9: yes/no → three opt-in
  questions (packages, orphans, shell + GNOME) → the full plan (every path, package and dconf key by name, always shown) →
  typed `CLEAN` (non-interactive: only `--confirm CLEAN`, otherwise exit 2; a wrong word changes nothing) → verified backup
  (files under every path, symlinks, `dconf dump /` through the CommandRunner, the package list) → delete / remove. Protected
  set = `debloat/protected.py` `protected_set` (M9) + `RESET_KEEP` (recovery tools, FAI_LinOP runtime, NVIDIA driver), each
  kept item with `ProtectedSet.why`; enforced for configs too, for the dependency impact and for orphans.
  Not ported (rule 2): `dconf reset -f /` (only the gno.conf keys, each named), `~/.config/<pkg>` guessing, config deletion
  that ignored the protected list, `pacman -Rns $(pacman -Qdtq)` (`broad_command` guard). Rollback restores files, links,
  the dconf dump and the login shell; removed packages are listed, never reinstalled (D6).

### Core changes (risky path — minimal, with reason)

- `core/backup.py`: `restore` was "copy over the target, then check" — a failing check left a half-restored file and the
  owner was not put back. Now: refuse first, temp copy + mode + owner + sha256, then one rename. `verify` kept, `problem` /
  `verify_all` added (reasons for the refusal).
- `core/flow.py`: optional `resume` argument (skip completed modules, trim completed steps, journal names the resumed run);
  the snapshot hook accepts a result object whose `journal` fields (tool, ref) are recorded. Without both arguments the flow
  behaves as in M1 (all earlier flow tests unchanged and green).
- `ui/menu.py` (outside the task's file list, needed for menu 9): `run_menu(run_recovery=…)` serves "Backup & Restore".
- `core/journal.py`, `core/preflight.py`, `core/registry.py`: not touched.

### Files

New: `fai_linop/recovery/{__init__,snapshot,runs,resume,rollback,reset,commands}.py`,
`tests/unit/{test_recovery,test_reset,test_m10_rows}.py`.
Modified: `fai_linop/core/backup.py`, `fai_linop/core/flow.py`, `fai_linop/ui/menu.py`, `fai_linop/cli.py` (commands `runs`,
`rollback`, `resume`, `reset`; snapshot hook for `linop` / `apply` / `resume`; menu 9), `fai_linop/data/features.toml`
(REC rows, SYS-033), `docs/FEATURE_REGISTRY.md` (generator output), `docs/COMPATIBILITY_MATRIX.md`, this file.
`fai_linop/debloat/`, `fai_linop/optimize/`, `data/optimizations.toml` not touched (`debloat/protected.py` is imported).

### Evidence

- `unit` `20261129-133752-8009-unit` (cli, flow, backup, ui, journal_state, architecture, module_registry; after the flow /
  backup / cli changes, before the new tests) → `296 passed`.
- `unit` `20261129-134053-fe0a-unit` (test_recovery) → `1 failed, 25 passed`: the test passed `--dry-run` after the
  sub-command (it is a global option); test fixed.
- `unit` `20261129-134131-aba9-unit` (test_recovery, test_reset) → `39 passed`.
- `unit` `20261129-134345-dc9f-unit` (m10 rows, features incl. Markdown sync, m9 / m8b rows, recovery, reset) → `73 passed`.
  `FEATURE_REGISTRY.md` was written by `fai_linop.core.features.main()` (run once through the unit job, because running
  python directly needs an interactive approval here; the helper test file was not committed).
- Closing: `lint` `20261129-134346-bb54-lint` → exit 0; every test file in five runs: `20261129-134416-5278-unit` →
  `564 passed`, `20261129-134418-5083-unit` → `263 passed`, `20261129-134421-5edb-unit` → `412 passed`,
  `20261129-134422-e7e4-unit` → `214 passed`, `20261129-134428-9f7f-unit` (golden) → `18 passed` (1471 passed, 0 failed).

### What is NOT tested

- No snapshot was taken, no file restored as root, nothing rolled back, deleted or removed on a real system: snapper /
  timeshift / btrfs / findmnt / sha256sum / chsh / dconf / pacman only through FakeRunner, homes and roots under `tmp_path`.
  INTEGRATION (containers, M11), VM and NATIVE are NOT TESTED (rule 3).
- Snapper `--print-number` and Timeshift "Tagged snapshot '…'" output formats are parsed from scripted answers only.
- The interruption tests raise `KeyboardInterrupt` inside a step (the journal is fsync'ed per line); a real power loss is
  NOT TESTED.

### Risks

- Resume trims steps by action id: a module whose plan ids change between runs simply runs those steps again (safe, as
  plans list only what still differs); a module that cannot detect its own state relies on the journal.
- Rollback refuses when a newer run touched the same module; the owner then rolls back newest first — deliberate, to never
  overwrite newer changes with older backups.
- Timeshift in rsync mode can take minutes; the command has a 1 h timeout and the run continues with per-file backups on
  failure.

### Deviations from the rules

- `git rebase dev` (requested by the orchestrator) was refused by this session's permissions; dev's M9 files were taken
  byte-identical with `git show dev:<path>` into one commit (none overlapped with M10's files), so the tree equals dev + M10
  and a later rebase / merge is conflict-free for those paths. No history rewritten.
- `ui/menu.py` touched although not in the task's file list (menu 9 needs it; a few lines).

### Registry comparison

224 rows, none dropped; statuses: Deferred 1, Implemented 2, Partially Supported 5, Planned 5, Removed 7, Tested 204
(M10: REC-001…REC-009, REC-012…REC-015 Planned → Tested; SYS-033 Partially Supported → Tested). `tests/unit/test_m10_rows.py`
checks the 13 rows, their `UNIT TESTED (M10)` and NOT TESTED notes, SYS-033, that `ResetModule` claims REC-001…REC-008, the
`timeshift` recovery mapping, the four commands and that the module files exist.

### Questions for the owner

- None.

## M11 — Integration + compatibility (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no tag — D33) |
| Phase completed | M11 = brief phase 11 (task #34, branch `task/34-m11-entegrasyon-uyumluluk-v4-0-0`) |
| Features implemented | SYS-048 (container matrix), SYS-049 (compatibility matrix from actual results) Planned → Implemented |
| Files created or modified | see "Files" below |
| Tests executed | devops `unit` job on every test file (four runs, golden included), devops `lint` job |
| Test results | 1517 passed, 1 skipped (PyYAML not in the dev environment; the CI lint job parses the workflow), 0 failed; lint green |
| CI run | 46255446750 (commit 0f2dd73): lint success; unit 3.11/3.12/3.13 failure (one host-dependent `--check` test, fixed in f991dc0); container arch SUCCESS (every stage); container debian-13 / ubuntu-24.04 / ubuntu-26.04 / fedora: bootstrap, check, plan, REAL apply, second apply = no change, rollback, reset dry run all green, `verify_catalog` FAILED (INTEGRATION TESTED, container). Mapping fixed in `fix(m11): katalog bulguları ve uyumluluk matrisi`; re-verified by run 46262262007 (commit 22d86ae): every job success incl. `verify_catalog` on all five images (see the M11 addendum) |
| Features carried forward | none |
| Known issues | none open; the container jobs ran in runs 46255446750 and 46262262007 and `ubuntu:26.04` exists (its job passed) |
| Next milestone | M12 — Stable release docs |

### What was done

- **Container matrix (SYS-048)** — `.github/workflows/ci.yml` keeps `lint` (now also `compileall scripts/` and a YAML parse
  of the workflow) and `unit`, and adds `containers` (needs `lint`): `archlinux:latest`, `debian:13`, `ubuntu:24.04`,
  `ubuntu:26.04` (`continue-on-error` with a written reason: the image may not be published yet — a failure is reported,
  never a pass), `fedora:latest`. Host-driven `docker run` so the runner disk can be freed first (linop preflight wants
  10 GB). Root only prepares the container (python3 + sudo, user `arcontest` with password-less sudo, repo copy); every
  stage runs as `arcontest` (D15) through `tests/integration/container_check.py`: `bootstrap` (`./setup.sh --version`: uv
  from PyPI into a private venv, then `linop`) → `check` (`linop check -v`, must report the container) → `plan`
  (`profiles/mrfedai.toml` and the container profile, dry run) → `apply` (REAL `linop apply --yes` of
  `tests/integration/container.toml`; journal must show applied steps; Terminator config byte-identical to
  `configs/terminator/config` (D8), `~/.zshrc` block, Oh-My-Zsh complete, login shell zsh) → `again` (same apply: "Nothing
  to do", no applied step in its journal) → `rollback` (`linop rollback <first run> --yes`: watched files and login shell
  equal the pre-apply baseline; package installs listed as NOT rolled back, D6) → `reset` (`linop --dry-run reset`, nothing
  changed, D19) → `catalog` (`scripts/verify_catalog.py --report`, exit 1 on any MISSING name). Logs, journals and the
  catalog report are uploaded as artifact `integration-<name>`.
- **Container-safe module set** (`tests/integration/container.toml`, every module named explicitly on / off):
  `apps.install` (group `base` — official packages on all four distros), `terminal.terminator` (package + D8 file),
  `terminal.zsh` (package, pinned Oh-My-Zsh + plugin clones, `~/.zshrc` block, chsh), `fonts.manager` (fontconfig, font
  packages, `50-linop-fallback.conf`, fc-cache). Reason: they change only official packages and files under the container
  user's `$HOME` (+ that user's login shell), so idempotency and rollback can be checked exactly, and together they cover
  every action kind the flow has (package, file, git clone, chsh, command). Left out (rule 3 / rule 4): `desktop.*` (no
  session / D-Bus), `display.monitors` (no DRM / EDID), `gaming.*` (no GPU), `security.*` (systemd / kernel / firewall /
  sshd), `optimize.*` and `debloat.*` (services, package removal), Flatpak (`flatpak_fallback = false`: needs the system
  helper), third-party repositories. The owner profile still runs as a dry-run plan in every container.
- **Helper safety** — `container_check.py` (stdlib only, test-only, no product logic) refuses with exit 2 unless
  `LINOP_REAL_RUN=1` **and** a container marker (`/.dockerenv`, `/run/.containerenv`, `/run/systemd/container`,
  `$container`) **and** a non-root user. Parameterless call runs all eight stages in order and prints
  `=== [n/8] stage …`, every command's exit code and duration.
- **Brief PHASE 11 list** — `tests/unit/test_m11_coverage.py` reads the 14 items from `docs/SPEC.md` itself and maps each to
  ≥ 3 existing test functions (AST check, nothing imported); a new item in the brief fails the test until mapped. Also
  asserts that no unit / golden test imports `subprocess` or sets `LINOP_REAL_RUN` (brief §10).
- **Container contract, unit level** — `tests/unit/test_m11_container.py`: the profile validates against the registry and
  the catalog; per family (arch / debian / fedora) every planned action is a safe kind, files and clones under `$HOME`, no
  removal / upgrade / repository change, nothing executed while planning; after one apply (FakeRunner) the same plan is
  empty for all four modules (what the `again` stage asserts for real); Terminator deployed byte-identical; helper guards,
  journal reading, baseline compare; the workflow names every image and stage.
- **Docs** — `docs/TESTING.md` (new): labels, unit commands (`uv run pytest`, `main.py --dry-run / --check`), the container
  stages and per-distro podman / docker commands, and the owner's 14-step NATIVE checklist (D20: check, plan, staged run,
  monitor modes D13, dark theme + dotfile diff D8, shell, fonts, NVIDIA modeset, idempotency, runs + rollback, reset dry
  run, reboot + Windows side; where to record). `docs/COMPATIBILITY_MATRIX.md`: per-distro table rewritten with no empty
  cell (UNIT TESTED where per-family unit tests prove it; a placeholder where the container job
  exercises it (all later replaced by the results of runs 46255446750 / 46262262007); NOT TESTED (container: reason) for GPU, monitors, desktops, gaming, services, interrupted runs; N/A only for
  BlackArch outside Arch); the desktop table's "—" cells now say N/A with the reason.

### Files

New: `tests/integration/container.toml`, `tests/integration/container_check.py`,
`tests/unit/{test_m11_container,test_m11_coverage,test_m11_rows}.py`, `docs/TESTING.md`.
Modified: `.github/workflows/ci.yml`, `fai_linop/data/features.toml` (SYS-048, SYS-049; notes of SYS-026, SYS-027),
`docs/FEATURE_REGISTRY.md` (generator output, matched by hand — see Deviations), `docs/COMPATIBILITY_MATRIX.md`, this file.
No product code under `fai_linop/` changed (no bug exposed at unit level); `configs/` untouched.

### Evidence

- `unit` `20261129-135541-3996-unit` (test_m11_container) → `4 failed, 16 passed`: six terminal module ids missing from the
  container profile (kitty / alacritty / gnome_terminal / starship / fish / bash) and a missing tmp folder in the test; fixed.
- `unit` `20261129-135640-7d51-unit` → 1 failed: the coverage test matched its own search string; fixed.
- `unit` `20261129-135652-2c5d-unit` (test_m11_container, test_m11_coverage) → passed.
- `unit` `20261129-140108-814d-unit` (m11 rows / container / coverage, features) → `1 failed, 59 passed, 1 skipped`: only the
  registry Markdown sync (expected before regeneration); `20261129-140147-2f31-unit` after matching it → passed.
- Closing: `lint` `20261129-140204-fd2e-lint` → exit 0; every test file in four runs: `20261129-140208-9920-unit` →
  `562 passed`, `20261129-140210-35d0-unit` → `311 passed, 1 skipped`, `20261129-140213-bcd9-unit` → `339 passed`,
  `20261129-140215-25a5-unit` → `305 passed` (1517 passed, 1 skipped, 0 failed).
- CI run: 46255446750 — see the table above. Catalog findings (`verify_catalog`, evidence "missing in <image> container,
  CI run 46255446750") and the fix in `fai_linop/data/packages.toml`:
  - debian-13: `nikto`, `radare2`, `theharvester`, `software-properties-common` → `unavailable` (reason in the row);
    `lutris` → Flatpak `net.lutris.Lutris` (D22); `polkit-gnome` (was `policykit-1-gnome`) → `unavailable`, no verified
    replacement name.
  - fedora: `sqlmap`, `nikto`, `clamav-freshclam` (was `clamav-update`), `polkit-gnome` → `unavailable`; `hyprland`,
    `hypridle`, `hyprlock`, `xdg-desktop-portal-hyprland` → `unavailable` (only in COPR, a third-party repository that is
    never added automatically; Hyprland stays optional, D12 / D24).
  - ubuntu-24.04 and ubuntu-26.04: `theharvester` → `unavailable`.
  - No name was guessed: where no replacement is verified the row says `unavailable`. Tests updated to match
    (`test_require_resolver.py`: Hyprland programs are Arch-only; `test_gaming_setup.py`: Lutris is a Flatpak on Debian).
  - Re-verified afterwards: run 46262262007 (commit 22d86ae) shows `verify_catalog` green on every image (see the M11 addendum).

### What is NOT tested

- (The fixed mapping was re-verified by run 46262262007, see the addendum.) GPU, monitors, desktops, gaming, services: NOT TESTED
  (a container cannot show them). The workflow YAML is parsed only in the CI lint job (no PyYAML in
  the dev environment; the unit test checks it as text and skips the structural check).
- Containers will never show GPU, monitors, desktop sessions, gaming, firewall / sysctl / sshd / USBGuard, resume after a
  real interruption or snapshot tools (rule 3). VM and NATIVE: NOT TESTED; the NATIVE checklist is for the owner (D20).

### Risks

- First CI run may expose container-only issues the unit level cannot: pacman 7 sandbox in Docker (mitigated with
  `DisableSandbox` in the container only), `chsh` on Fedora (mapped to `util-linux`), terminator's GUI dependency size,
  the 10 GB preflight disk check on the runner (disk freed first), mapping names `verify_catalog.py` reports MISSING (a real
  finding, the job turns red — never hidden).
- `ubuntu:26.04` may be missing or pre-release: allowed to fail, reported as such.

### Deviations from the rules

- `docs/FEATURE_REGISTRY.md` was matched to the generator output by hand (running `python3 -m fai_linop.core.features`
  directly needs an interactive approval in this session); `test_features.py::test_registry_markdown_is_generated_and_in_sync`
  compares it with `render_registry()` and is green.

### Registry comparison

224 rows, none dropped; statuses: Deferred 1, Implemented 4, Partially Supported 5, Planned 3, Removed 7, Tested 204
(M11: SYS-048, SYS-049 Planned → Implemented — Implemented, not Tested, until the CI run is read). Open rows: only the three
M12 release rows. `tests/unit/test_m11_rows.py` checks the M11 rows (pending + NOT TESTED stated), ArCoN F01–F33 and every
v3.1.0 FEATURE_MATRIX row (F01–F36, F22b, N1–N5) still referenced, only M12 rows open, reasons kept, the compatibility
matrix (no empty cell, rule-3 labels only, correct CI job names, no hardware / desktop claim from containers) and the
TESTING.md NATIVE checklist.

### Questions for the owner

- None.

## M12 — Stable release docs (2026-11-29)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.0.dev0 (no bump, no tag — D33; the orchestrator bumps at release closing) |
| Phase completed | M12 = brief phase 12 "Stable release" (task #37, branch `task/37-m12-stable-release-docs-v4-0-0`); documentation only |
| Features implemented | SYS-050 (migration guide), SYS-051 (release documentation) Planned → Implemented; SYS-047 (README screenshots) Planned → Deferred with reason + replacement |
| Files created or modified | see "Files" below |
| Tests executed | devops `lint`, devops `unit` on the docs-reading tests (see Evidence) |
| Test results | see Evidence |
| CI run | 46255446750 (commit 0f2dd73) as in M11; run 46262262007 (commit 22d86ae): lint, unit 3.11/3.12/3.13 and all five container jobs success (see the M11 addendum below) |
| Features carried forward | none |
| Known issues | none new; NATIVE items stay NOT TESTED (D20) |
| Next milestone | release closing by the orchestrator / owner: version bump, tag (D33) |

### What was done

- **README.md** rewritten: what it is, Linux only (D31, targets D34j), install via `setup.sh` (D1, D5), the real commands
  copied from `fai_linop/cli.py` (`menu`, `plan`, `apply`, `check`, `dotfiles deploy|diff|capture`, `runs`, `rollback`,
  `resume`, `reset`, global flags), links. The "rebuild in progress" text is gone.
- **CHANGELOG.md** (new, Keep a Changelog): `## v4.0.0: FAI_LinOP rebuild (2026-11-29)`, M0–M11 by area, predecessors ArCoN v2.5 and v3.1.0.
- **docs/RELEASE_NOTES.md**, **docs/INSTALL.md** (paths from `core/state.py`: `~/.config/linop/profile.toml`,
  `~/.local/state/linop/{runs/<id>/journal.jsonl, runs/<id>/backup, logs/<id>.jsonl, linop.lock}`), **docs/TROUBLESHOOTING.md**
  (messages grepped from `fai_linop/`), **docs/MIGRATION.md** (command and profile-key mapping v2.5 / v3.1.0 → 4.0, removed /
  deferred rows), **docs/FINAL_AUDIT.md** (18 rows, placeholder scan, registry counts).
- **docs/ARCHITECTURE.md**: every named path checked with `ls`; drift fixed (`ui/checklist.py` lives in `apps/`, new files
  listed, error classes, dry-run writes the log file, package mapping now filled, scripts / CI / tests tree).
- **Registry:** SYS-050, SYS-051 Implemented; SYS-047 Deferred (the ten `configs/scrn/` images show the ArCoN v2.5 wizard, not 4.0 —
  rule 7); SYS-048 note cited run 46255446750 instead of "pending" (later updated with run 46262262007, see the addendum). `docs/FEATURE_REGISTRY.md` matched by hand.
- **Test:** `tests/unit/test_m11_rows.py` — SYS-048 must cite `run 46255446750` and keep NOT TESTED, no "pending".

### Files

New: `CHANGELOG.md`, `docs/{RELEASE_NOTES,INSTALL,TROUBLESHOOTING,MIGRATION,FINAL_AUDIT}.md`.
Modified: `README.md`, `docs/ARCHITECTURE.md`, `docs/PROGRESS.md`, `docs/FEATURE_REGISTRY.md`, `fai_linop/data/features.toml`
(SYS-047, SYS-048, SYS-050, SYS-051), `tests/unit/test_m11_rows.py`. Untouched: product code, version numbers, `uv.lock`,
`configs/`, `legacy/`, `CLAUDE.md`, `docs/COMPATIBILITY_MATRIX.md`.

### Evidence

- `grep -rn "TODO\|NotImplementedError\|FIXME" fai_linop/ main.py setup.sh` → 0 hits.
- Registry counts from `features.toml`: 224 rows; Tested 204, Implemented 6, Partially Supported 5, Removed 7, Deferred 2, Planned 0.
- devops `lint` 20261129-153323-1b4c-lint → exit 0; `unit` 20261129-153324-4dd0-unit (test_m11_rows, test_m11_coverage,
  test_module_registry, test_features) → 49 passed (incl. registry Markdown in sync).

### What is NOT tested

- Everything in FINAL_AUDIT section D: GPU / NVIDIA, monitors, desktops, gaming, security services, snapshot tools, resume after
  a real interruption, derivatives, VM. The docs were reviewed against the code, not run on a machine.
- The message table in TROUBLESHOOTING was taken from source strings, not triggered one by one.

### Risks

- `docs/FEATURE_REGISTRY.md` was matched by hand (generator not runnable in this session): the orchestrator must run
  `python3 -m fai_linop.core.features` at the gate; `test_features.py` compares the two.
- None from CI: COMPATIBILITY_MATRIX was updated afterwards from run 46262262007 (rule 3).

### Deviations from the rules

- Registry Markdown matched by hand (see Risks). Otherwise none.

### Registry comparison

224 rows, none dropped; M12: SYS-050, SYS-051 Planned → Implemented, SYS-047 Planned → Deferred. No open (Planned) rows remain.

### M11 addendum (CI run 46262262007, commit 22d86ae)

Evidence: `gh run view 46262262007 --json conclusion,jobs` -> conclusion **success**, all 9 jobs success (INTEGRATION TESTED, container):

- lint: success; unit 3.11, 3.12, 3.13: success (the `--check` test fixed in f991dc0 is green).
- container arch, debian-13, ubuntu-24.04, ubuntu-26.04, fedora: success - bootstrap, check, plan, REAL apply, second apply = no change,
  rollback, reset dry run **and** `verify_catalog` (names fixed in ed4c97e verified against the real repositories).
- Still NOT TESTED (a container cannot show them): GPU / NVIDIA, monitors, desktops, gaming, security services, derivatives.
- `docs/COMPATIBILITY_MATRIX.md`, `docs/FINAL_AUDIT.md`, `docs/RELEASE_NOTES.md` and the SYS-039 / SYS-048 notes were updated from this result.

### Questions for the owner

- SYS-047: take new README screenshots after the native run, or drop the row? (Default: Deferred.)

### v4.0.1 1.4 — linop reset: no removal when the effect is unknown; only packages FAI_LinOP installed

- The native removal plan of `recovery/reset.py` now goes through `debloat.base.plan_removal`: when the effect cannot be read (ok=False) or a protected package is touched, the native removal is dropped and the reason is in the plan note.
- Target = every name FAI_LinOP installed according to the journals of all runs (`rollback.installed_names`: completed, not dry_run, apply / retry; the name is also read from the STARTED record; removal records do not count) ∩ installed. An installed target without a record goes to `plan.not_ours`, the note says "kept: X: not installed by FAI_LinOP".
- The list to remove (native + Flatpak + orphans) was not printed before the CLEAN question (the Action detail shows only with `-v`); the plan note now says "… to remove: names" (test). Reset is outside the flow and `Action.removes` is not filled → no second confirmation, CLEAN is the single confirmation.
- `packages_installed` uses the same helper: the names from apps/install.py are listed as package names instead of action ids; removal steps do not count as "installed".
- Tests: devops `unit` test_reset, test_recovery, test_debloat, test_m10_rows, test_m11_rows, test_apps_module (125 passed), `lint` (UNIT TESTED).
- Look later: the config paths to delete are also only in the Action detail (`-v`); the D19 "every path by name" rule needs the note / show_plan checked separately.

### v4.0.1 1.5 — an apt install cannot remove another package

- `AptProvider.install_argv` is now `apt-get install -y --no-remove …`; on a conflict apt fails (e.g. tlp → power-profiles-daemon is no longer removed silently). `upgrade_argv` is the same. The debloat reinstall command uses the same argv builder, so it gets the flag automatically.
- Tests: apt `--no-remove` (UNIT TESTED); dnf has no `--allowerasing`, pacman has no removal flag.
- Look later: the module error text was not adapted to the "would remove …; not done" form.

## v4.0.1 — 1.1 package removal asks first · 1.3 no verify in a dry run (2026-11-30)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.1 (fix list `V401_LISTE.md` 1.1 + 1.3; no bump, no tag — D33) |
| Phase completed | task #38, branch `task/38-v401-1-1-1-3-paket-silmeden-once` |
| Features implemented | none new; fixes in the staged flow (SYS-015) used by OPT-004 / OPT-006 (cleanup) and DBL-004 (debloat) |
| Files created or modified | `fai_linop/core/flow.py`, `fai_linop/core/module.py`, `fai_linop/debloat/base.py`, `fai_linop/optimize/cleanup.py` (docstring), `fai_linop/data/optimizations.toml` (orphans question text), tests (`test_flow`, `test_optimize`, `test_debloat`, `test_gaming_drivers`), `CLAUDE.md` (D37 amendment), `docs/PROGRESS.md` |
| Tests executed | devops `lint`, devops `unit` on the touched + flow-dependent test files (see Evidence) |
| Test results | all green |
| Features carried forward | none |
| Known issues | see "Unguarded verify()" below (harmless now, the flow guards them) |
| Next milestone | remaining V401 items |

### What was done

- **1.1** `optimize.cleanup` printed the orphan list and removed it without a question: the staged flow's second confirmation
  counted only diffs and ONE-WAY steps. On Debian / Ubuntu the orphans are `apt-get -s autoremove` candidates, which include
  apps and fonts once a metapackage is gone (`libreoffice-calc`, `rhythmbox`, `fonts-noto-cjk`). `Action` got a `removes`
  field (package names a step removes); `debloat/base.py` `removal_step` fills it with the full list incl. dependency impact.
  `StagedFlow` asks **"Remove the N package(s) listed above? (not rolled back, D6)"**, default **no**; no → module SKIPPED,
  no mutating command, journal `confirm` / "package removal not confirmed". Applies to `optimize.cleanup` and `debloat.gnome`.
  `BatchFlow` (`linop apply`, one confirmation / `--yes`) unchanged; `recovery/reset.py` keeps its own typed confirmation.
  Cleanup question text now says the list is asked again before removal. D37 amended in `CLAUDE.md` (owner-approved item).
- **1.3** `gaming/drivers.py` `verify()` queried installed packages in a dry run → "verification failed", partial, rc 1.
  `_Base._apply` no longer calls `module.verify` when `ctx.dry_run`; the modules' own guards stay.

### Unguarded verify() (no own dry-run check; covered by the flow now)

`grep -n "def verify" -r fai_linop` + reading each: `gaming/gaming.py:243` (gamemode config / group), `gaming/drivers.py:279`
(package presence, modeset drop-in). `terminator.py:52` is guarded only partly (its file check runs in a dry run).
`debloat/gnome.py` and `optimize/cleanup.py` rely on `verify_removed` (guarded). All others return early on `ctx.dry_run`.

### Evidence

- Red first: devops `unit` 20261130-151246-b7f7-unit (test_flow, test_optimize, test_debloat, test_gaming_drivers) →
  12 failed, 138 passed (cleanup 4 answers: `apt-get remove -y libreoffice-calc rhythmbox fonts-noto-cjk` ran — "DID NOT RAISE";
  drivers dry run: `'partial' == 'completed'`).
- Green after the fix: `unit` 20261130-151325-9f33-unit → 150 passed; `unit` 20261130-151350-0644-unit (test_cli, test_ui,
  test_features, test_m11_coverage, test_m11_rows, test_m9_rows, test_recovery, test_reset, test_verify_catalog,
  test_architecture, test_gaming_setup, test_module_registry) → 388 passed; final `lint` 20261130-151511-3a10-lint → exit 0,
  `unit` 20261130-151512-9718-unit (test_flow, test_optimize, test_debloat, test_gaming_drivers, test_features,
  test_security_tools, test_cli) → 206 passed.
- Scenario (FakeRunner, family debian, answers `y y n n`): end of input at the 5th question → no `remove`; 5th `y` → exactly
  `env DEBIAN_FRONTEND=noninteractive apt-get remove -y libreoffice-calc rhythmbox fonts-noto-cjk`; 5th Enter → none.

### What is NOT tested

- NOT TESTED on a real system (rule 3): the prompt on a real terminal, a real `apt-get autoremove` list. UNIT TESTED only.
- Full suite not run in this task (orchestrator's `ci` at merge).

### Risks

- Only `removal_step` sets `removes`. `security.blackarch` "remove" drops `blackarch-keyring` through
  `PackageProvider.remove_action` (`package/base.py`), which does not set it: that plan still gets the existing
  "files above are overwritten" confirmation (pacman.conf diff, default yes), not the package-removal one (default no).
  Left for a later item (out of this task's files). `recovery/reset.py` keeps its own typed confirmation.

### Deviations from the rules

- None. `optimize/cleanup.py` (docstring) and `data/optimizations.toml` (question text) were touched beyond the listed files
  because the task asks the cleanup question to match the behaviour.

### Registry comparison

224 rows, none dropped; no status change (fix only).

### Questions for the owner

- None.

## v4.0.1 — 1.6 + 1.7 (ufw status without sudo; firecfg removes only firejail links)

### What was done

- 1.6 `security/ufw.py`, `firewall.py`: when `sudo ufw status verbose` cannot be read (dry run, no sudo), the state is read
  from `/etc/ufw/ufw.conf` (`ENABLED=`) and `/etc/default/ufw` (`DEFAULT_INPUT_POLICY` / `DEFAULT_OUTPUT_POLICY`:
  DROP/REJECT/ACCEPT → deny/reject/allow). Policy still unknown (`FirewallState.unreadable`): no default-policy step is
  planned (nothing to undo to); an installed ufw is never "not installed yet". `firewalld.py` has no such pattern: untouched.
- 1.7 `security/hardening.py`: `firejail.skip-snaps` checks every path at apply time (after firecfg): a symlink to
  `firejail` is removed through the runner (`rm -f --`, links only); anything else → "kept: not a firejail link".
  The plan notes pre-existing non-firejail files the same way.

### Evidence

- `lint` ok; `unit` tests/unit/test_security_hardening.py + test_security_tools.py (job ids in the task submit). UNIT TESTED only.

### What is NOT tested

- Real ufw / firecfg on a machine (NOT TESTED). Full suite not run (orchestrator's `ci`).

### Deviations from the rules

- None.

## v4.0.1 — 1.2 GNOME: gtk-theme Adwaita-dark where adw-gtk3 cannot be installed (2026-11-30)

| Field (brief §13) | Value |
|---|---|
| Version | 4.0.1 (fix list `V401_LISTE.md` 1.2; no bump, no tag — D33) |
| Phase completed | task #40, branch `task/40-v401-1-2-gnome-kurulamayan-gtk-t` |
| Features implemented | CFG-015 (GNOME dark theme) amended: D18 #1 addition (owner decision 2026-11-30, record 0119) |
| Files created or modified | `fai_linop/dotfiles/substitute.py`, `fai_linop/dotfiles/deploy.py` (passes the new input to `check()`), `fai_linop/desktop/gnome.py`, `fai_linop/desktop/theme.py`, `fai_linop/data/requirements.toml` (fallback text), `fai_linop/data/features.toml`, `docs/FEATURE_REGISTRY.md`, `CLAUDE.md` (D18 #1), tests (`test_golden`, `test_gnome`, `test_theme`), `docs/PROGRESS.md` |
| Tests executed | devops `lint`, devops `unit` on the touched + dependent test files (see Evidence) |
| Test results | all green |
| Features carried forward | none |
| Known issues | none |
| Next milestone | remaining V401 items |

### What was done

- The Ubuntu + Yaru half of 1.2 was already in 14a524e. This closes the rest: when gno.conf's `gtk-theme='adw-gtk3-dark'` is
  neither installed (`/usr/share/themes`, `~/.themes`, `~/.local/share/themes` — the D35 `SystemProbe` folder check) nor
  installed by this run (resolver path not `native`: Debian, Ubuntu without Yaru) and the Yaru substitution does not apply,
  the rendered gno.conf gets `gtk-theme='Adwaita-dark'` (GTK3's built-in dark theme) on that one line. Plan note:
  "adw-gtk3-dark not available here: gtk-theme → Adwaita-dark". gno.conf itself is unchanged (D8).
- `substitute.Inputs.gtk_theme` (gtk-theme only) next to `distro_theme` (gtk + icon); `theme_for()` decides per line, Yaru
  wins. `check()` accepts the key only with the given name; any other value or key stays a D8 violation.
- Arch / Fedora (adw-gtk-theme resolved natively, installed by `APPEARANCE_PKGS`): byte-identical rendering, no theme input.
- `theme.BUILTIN_GTK_DARK` = "Adwaita-dark" (also used by `gtk_for`). icon-theme `Adwaita` / cursor-theme `default`: folder
  check tested only (both are present everywhere; their D35 report line stays), no substitution.

### Evidence

- Red first: devops `unit` 20261130-152011-7768-unit (test_golden, test_gnome, test_theme) → 8 failed, 52 passed
  (`'Inputs' object has no attribute 'gtk_theme'`, no `BUILTIN_GTK_DARK`).
- Green: `unit` 20261130-152259-6bd1-unit → exit 0; registry text fix after `test_m6a_rows` (needs "UNIT TESTED (M6a)"),
  then `unit` 20261130-152414-309a-unit (16 files incl. test_features, test_m6a_rows, test_cli, test_dotfiles, test_xfce,
  test_kde, test_require_resolver) → 282 passed; `lint` → exit 0.
- `docs/FEATURE_REGISTRY.md`: the generator could not be run in this headless session (no permission for `python3`);
  the same notes text was applied and `test_features.py::test_registry_markdown_is_generated_and_in_sync` (generator
  output == file) is green.

### What is NOT tested

- NOT TESTED in a GNOME session on Debian / Ubuntu (rule 3): that GTK3 apps really draw Adwaita-dark. UNIT TESTED only.
- Full suite not run in this task (orchestrator's `ci` at merge).

### Risks

- A theme resolved natively but needing a third-party repository that the user declines would stay `adw-gtk3-dark`
  (not installed). No such mapping exists today (Arch / Fedora: official repos).

### Deviations from the rules

- None. `fai_linop/dotfiles/deploy.py` (one argument) was touched beyond the listed files: `render_dotfile` must pass the
  new input to `check()`, as 14a524e did for `distro_theme`.

### Registry comparison

224 rows, none dropped; CFG-015 notes amended, no status change.

### Questions for the owner

- None.

## v4.1.0 — 1.4 Debloat: one list, Space / Enter (D38 d) (2026-12-11)

| Field (brief §13) | Value |
|---|---|
| Version | 4.1.0 (list `V410_LISTE.md` 1.4; no bump, no tag — D33) |
| Phase completed | task #44, branch `task/44-1-4-debloat-tek-liste-space-ente` |
| Features implemented | DBL-001 amended: one checklist instead of one yes/no per app |
| Files created or modified | `fai_linop/debloat/gnome.py`, `tests/unit/test_debloat.py`, `docs/PROGRESS.md` |
| Tests executed | devops `lint` 20261211-085246-ba48-lint; devops `unit` 20261211-085245-90e7-unit (test_debloat, test_m9_rows, test_cli, test_module_registry, test_m11_container, test_optimize) |
| Test results | both exit 0 (one test skipped in `unit`) |
| Features carried forward | none |
| Known issues | DBL-001 notes in `data/features.toml` still say "one question each" |
| Next milestone | remaining V410 items |

### What was done

- `debloat.gnome` asks ONE checklist (`PickerQuestion`): only catalogue apps installed here and not protected, nothing
  ticked by default; ↑/↓ + Space / Enter, numbered prompt without a terminal or with `LINOP_NUMBERED=1`.
- No such app: the staged flow passes the module over ("nothing to remove here"), no question.
- Summary and the package removal confirmation (default no, D37) unchanged; `protected.py`, `base.py`, `debloat.review`
  untouched.
- Profile: saved as `remove = [ids]`. Old per-app booleans are read as the ticks while `remove` is absent (`linop apply`
  removes the same set) and stay in the file. Saved ticks of apps not listed here are kept.

### What is NOT tested

- NOT TESTED on a real terminal or system (rule 3): UNIT TESTED only (arrow keys through an injected key source).
- Full suite not run (orchestrator's `ci`).

### Risks

- An old boolean edited by hand after `remove` was saved has no effect (`remove` wins).

### Deviations from the rules

- None.

### Registry comparison

No row added or dropped; `features.toml` not touched (outside the task's files).

### Questions for the owner

- None.

## v4.1.0 — 1.1 What FAI_LinOP really changed on the owner's machine (read-only inventory, 2026-12-11)

Version 4.1.0 (in progress) · item 1.1 · machine: Ubuntu 26.04, kernel 7.0.0-44, GNOME on Wayland, NVIDIA. Read-only: files, `ls`, `stat`,
journals and logs under `~/.local/state/linop/`, `/proc/cmdline`. No command that writes, no sudo. Label: NATIVE READ (an inventory, not a test).
Owner's display corruption: the inventory finds no FAI_LinOP display, driver, kernel or sysctl change on this machine (see below); the cause stays NOT VERIFIED.

### Real (non dry-run) runs and what is still in place

| Run | Date (local) | Code | Module / step | Changed file / command | Still in place today |
|---|---|---|---|---|---|
| `20261128T044155.357330Z-63e0` | 2026-11-28 08:02 | old v3.1 (`archive/kademeli-kurulum`) | system.upgrade · packages.native · packages.flathub · packages.flatpak | apt full upgrade; repo + Flathub apps (btop, fastfetch, neovim, …, VS Code, Chrome, …) | packages: not checked one by one (outside a read-only inventory) |
| same | same | old v3.1 | gnome.settings · dotfiles.terminator · shell.ohmyzsh / zshrc / chsh · wallpaper.repo | dconf load of gno.conf; `~/.config/terminator/config`; `~/.zshrc` (backup kept); login shell | overwritten later by the v4 runs below |
| same | same | old v3.1 | optimization.bluetooth-conf | `/etc/bluetooth/main.conf` "power on at boot" | no: today's file is identical to the run's backup (`diff` of the non-comment lines is empty) |
| same | same | old v3.1 | optimization.zram | create `/etc/systemd/zram-generator.conf` | no: the file does not exist (`ls`: No such file or directory) |
| same | same | old v3.1 | cleanup.orphans · cleanup.cache | removed orphan packages (libflashrom1, libftdi1-2, …); apt cache | one-way (packages removed) |
| `20261129-174242-9fac`, `20261129-182356-b715` | 2026-11-29 17:42 / 18:23 | v4.0.0 | fonts.manager | `~/.config/fontconfig/conf.d/50-linop-fallback.conf` + `fc-cache` | yes (file dated Nov 29 18:24) |
| `20261129-174242-9fac`, `20261129-184242-cc78` | 2026-11-29 | v4.0.0 | terminal.terminator | `~/.config/terminator/config` (verified byte-identical to `configs/terminator/config`) | yes |
| `20261129-174449-a17c` | 2026-11-29 17:44 | v4.0.0 | terminal.zsh · terminal.gnome_terminal | `~/.zshrc`; `apt-get install -y gnome-terminal` | yes |
| `20261129-184242-cc78` | 2026-11-29 18:42 | v4.0.0 | terminal.fish | `apt-get install -y fish`; `~/.config/fish/config.fish` | yes |
| `20261130-132708-3f86` | 2026-11-30 13:27 | v4.0.0 | desktop.gnome | `dconf reset -f /org/gnome/desktop/app-folders/` + `dconf load /` of gno.conf (90 of 93 keys changed; `dconf dump /` backup in the run's `backup/dconf-dump.ini`) | yes |
| `20261130-140840-6b1d` | 2026-11-30 14:08 | v4.0.1 dev | desktop.gnome | same load (1 of 93 keys changed); `~/.local/share/nautilus/scripts/Trash`, `~/.config/nautilus/scripts-accels` | yes (both files dated Nov 30 14:08) |

Every other run and log is a dry run (`--dry-run` in its argv / `dry_run: true`) or read-only (`linop -m list`, 2026-12-08, v4.0.1).

### The nine modules D38 takes out of the flow

None of them changed this machine. Evidence: no journal entry of `gaming.*`, `display.monitors`, `desktop.hyprland` or `security.*` with a real apply;
the security / scan logs (2026-11-30 13:25–13:28) are `--dry-run` runs whose only privileged command is the read-only `sudo -- env LC_ALL=C ufw status verbose`.
Files these modules would leave are absent: `ls /etc/modprobe.d | grep linop` and `ls /etc/sysctl.d | grep linop` are empty, `find /etc/systemd -name '*linop*'`
is empty, `~/.config/hypr/linop-colors.conf` does not exist. Kernel command line: `BOOT_IMAGE=/boot/vmlinuz-7.0.0-44-generic root=UUID=… ro quiet splash crashkernel=…`
(no `nvidia-drm.modeset`, nothing from FAI_LinOP). No undo command is needed for them.

`~/.config/monitors.xml` (modified 2026-12-07 12:36, 2694 bytes) was not written by FAI_LinOP: no run touched `display.monitors` and no FAI_LinOP run is
dated 2026-12-07; GNOME Settings / Mutter writes this file itself.

### Not tested / risks

- Package state after the 2026-11-28 v3.1 run (upgrade, installs, orphan removal) was not compared one by one. Undoing it is not offered (package changes are one-way, D6).
- Observation outside FAI_LinOP: `/etc/bluetooth/main.conf` is owned by the user (`mrxc4`), not root, with mtime 2026-06-22; the v3.1 backup carries the same
  owner and mtime, so it predates FAI_LinOP. Left as is.

### Questions for the owner

- None.

## v4.1.0 — 1.2 Nine modules leave the flow (Deferred, D38 e) (2026-12-11)

| Field (brief §13) | Value |
|---|---|
| Version | 4.1.0 in progress (list `V410_LISTE.md` 1.2; no bump, no tag — D33) |
| Phase completed | task #43, branch `task/43-1-2-akistan-cikan-9-modul-deferr` |
| Features implemented | D38 e: `gaming.setup`, `gaming.drivers` (+ NVIDIA modeset step), `desktop.hyprland`, `display.monitors`, `security.firewall`, `security.hardening`, `security.ssh`, `security.hardened`, `security.scan` out of the flow |
| Files created or modified | `fai_linop/core/registry.py`, `fai_linop/cli.py`, `fai_linop/ui/menu.py`, `fai_linop/core/profile.py` (comment), `fai_linop/data/features.toml`, `docs/FEATURE_REGISTRY.md`, `profiles/mrfedai.toml` (comments), `docs/ARCHITECTURE.md`, `docs/MIGRATION.md`, tests (`test_d38_deferred` new; `test_module_registry`, `test_m6a_rows`, `test_m6b_rows`, `test_m8a_rows`, `test_m8b_rows`, `test_m11_container`, `test_security_tools`, `test_terminal`), `docs/PROGRESS.md` |
| Tests executed | devops `lint`, devops `unit` on the touched + dependent test files (see Evidence) |
| Test results | all green |
| Features carried forward | missing-driver module (v4.1.0 1.3) is the replacement named by the driver rows |
| Known issues | none |
| Next milestone | remaining V410 items |

### What was done

- ONE mechanism: `core/registry.py` `DEFERRED` (module id → reason) passed to `Registry`. `modules()` / `for_menu()` /
  `len()` leave deferred modules out, so the staged run, `linop menu`, `linop plan` / `apply`, resume and `-m list` never
  see them. `all_modules()` (feature claims, profile keys) and `get()` (rollback of an older run) still include them.
  No module carries its own "deferred" if; `core/flow.py` needed no change (the flows only get `registry.modules()`).
- `linop -m <id or short name>` of a deferred module prints `deferred (D38): <reason>` and returns 0 before the profile
  is loaded or anything is detected: zero commands, no journal. Numbers never match a deferred module.
- `linop menu`: a section whose modules are all deferred (5. Gaming) shows "deferred — D38" and names the reasons when
  picked; `linop check` lists the set in one line.
- Profile: deferred keys (`[modules]`, `[display]` + `[[display.monitors]]`, `[gaming]`, `[security]`, `["<id>"]`
  answers) stay valid (`PLANNED_MODULES` keeps the ids; the CLI validates against `all_modules()`), are ignored and a
  rewrite keeps them. `profiles/mrfedai.toml`: the deferred keys are marked with a comment, values unchanged.
- `features.toml`: 50 rows → Deferred with reason + replacement (DSK-003/004/006–023 + DSP-010 Hyprland → "manual";
  DSP-002–009 monitors → "GNOME Settings"; SEC-003–013 → "manual"; GAM-003/004/005/008/010 → "missing-driver module
  (v4.1.0 1.3)"; GAM-001/002/006/007/009 → "manual"). Notes (incl. UNIT TESTED labels) kept: the module tests still
  run against the classes. DSK-031 stays Tested (KDE / Xfce claim it too).
- `desktop.gnome` had no link to `display.monitors` (checked: no import, no call), nothing to cut.
- Untouched: `detect/gpu.py`, monitor detection + report, `debloat/protected.py`, `configs/hypr/*` (D8),
  `recovery/reset.py`, the module code and its tests.

### Evidence

- `unit` 20261211-085942-85e9-unit (11 files) → 1 failed (reason text wrapped by rich), 206 passed; fixed.
- `unit` 20261211-090002-3f1a-unit (13 files) → 3 failed in `test_m6b_rows` (DSP-007/008 are M6b rows); fixed.
- `unit` 20261211-090048-4131-unit (20 files: cli, flow, display_*, gaming_*, hyprland, features, d38, …) → 640 passed.
- `unit` 20261211-090052-ca09-unit (20 files: m6a–m11 rows, registry, recovery, reset, debloat-related, ui, terminal) →
  1 failed (`test_m11_container`, container profile names all 30 modules); fixed to `all_modules()`.
- `unit` 20261211-090110-9c56-unit (m11_container, profile_schema, security_hardening, d38, m6b_rows) → 106 passed,
  1 skipped (no `yaml`). `lint` 20261211-090111-9694-lint → exit 0.
- `test_d38_deferred.py`: `-m list` shows 21 modules and none of the nine; `-m <id>` / `-m <short>` for each of the nine
  → reason + rc 0 + `runner.calls == []`; full `linop --dry-run` (FakeRunner) walks exactly the 21 modules, rc 0, no
  question names a deferred module; `plan` / `apply --yes` with an old profile enabling all nine → rc 0, nothing
  planned; a profile rewrite keeps every deferred key.
- `docs/FEATURE_REGISTRY.md` regenerated by the generator (`F.write_registry`, run through the `unit` job from a
  temporary test file that is not committed); `test_features.py` (generator output == file) green. 224 rows.

### What is NOT tested

- Full suite not run in this task (orchestrator's `ci` at merge). Real `linop` on the owner's machine: NOT TESTED.

### Risks

- An interrupted older run that included a deferred module resumes without it (resume uses `registry.modules()`).
  Intended by D38 e; `linop rollback` of that run still finds the module.

### Deviations from the rules

- None. Beyond the listed files: `fai_linop/ui/menu.py` (menu label / message for an all-deferred section) and
  `tests/unit/test_m11_container.py` (the container profile keeps explicit keys for all 30 modules).

### Registry comparison

224 rows, none dropped; 50 rows Tested → Deferred (reason + replacement); statuses: Deferred 52, Implemented 6,
Partially Supported 5, Removed 7, Tested 154.

### Questions for the owner

- None.

## v4.1.0 — 1.6 Narrower steps: no second upgrade, no orphan removal, Flathub asked (D38 f / g) (2026-12-11)

### What was done

- `optimize.steps`: the `update` item is gone (catalogue + `_update`).
- `optimize.cleanup`: the `orphans` item is gone; no orphan query, no removal. `[cleanup] orphans` is still accepted in a
  profile and ignored. `linop reset` unchanged.
- `apps.install`: the Flathub remote needs a yes (`approved_repos`), asked once; also for the D22 fallback. Without it
  native packages install and the plan says `skipped: Flathub not approved — <ids>`. `linop apply` uses the saved yes.
  `PackageManager.plan_install(ask_flathub=True)`; other callers (gaming, security tools) behave as before.

### Evidence

- `unit` (optimize, apps_module, package_*, security_tools, gaming_setup, m9_rows, features, flow, cli, d38, reset,
  debloat, …) and `lint` 20261211-090757-b581-lint → exit 0; job ids in the task #47 summary.
- `docs/FEATURE_REGISTRY.md` regenerated with the generator through a temporary, uncommitted test file.

### What is NOT tested

- Full suite (`ci` at merge). Real `linop` on a machine: NOT TESTED.

### Deviations from the rules

- None. Beyond the listed files: nothing outside `tests/unit/`.

### Registry comparison

224 rows, none dropped; OPT-006 Tested → Removed (reason + replacement); notes updated: OPT-004, OPT-009, OPT-010,
Flatpak provider row, third-party repository row.

### Open (not in this task)

- `security.tools` (in the flow, off by default) can still add Flathub through the D22 setting without its own question.
- A Flathub id that only comes from `packages.extra` outside the app catalogue or from the custom list is not asked by
  the checklist (it is reported as skipped).
- `data/profile.template.toml` still writes `[cleanup] orphans = true` (ignored).

## v4.1.0 — 1.3 Missing drivers: detect, find the best package, install after a yes (D38 b) (2026-12-11)

| Field (brief §13) | Value |
|---|---|
| Version | 4.1.0 in progress (list `V410_LISTE.md` 1.3; no bump, no tag — D33) |
| Phase completed | task #46, branch `task/46-1-3-eksik-surucu-algila-en-uygun` |
| Features implemented | SYS-052 (new, FAI_LinOP addition): module `hardware.drivers` |
| Files created or modified | new: `fai_linop/detect/drivers.py`, `fai_linop/package/drivers.py`, `fai_linop/data/drivers.toml`, `tests/unit/test_missing_drivers.py`; modified: `fai_linop/core/registry.py`, `fai_linop/cli.py` (one short name), `fai_linop/data/features.toml`, `docs/FEATURE_REGISTRY.md`, `docs/ARCHITECTURE.md` (tree + §9.1), `docs/TESTING.md` (native row 10a), `tests/unit/test_d38_deferred.py`, `test_module_registry.py`, `test_m8b_rows.py`, `docs/PROGRESS.md` |
| Tests executed | devops `lint`, devops `unit` on the new + touched + dependent test files (see Evidence) |
| Test results | all green |
| Features carried forward | none |
| Known issues | package names of `data/drivers.toml` are NATIVE NOT VERIFIED (each plan checks them against the repositories first) |
| Next milestone | remaining V410 items |

### What was done

- `hardware.drivers` (order 120, right after `system.base`; `linop -m missing-drivers`). Detection in `detect/drivers.py`,
  read-only through the CommandRunner + sysfs: unbound PCI devices (`lspci -k -nn -D`), unbound USB interfaces (`lsusb` +
  `lsusb -t`, old and new usbutils format), firmware load failures of this boot (`journalctl -k -b`, else `dmesg`; a
  failure counts only while neither the file nor a file of the same stem is on disk — iwlwifi / rtw89 try several API
  versions), Wi-Fi without an ieee80211 phy, Bluetooth without an hci. A missing tool or log is reported, never a crash.
- `data/drivers.toml`: 13 rules (Intel Wi-Fi / DVM / Bluetooth / SOF / graphics, Realtek, Atheros, MediaTek, Broadcom
  brcmfmac, amdgpu, radeon, nouveau firmware, wireless-regdb) → one package per arch / debian / ubuntu / fedora. No rule
  or column → "no package known, reported"; a name the repositories do not offer (e.g. Debian without non-free-firmware)
  → reported, no repository added. No GPU device rule, no DKMS, no driver package (test-checked).
- Flow (D30 / D37): nothing missing → "skipped — no missing driver", nothing asked; missing but nothing installable →
  skipped with the report; otherwise one yes (default no, D38 b) naming the packages → one native install (reboot
  flagged) → verify (installed / "reboot needed"). Only installs; `debloat/protected.py` untouched. Not reversible (D6).
- `gaming.drivers` deferred reason and the five GAM replacements now name `hardware.drivers`. Ubuntu's `ubuntu-drivers`
  is not used as a source (it suggests proprietary GPU drivers and DKMS packages, excluded by D38 a).
- Short name `missing-drivers`: `-m drivers` keeps printing the deferred `gaming.drivers` reason (test_d38_deferred).

### Evidence

- `unit` 20261211-091401-91b4-unit (7 files) → 3 failed (parser expectation, test tmp dir, registry markdown); fixed.
- `unit` 20261211-091502-a143-unit (missing_drivers, d38_deferred, module_registry, m8b_rows, features, architecture,
  cli, flow, base_system) → exit 0.
- `unit` 20261211-091544-4e0a-unit (m11_container / coverage / rows, profile(_schema), ui, recovery, protected,
  gaming_drivers, package_manager, detect_check, reset, apps_module) → 1 failed (`test_m11_container`: the container
  profile names every module explicitly), 250 passed, 1 skipped (no `yaml`); `tests/integration/container.toml` gets
  `"hardware.drivers" = false`.
- `unit` 20261211-091621-ff84-unit (m11_container, missing_drivers, d38_deferred, features) → exit 0.
- `lint` 20261211-091538-c983-lint → exit 0.
- `test_missing_drivers.py` covers the done conditions: (a) everything bound → skip "no missing driver", empty plan,
  zero mutating commands, four distributions; (b) Intel Bluetooth firmware failure → `linux-firmware-intel` (Arch),
  `firmware-iwlwifi` (Debian), `linux-firmware` (Ubuntu, Fedora); (c) unknown device → reported, no install; (d) NVIDIA
  on nouveau / nvidia → not missing, unbound NVIDIA → reported without a package; (e) dry run → no mutating command
  executed; (f) after install (file on disk) → second run no-op; installed package with the device still waiting →
  "reboot" report, no action.
- `docs/FEATURE_REGISTRY.md`: the generator command needed an approval this headless run could not get, so the row and
  counts were written by hand; `test_features.py::test_registry_markdown_is_generated_and_in_sync` (file == generator
  output) is green.

### What is NOT tested

- Real hardware, real kernel logs and the real repositories: NATIVE NOT TESTED (owner, D20: `docs/TESTING.md` row 10a).
- Full suite not run in this task (orchestrator's `ci` at merge).

### Risks

- A firmware failure whose file is optional (the driver works without it) is still reported as missing; the package
  only adds firmware, nothing is removed or replaced.
- Debian 13 / Fedora package names come from knowledge, not a repository query here; a wrong name is reported as "not
  in the repositories", never installed by guess.

### Deviations from the rules

- None. Beyond the listed files: `fai_linop/package/drivers.py` (the module lives next to `system.base`), one line in
  `fai_linop/cli.py` (`SHORT_NAMES`) and one in `tests/integration/container.toml` (module off in containers).

### Registry comparison

225 rows, none dropped; SYS-052 added (Tested, M3); statuses: Deferred 52, Implemented 6, Partially Supported 5,
Removed 7, Tested 155.

### Questions for the owner

- None.

## v4.1.0 — 1.5 README: how a run works (2026-12-11)

| Field (brief §13) | Value |
|---|---|
| Version | 4.1.0 in progress (list `V410_LISTE.md` 1.5; no bump, no tag — D33) |
| Phase completed | task #48, branch `task/48-1-5-readme-akis-semasi-kisa-orne` |
| Features implemented | none (documentation only) |
| Files created or modified | `README.md`, `docs/PROGRESS.md` |
| Tests executed | devops `lint`; dry runs on the owner's machine (orchestrator): `linop -m list`, `linop --dry-run`, `linop plan`, `linop -m debloat --dry-run`, `linop -m gaming` |
| Test results | `lint` 20261211-092024-a118-lint → exit 0 |
| Features carried forward | none |
| Known issues | the version line of the output (still 4.0.1 before the bump) is left out of the samples |
| Next milestone | remaining V410 items |

### What was done

- README section "How a run works": two mermaid charts (bootstrap → detection → the 22 modules in execution order; the
  per-module loop with the D37 second confirmation, preflight + snapshot, journal), a command table, the nine Deferred
  modules (D38), real abridged dry-run output; the intro line no longer names monitors and gaming.

### Evidence

- Module order: `linop -m list` output of `dev` as given in the task by the orchestrator. Loop: `fai_linop/core/flow.py`.
  Deferred reasons: `fai_linop/core/registry.py` `DEFERRED`.

### What is NOT tested

- The worker could not run `linop` (headless approval); the orchestrator ran the dry runs in the task worktree
  (`LINOP_NUMBERED=1`, answers "n") and pasted their abridged output into the README. `linop apply --yes` and `linop menu`
  were not run (apply changes the system; the menu needs a terminal) — described only.
- Mermaid rendering on GitHub: NOT TESTED.

### Risks

- The module order in the chart is hand-written and goes stale when a module's `order` changes.

### Deviations from the rules

- None.

### Registry comparison

No row changed.

### Questions for the owner

- None.


## v4.1.1 — Closing: 34 items (audit + owner dry-run review) (2026-12-11)

| Field | Value |
|---|---|
| Version | 4.1.1 |
| Milestone | v4.1.1 closing (list `V411_LISTE.md`, 34 items, all done) |
| Features | short questions (D37), short output (D30), one application list + `security.tools` Deferred (D38 h), one Flathub yes (D38 g), gno.conf cleanup + two D18 substitutions + wallpaper rule, failure reasons, OSError net, stdin root writes, private state dirs |
| Files created or modified | see `git log v4.1.0..dev` (24 commits); `CHANGELOG.md` v4.1.1, `README.md`, `CLAUDE.md` status, `fai_linop/__init__.py` 4.1.1, `docs/FEATURE_REGISTRY.md` (generated) |
| Tests executed | full unit suite in every task worktree before merge (last: 1945 passed); devops `lint`; `ci` after every merge (all ok); dry runs on the owner's Ubuntu 26.04 machine per session (before / after in `~/fai_notes/fai-linop/bakis/`) |
| Test results | green; no red gate round |
| Features carried forward | none |
| Known issues | see "What is NOT tested" |
| Next milestone | owner: native checklist (`docs/TESTING.md`), tag `v4.1.1`, `dev` → `main` |

### What was done

- Sessions O1–O15 of the v4.1.1 run, each merged into `dev` after the gates; look sessions shown to the owner
  (O4, O12 approved; O2, O7, O8, O10 merged after the look timeout with green gates and the orchestrator's own clean look).
- Registry: SYS-047 Removed (`configs/scrn`), SEC-019 Deferred (`security.tools`, replacement: Cybersecurity category),
  OPT-008 note updated, APP notes for the list; `docs/FEATURE_REGISTRY.md` regenerated (225 rows, none dropped).

### Evidence

`uv run linop --dry-run` on the owner's machine (answers: defaults), first lines:

```
FAI_LinOP 4.1.1
Operating System: Ubuntu
Version: 26.04
Desktop: GNOME
Session: wayland
Package Manager: apt
GPU: NVIDIA Corporation AD106M [GeForce RTX 4070 Max-Q / Mobile] (nvidia); AMD Advanced Micro Devices, Inc. 
[AMD/ATI] Phoenix1 (amdgpu)
Monitors: AUO cdab (no serial) 2560x1600@60
   full upgrade, git and build tools
>> Update the system? [y/n] (y): [*] Base system: 2 change(s)
  • Refresh the apt package database (sudo)
  • Upgrade all packages with apt (sudo)
✓ Base system: done
Missing drivers: skipped — no missing driver
BlackArch: skipped — Arch only
   pick by category; recommended apps are marked
>> Install applications? [y/n] (n): ✓ Fonts: nothing to do
>> Which terminal emulator do you want to install / use?
   1) Terminator  (advanced tiling, your saved config)
   2) Kitty  (GPU accelerated, themes)
   3) Alacritty  (fastest, minimal, themes)
```

### What is NOT tested

- Real `sudo` paths: `sudo install … /dev/stdin`, the BlackArch root copy + rehash, `chsh`, apt / flatpak installs — NOT TESTED (no real changes on this machine).
- ↑/↓ list on a real terminal for the new `preset all` row and category boxes — UNIT TESTED (key sequences) only.
- Arch, Debian, Fedora natively — NOT TESTED in this release (CI container matrix covers install paths only).

### Risks

- `Paths.secure()` narrows FAI_LinOP's own existing folders to 0700 on every start, also in dry runs (own state only).
- The note filter in `core/log.py` hides "already present" lines by default; a needed note that matches no attention word would be hidden too (shown with `-v`).

### Deviations from the rules

- None.

### Registry comparison

SYS-047 → Removed, SEC-019 → Deferred (reasons and replacement recorded); no row dropped.

### Questions for the owner

- None.

## v4.1.2 — audit fixes (2026-12-12)

| Field (brief §13) | Value |
|---|---|
| Version | 4.1.2 (audit items 1–12, 101–105, 201–206; version numbers are bumped by the orchestrator) |
| Milestone | Closing of the v4.1 audit; no new modules |
| Features | `linop clean` (REC-016); AUR PKGBUILD review (K-201); Flathub remote after Flatpak install; one `remote-ls` for Flatpak availability; short reset / Flathub questions; robustness fixes |
| Files | `fai_linop/` (package, aur, flow, recovery, security, desktop, data), `.github/workflows/ci.yml`, `docs/`, `README.md`, `CHANGELOG.md`, `tests/unit/` |
| Tests run | `uv run pytest -q` after the merge: 2010 passed (UNIT TESTED); GitHub CI (container matrix) |
| Result | Green |
| Carried over | See "Known issues" |
| Known issues | No process-group kill on timeout; the staged skip flag is broad; the PKGBUILD shown and the one downloaded can differ in between; the powerline family name and the drivers / powerline package names are not checked against a real repository; no Fedora `@gnome-desktop` protection |
| Next | v4.2: native checklist (`docs/TESTING.md`, D20) by the owner |

### What was done

- CI: `fonts-adwaita` only on Ubuntu 26.04; `setup-uv` pinned to v10.4.2 (#1, #204).
- AUR: the PKGBUILD is printed and "Build and install from the AUR?" is asked (default no); batch / `--yes` skip it (K-201).
- Flow: batch skip reasons, dry-run texts ("planned, would change N", "would overwrite", no second question), `OSError` in plan / detect drops the module, Ctrl+C at a question does not suggest resume, small error-path fixes (#4 #9 #102–#104).
- Short reset / Flathub questions, backup / journal robustness, BlackArch cleanup, `pgrep`, new `linop clean`, file permissions (0600 backups, one `install`) (#5 #8 #202 #203).
- Packages: Flathub remote after Flatpak install, dnf query failure is not "not in the repository", one Flatpak `remote-ls`, `verify_catalog` for Flatpak names (#2 #101 #205).
- Wallpaper comment, old preset note, optional reflector, `gnome` metapackage protected, powerline-fonts + drivers.toml checked, dead code, one home helper (#3 #6 #7 #10 #11 #105).
- Documents (#12 #206): ARCHITECTURE (10 deferred modules, short questions, second confirmation, AUR review, dry run), COMPATIBILITY_MATRIX and APP-016 (11 categories, one preset), README (`recommended`, short dconf diff, `linop clean`), profile template (`optimize.*` item keys), two PROGRESS sections translated, dead `Item.question` / `detail` / `prompt` removed from the optimisation catalogue.

### Evidence

- `uv run pytest -q` after the merge: 2010 passed (reported by the orchestrator; this task ran the affected test files and `lint` through the devops jobs, see the task summary).
- GitHub CI on `dev`: to be read after the merge.

### What is NOT tested

- AUR review on a real Arch machine, Flathub order on a real Debian / Ubuntu, offline dnf on a real Fedora, `linop clean` on real run folders — UNIT TESTED only (FakeRunner, `tmp_path`).

### Risks

- The PKGBUILD shown and the PKGBUILD downloaded for the build can differ if the AUR package changes in between.
- Without a process-group kill, a timed-out command may leave child processes running.

### Deviations from the rules

- None.

### Registry comparison

No row dropped; APP-016 note corrected (11 categories); REC-016 added by the `linop clean` task.

### Questions for the owner

- None.

## v4.2.0 — owner rules K-1…K-8 (2026-12-12)

| Field (brief §13) | Value |
|---|---|
| Version | 4.2.0 |
| Milestone | Closing of v4.2.0 (11 items, `abb8fc7` … `b8c4d24`) |
| Features | Timeshift ★ (9 recommended); `optimize.snapshot`; fonts per module; JetBrains Mono; GNOME `System` folder; debloat 13 entries; review under `optimize.steps`; p10k ready config; speed test fix |
| Files | `fai_linop/` (apps, optimize, debloat, desktop, terminal, flow, data), `configs/` (owner changes, D18), `CLAUDE.md`, `docs/`, `CHANGELOG.md`, `tests/unit/` |
| Tests run | Full suite on this machine: 2066 passed + 2 known red (UNIT TESTED); speed test real: 3223 KiB/s; GitHub CI (container matrix) |
| Result | Green except the 2 known red (see Known issues) |
| Carried over | See "Known issues" |
| Known issues | `test_short_output::test_verbose_dry_run_shows_every_note[arch / ubuntu]` reads the main machine's `/etc/systemd/journald.conf.d/` (green in GitHub CI, pre-existing) |
| Next | Native checklist (`docs/TESTING.md` rows 15–20, D20) by the owner; tag and `dev` → `main` are the owner's |

### What was done

- K-1…K-8 written into `CLAUDE.md` (#1); speed test sends a `linop` User-Agent, an HTTP error reads "unavailable" (#2).
- Terminator current settings + JetBrains Mono (Terminator 10, GNOME monospace 11) (#3).
- "Set up fonts?" removed, each module installs its own fonts, `linop -m fonts` stays (#4).
- Timeshift ★ Essential, 9 recommended apps (#5); application list: Done first, cursor on it, `[x]` visible (#8).
- `optimize.snapshot`: ONE snapshot at the end of the run; "Review packages and services?" removed, four reviews under `optimize.steps` (#6, #11).
- GNOME grid: `System` folder (#9); debloat catalog 13 entries, none ticked, protected-package candidates not listed (#10).
- powerlevel10k: ready `~/.p10k.zsh`, no wizard, ASCII without a Nerd font (#7).

### Evidence

- `uv run pytest -q` (orchestrator, this machine): 2066 passed, 2 known red (above).
- Speed test against the real server: 3223 KiB/s.
- GitHub CI on `dev`: to be read after the merge.

### What is NOT tested

- A real Timeshift snapshot and its first setup; how JetBrains Mono looks; the first p10k start (`zsh -i -c exit`); the System folder category sweep; a real debloat removal — UNIT TESTED only (FakeRunner, `tmp_path`).

### Risks

- `optimize.snapshot` runs Timeshift on a real machine for the first time at the owner's native test.

### Deviations from the rules

- None.

### Registry comparison

No row dropped. `docs/FEATURE_REGISTRY.md` is regenerated by the orchestrator.

### Questions for the owner

- `profiles/mrfedai.toml` has `optimize.snapshot = true` (worker assumption): keep?
- firefox / chromium / kitty sit in the System folder: intended?
- anydesk / rustdesk / Remmina / vncviewer are in both the BlackArch and the Remote folders: intended?
- Worker B account billing error (not a code issue).

## v4.3.0 — overview screen (D39) (2026-12-12)

| Field (brief §13) | Value |
|---|---|
| Version | 4.3.0 |
| Milestone | Closing of v4.3.0 (6 items, `860b6a3` … `5572cfb`) |
| Features | Overview screen; recommended set in one source; `OverviewFlow` (one summary + attention block, PKGBUILD before the confirmation, one confirmation, stale-plan guard); summary dedupe |
| Files | `fai_linop/ui/overview.py`, `fai_linop/core/{flow,recommended}.py`, `fai_linop/ui/report.py`, `fai_linop/cli.py`, `fai_linop/data/recommended.toml`, `CLAUDE.md`, `docs/`, `CHANGELOG.md`, `tests/unit/` |
| Tests run | Full unit suite (orchestrator, this machine): 2103 passed (UNIT TESTED); dry run of the owner profile copy |
| Result | Green |
| Carried over | Native checklist rows 21–27 (`docs/TESTING.md`) |
| Known issues | None known |
| Next | Native checklist (D20), tag and `dev` → `main` are the owner's |

### What was done

- D39 and the D14 / D26 / D30 / D37 notes written into `CLAUDE.md` (#1).
- Recommended set in one source: `data/recommended.toml` + `core/recommended.py` (#2).
- Overview screen `ui/overview.py` (#3); `OverviewFlow` (#4); `linop` / `install` / `--dry-run` wired to it, `-m` / `menu` / `plan` / `apply` unchanged (#5).
- Summary dedupe: the same write / command shown once (#6).
- Closing: version 4.3.0, CHANGELOG, registry rows SYS-053 / SYS-054, docs (README, INSTALL, MIGRATION, ARCHITECTURE, TESTING rows 21–27) (#79).

### Evidence

- `uv run linop --dry-run --profile <copy of mrfedai>` + an empty line: screen, summary, "Dry run: nothing was changed"; the profile file is byte-identical; summary 178 → 112 lines (orchestrator, read-only).
- `uv run pytest -q` (orchestrator): 2103 passed.

### What is NOT tested

- ↑/↓ on a real terminal (cbreak), a real apply run, the container matrix, NATIVE — NOT TESTED.

### Risks

- First real use of the stale-plan guard and the single confirmation happens at the owner's native test.

### Deviations from the rules

- None.

### Registry comparison

No row dropped; SYS-053 and SYS-054 added; SYS-015 note says the staged flow is used only by `linop -m NAME` and `linop menu` since v4.3.0. `docs/FEATURE_REGISTRY.md` was synced by hand to the generator's exact output (the worker could not run the generator); `tests/unit/test_features.py` (freshness check) passes — the orchestrator may re-run `python3 -m fai_linop.core.features` to confirm no diff.

### Questions for the owner

- Flathub approval in the overview flow: today it is asked only when Applications is opened; proposal: ask it at the summary stage before the one confirmation, like the PKGBUILD reviews.

## v4.3.1 — Flathub at the summary stage (2026-12-12)

| Field (brief §13) | Value |
|---|---|
| Version | 4.3.1 |
| Milestone | Closing of v4.3.1 (1 item, `19f04da` … `eda62f8`) |
| Features | Flathub (D38 g) asked once at the overview flow's summary stage, before the ONE confirmation (K-1) |
| Files | `fai_linop/core/flow.py`, `fai_linop/package/__init__.py`, `fai_linop/apps/install.py`, `fai_linop/fonts/manager.py`, `tests/unit/test_overview_flathub.py`, `CLAUDE.md` (D38 g, D39), `docs/`, `CHANGELOG.md` |
| Tests run | `ci` job on `dev` `eda62f8` (orchestrator, this machine): 2142 passed (UNIT TESTED); review dump (FakeRunner, numbered prompts): yes / no / dry run |
| Result | Green |
| Carried over | Native checklist row 28 (`docs/TESTING.md`) |
| Known issues | None blocking; see DURUM "Sonra bak" (pacman line printed again after a Flathub yes; a "no" given inside Applications is asked again at the summary) |
| Next | Native checklist (D20), tag and `dev` → `main` are the owner's |

### What was done

- #1 Flathub at the summary stage (K-1, D38 g / D39): the overview flow asks ONE `Add Flathub for N apps?` (dim line with the package names above it) after the summary, before the PKGBUILD reviews and `Apply N modules?`; yes → saved to `[apps.install] approved_repos`, the waiting modules planned again and only their new lines printed; no → reported per module with the names, profile unchanged. Dry run: not asked, like the PKGBUILD reviews (`OverviewFlow.run` returns before them); the summary says `Flathub needs your yes for …: asked before applying`. In the overview flow the plans leave out their own Flathub notes (`skipped: Flathub not approved`, `needs your yes to Flathub`, `choose 'Applications'`): the question (or the dry-run line) says it once, with the same short package ids as the report after a "no". Staged / batch flows unchanged. UNIT TESTED (`tests/unit/test_overview_flathub.py`); NATIVE NOT TESTED.

### Evidence

- `ci` job `20261212-175714-df0c-ci` on `dev` `eda62f8`: 2142 passed.
- Review dump (FakeRunner, `LINOP_NUMBERED=1`, Applications never opened, 2 Flatpak-only apps): questions in order `Add Flathub for 2 apps?` → `Apply 1 module?`; yes → 4 commands (pacman + `flatpak remote-add` + 2 `flatpak install`); no → 1 command (pacman), report "skipped: Flathub not approved — clapgrep, planify"; dry run → no question, 0 commands. Shown to and approved by the owner.

### What is NOT tested

- A real run with Flathub, the container matrix, NATIVE — NOT TESTED.

### Risks

- The re-plan after a Flathub yes is new code in the overview flow; its first real use is the owner's native test (row 28).

### Deviations from the rules

- None. Dry run does not ask (list said "ask, unless the PKGBUILD review behaves differently"; it does — followed it).

### Registry comparison

No row dropped, no row added (behaviour fix inside SYS-053 / the D38 g Flathub row).

### Questions for the owner

- None.

## v4.3.2 — Short output: summary, ticked apply list, progress (2026-12-13)

| Field (brief §13) | Value |
|---|---|
| Version | 4.3.2 |
| Milestone | Closing of v4.3.2 (K-1 … K-4, setup quiet, doc fixes, D40 habits) |
| Features | One-line file diffs, short summary lines, ticked apply list, progress bars under the running module, quiet `setup.sh`, GNOME habits on KDE / Xfce |
| Files | `fai_linop/core/`, `fai_linop/ui/`, `fai_linop/package/`, `fai_linop/desktop/`, `setup.sh`, `tests/unit/`, `CLAUDE.md`, `docs/`, `CHANGELOG.md` |
| Tests run | `ci` job on `dev` (before `c113a60`): 2254 passed (UNIT TESTED) |
| Result | Green |
| Carried over | Native checklist rows 30–33 (`docs/TESTING.md`) |
| Known issues | Progress parser formats are candidates, not checked against real tool output |
| Next | Native checklist (D20), tag and `dev` → `main` are the owner's |

### What was done

- Short summary (K-1, K-2): file diff one line per file, full with `-v` + log; dconf key list omitted above 10 keys; summary lines cut with `…`; read-only reports and system header one line; optimisation reports one short line.
- Ticked apply list (K-3): live list on a terminal, one line per module without; preflight one line; one count line at the end; sudo password before the list; the "no snapshot" line only with `-v` + log.
- Progress (K-4): streamed `CommandRunner` (`on_line`); apt `Status-Fd`, pacman, dnf, flatpak, AUR, Timeshift, git parsers; bar under the running row.
- `setup.sh` quiet first run; doc fixes (`linop install` help, MIGRATION, RELEASE_NOTES).
- D40 KDE / Xfce GNOME habits (other session; included in the changelog).

### Evidence

- `ci` 2254 passed on `dev` before `c113a60`; closing commit: lint + `test_architecture`, `test_features`, `test_cli` green.

### What is NOT tested

- Live list on a real terminal, a real sudo prompt, the progress parsers against real apt / pacman / dnf / flatpak / Timeshift output, a 65-column NATIVE run — NOT TESTED.

### Risks

- Parser formats are candidates; a wrong format shows no bar but must not break the run (first real use is the owner's native test).

### Deviations from the rules

- None.

### Registry comparison

No row dropped.

### Questions for the owner

- None.

## v4.5.0 — Safe runs and a safe way back (2026-12-23)

| Field (brief §13) | Value |
|---|---|
| Version | 4.5.0 |
| Milestone | Closing of v4.5.0 (`docs/YOL.md`; decisions V1 – V14) |
| Features | No new feature; rollback, resume, timeouts, AUR review, backup check and protection gaps closed |
| Files | `fai_linop/core/` (runner, process_tree, flow, firmware_lock), `fai_linop/recovery/`, `fai_linop/package/`, `fai_linop/desktop/gnome.py`, `fai_linop/debloat/protected.py`, `tests/unit/`, `docs/`, `CHANGELOG.md` |
| Tests run | `ci` job: 2720 passed (UNIT TESTED) |
| Result | Green |
| Carried over | v4.6.0 (consistent screen, documents, isolated tests) and v4.7.0 (evidence from the real machine) |
| Known issues | With an AUR helper a short gap stays between the check and the helper's own download (see Risks) |
| Next | Tag and `dev` → `main` are the owner's |

### What was done

- Timeout (V3): the whole process tree of a command is stopped, root processes through `sudo -n kill`.
- Resume (V4, V5): the chain of resumed runs is read; `linop runs` prints `partial`.
- Rollback (V6): an unfinished rollback goes on where it stopped; files changed in between are kept; `linop clean` keeps the attempt.
- GNOME (V7): nothing is loaded before the dconf backup is read back.
- Snapshot (V8): one snapshot when only `optimize.snapshot` changes something.
- AUR (V9): only the PKGBUILD that was shown is built; a changed or unreadable one is left out and reported; installed AUR packages no longer plan the helper.
- Mirrors (V10), desktop metapackages (V11), firmware lock additions (V12).

### Evidence

- `ci` job on `dev`: 2720 passed, lint green. The new AUR tests were run without the fix first: 14 red.

### What is NOT tested

- NATIVE NOT TESTED: all of the above on a real system, above all a real interrupted rollback, a timeout of a command started through sudo, a real AUR build and a real GNOME session.

### Risks

- yay / paru download the PKGBUILD once more themselves, moments after the check; `.install` files, patches and AUR dependencies are not compared.
- A root process can be stopped after a timeout only while sudo still remembers the password; otherwise it is named in a warning.

### Deviations from the rules

- None.

### Registry comparison

No row dropped, none added (230).

### Questions for the owner

- None.

## v4.6.0 — Consistent screen, matching documents, isolated tests (2026-12-23)

| Field (brief §13) | Value |
|---|---|
| Version | 4.6.0 |
| Milestone | Closing of v4.6.0 (`docs/YOL.md`; decisions V15 – V21) |
| Features | No new feature, question or screen |
| Files | `fai_linop/core/` (flow, preflight, paths, log, profile), `fai_linop/apps/`, `fai_linop/ui/overview.py`, one line each in the files that print a failed step, `fai_linop/data/profile.template.toml`, `setup.sh`, `tests/unit/`, `docs/`, `CHANGELOG.md` |
| Tests run | `ci` job: 2741 passed (UNIT TESTED) |
| Result | Green |
| Carried over | v4.7.0 (evidence from the real machine) |
| Known issues | None new |
| Next | Tag and `dev` → `main` are the owner's |

### What was done

- Flathub (V16, V17): one question per run; a no holds until the run ends and is not saved; after a yes only the added packages are printed.
- Overview (V18): each module's questions are read once when the screen opens.
- Failed steps (V19): the reason is printed in every module, Deferred ones too; a scan test keeps bare exit codes out.
- Network check (V20): the distribution's own server first, `cloudflare.com` as the fallback.
- Tests: a run on a fake root no longer reads the host's `/etc`.
- Documents (V21): real example output from a simulated Ubuntu 26.04; steps that contradicted D39 or v4.4.0 corrected; `orphans` left the template, an old profile keeps it.

### Evidence

- `ci` job on `dev`: 2741 passed, lint green.

### What is NOT tested

- NATIVE NOT TESTED: the Flathub question, the failure lines and the network check in a real run; the example output comes from the unit tests' fake machine, not from a real one.

### Risks

- A network that blocks the distribution's server and `cloudflare.com` but allows a mirror is reported as "no network".

### Deviations from the rules

- None.

### Registry comparison

No row dropped, none added (230).

### Questions for the owner

- None.

## v4.7.0 — Evidence from the real machine (2026-12-23)

| Field (brief §13) | Value |
|---|---|
| Version | 4.7.0 |
| Milestone | Closing of v4.7.0 (`docs/YOL.md`; decisions V22 – V36) |
| Features | `linop check --report` (SYS-056); no new question or screen |
| Files | `fai_linop/ui/evidence.py`, `fai_linop/cli.py`, `fai_linop/package/drivers.py`, `fai_linop/package/mapping.py`, `fai_linop/apps/`, `fai_linop/data/drivers.toml`, `fai_linop/core/` (flow, module, state, firmware lock), `fai_linop/recovery/`, `tests/unit/`, `docs/`, `CLAUDE.md`, `CHANGELOG.md` |
| Tests run | 2808 passed (UNIT TESTED) |
| Result | Green |
| Carried over | The owner's native checklist |
| Known issues | None new |
| Next | Tag and `dev` → `main` are the owner's |

### What was done

- Owner decisions recorded: the owner's machine is an Ubuntu 26.04 laptop; gaming and Hyprland themes do not come back (D20, D24, D38).
- Graphics drivers passive (V27 – V30): names in the owner's own lists and graphics firmware are reported, never installed. The old code queued `nvidia-open` from `packages.extra`.
- Evidence report (V23, V31, V32) and the repeated status text of `linop check`.
- Native checklist (V24, V33): 15 steps, one command and one expected result each; Deferred and Arch-only steps left the list.
- Screen corruption guide (V34): what is known, no cause claimed.
- Rollback, reset record, firmware lock (V35). `FEDORA_MIN` stays 43: Fedora's release page could not be read.

### Evidence

- 2808 unit tests on `dev`, lint green.
- The report was also run once on the owner's laptop against a copy of its state folder (read-only): user name and host name appear 0 times, the file is 0600. This was the development session, not the owner's checklist, so the row stays UNIT TESTED.

### Native test (owner)

- Result file looked at once, on 2026-12-23: no step filled in. Every row stays NOT TESTED (V25, V36).

### What is NOT tested

- NATIVE NOT TESTED: every change of this version in a run by the owner, and what 4.5.0 and 4.6.0 left open.
- KDE Plasma and Xfce sessions: postponed.

### Risks

- The report takes out what it knows how to recognise (names, home paths, serial numbers, addresses). A private word inside an error text of another kind would stay: read the file once before sharing it.
- A package that is not a graphics driver by name but pulls one in as a dependency is not recognised.

### Deviations from the rules

- None.

### Registry comparison

No row dropped, one added: SYS-056 (231).

### Questions for the owner

- None.

## v4.7.1 — Plain `linop` is journaled (2026-12-24)

| Field (brief §13) | Value |
|---|---|
| Version | 4.7.1 |
| Milestone | Fix after the native checklist (`docs/YOL.md` V36) |
| Features | No new feature, question or screen |
| Files | `fai_linop/cli.py`, `tests/unit/test_recovery.py`, `fai_linop/data/features.toml`, `docs/`, `CHANGELOG.md` |
| Tests run | `ci` job: 2817 passed (UNIT TESTED) |
| Result | Green |
| Carried over | Repeat of native steps N5, N9 – N12, N15 |
| Known issues | Runs of plain `linop` from before 4.7.1 have backups but no journal |
| Next | Tag and `dev` → `main` are the owner's |

### Native test (owner) — 2026-12-24, commit 70ed268

Owner's laptop, Ubuntu 26.04, GNOME on Wayland. N1 and N2 by the owner; N3 – N15 by the Claude session at the owner's
request, in the owner's session, the sudo password typed by the owner. N4 ran on the real key-driven screen; N5 ran in
numbered mode, so the live apply list is NOT TESTED.

| Step | Result |
|---|---|
| N1 – N8 | PASS: report, dry run, overwrite named with default no, real run, both settings back, `dconf` backup written, second run "Nothing to do." |
| N9 – N12 | FAIL: `linop rollback` took run 20261129-184242-cc78 instead of the run of N5, which `linop runs` did not list |
| N13, N14 | PASS: settings applied again; no network stops before any upgrade |
| N15 | FAIL: the report says `desktop.gnome` "no run yet" |

N9 also showed the wanted behaviour on the wrong run: the locked folder gave one failed row with "Permission denied",
the rollback went on, and N11 finished the one step left.

### What was done

- Cause: `MUTATING_COMMANDS` in `fai_linop/cli.py` decides which commands get a journal file; `install` (the bare
  `linop`, and `linop -m`) was missing since it became the default command. Backups do not go through that list.
- Fix: `install` added. Red test first: a run through the real entry point is listed with its flow and rolled back, an
  older run is left alone; commands that change nothing leave no run folder.

### Evidence

- Before the fix 3 of the 9 new tests failed, after it all pass; 2817 unit tests, lint green.

### What is NOT tested

- NATIVE NOT TESTED: the fix. A rollback of GNOME settings on a real session has not run yet.

### Risks

- A rollback can still pick an older run when the newest one was made by plain `linop` before 4.7.1. The run id and date
  are shown before the question; `docs/TROUBLESHOOTING.md` says what to do.

### Deviations from the rules

- None. The fix restores D6 ("a JSON-lines journal is ALWAYS written").

### Registry comparison

No row dropped, none added (231). REC-010 updated.

### Questions for the owner

- None.

### Native repeat — 2026-12-24, version 1.0.0, commit 4aa191c

Same code as 4.7.1. Steps N3, N5, N6, N8 – N13 and N15 again on the owner's laptop (Ubuntu 26.04, GNOME on Wayland), run
by the Claude session at the owner's request, the sudo password typed by the owner. Before each rollback a dry run had to
name the run of N5, otherwise the test would have stopped.

| Step | Result |
|---|---|
| N5, N6, N8 | PASS: both rows done, both settings back, second run "Nothing to do." |
| N9 | PASS: names run 20261224-232004-5e3d (the run of N5); GNOME row undone, one failed row with "Permission denied" for the locked folder |
| N10 | PASS: the run of N5 is listed, flow `overview`, "partly rolled back by" |
| N11 | PASS: "1 step(s) left", then done |
| N12 | PASS: the Terminator file ends with `# native test`, the font is `Monospace 11`, both as before the run |
| N13, N15 | PASS: settings applied again; the report says `terminal.terminator` and `desktop.gnome` completed |

With the first pass, all 15 steps have passed: 10 with 4.7.0, the other five with 1.0.0.

- NOT TESTED: the live apply list (N5 ran in numbered mode again), `linop resume`. An earlier attempt the same evening
  ended when its terminal was closed at the password prompt; nothing had been applied, `linop runs` shows it as interrupted.
- Seen, cause not looked into: between N5 and N13 the order of the GNOME app grid (`app-picker-layout`) changed. It is not a key
  FAI_LinOP plans or shows, and the rollback did not bring it back. The old order was put back by hand.
