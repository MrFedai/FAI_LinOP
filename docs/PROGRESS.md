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

### Questions for the owner

None.
