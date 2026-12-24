# Final audit — FAI_LinOP 4.7.1 (2026-12-24)

The 12 "Before declaring stable" items of brief `docs/SPEC.md` (PHASE 12), looked at again for 4.7.0, with the native result of 2026-12-24 and the 4.7.1 fix (1.0.0 is the same code). Labels per rule 3 / 7:
**PASS** (evidence run), **PARTIAL** (part run, part NOT TESTED), **FAIL**, **NOT TESTED**. The audit of 4.0.0 is kept below
as history.

| # | Item | Result | Evidence |
|---|---|---|---|
| 1 | All required features have registry entries | PASS | `features.toml`: 231 rows; `tests/unit/test_features.py`, `test_m11_rows.py` (no ArCoN or v3.1.0 row dropped) |
| 2 | Planned features are implemented | PARTIAL | Tested 159, Implemented 6, Partially Supported 5 (SYS-016, SYS-019, SYS-030, TRM-008, TRM-016, each with its reason), Deferred 52 (D38: drivers, gaming, Hyprland, monitors, security modules), Removed 9, Planned 0. "Tested" = UNIT TESTED |
| 3 | No known critical bugs | PARTIAL | One found on 2026-12-24 and fixed in 4.7.1 (plain `linop` wrote no journal, so its runs could not be rolled back); the fix is NATIVE TESTED (repeat with 1.0.0, same day). The owner's display corruption has no found cause and no FAI_LinOP change behind it (`docs/TROUBLESHOOTING.md`). Most hardware and desktop behaviour is NOT TESTED, so bugs there cannot be excluded |
| 4 | Safety tests pass | PASS (unit / container level) | protected packages, backups, dotfiles (D8 / D18), one runner for every command, firmware lock (D41), graphics drivers passive (`test_passive_drivers.py`), reset (D19) |
| 5 | Supported distributions are documented | PASS | README, `docs/INSTALL.md`, `docs/COMPATIBILITY_MATRIX.md` |
| 6 | Installation is documented | PASS | `docs/INSTALL.md`; `setup.sh` runs in all five CI containers |
| 7 | Recovery is documented | PASS | `docs/INSTALL.md` "Undo", `docs/TROUBLESHOOTING.md`; unfinished rollback and resume chain UNIT TESTED (v4.5.0, v4.7.0, v4.7.1); on the real system N9 – N12 FAILED with 4.7.0 and PASSED with 1.0.0 (2026-12-24) |
| 8 | Dry run is functional | PASS | `test_flow.py`, `test_cli.py`, `test_overview_flow.py`, `test_evidence.py`; container stage `plan` |
| 9 | Configuration backups work | PASS (unit / container level) | `test_backup.py`, `test_recovery.py`; container stage `rollback`. GNOME settings backup on a real session: written (native N7) and one changed key restored from it by a rollback (native N9, 1.0.0, 2026-12-24) |
| 10 | Feature registry is complete | PASS | `docs/FEATURE_REGISTRY.md` generated from `features.toml` and compared by a test |
| 11 | README is accurate | PASS (reviewed at 4.6.0) | commands: `docs/USAGE.md`, `check --report` added |
| 12 | No placeholder features | PASS | `TODO`, `NotImplementedError`, `FIXME` in `fai_linop/`, `main.py`, `setup.sh`: 0 hits |

**Tests:** 2817 unit tests (FakeRunner, `tmp_path`); GitHub Actions: lint, unit on Python 3.11 / 3.12 / 3.13, and the container
stages on Arch, Debian 13, Ubuntu 24.04, Ubuntu 26.04 and Fedora.

**NOT TESTED:** most native rows (`docs/TESTING.md` 3 was run with 4.7.0: 10 of 15 steps passed; the other five passed with 1.0.0, see `docs/PROGRESS.md`) · KDE Plasma and Xfce sessions
(postponed, owner 2026-12-23) · resume after a real interruption · snapshot tools · debloat on a real system ·
derivatives.

**Verdict:** UNIT TESTED everywhere, INTEGRATION TESTED (container) for the container-safe modules. The 15-step native
checklist has passed on one machine (Ubuntu 26.04, GNOME): that covers two settings, their rollback and the report, not
the whole program.

## History: 4.0.0 (M12, 2026-11-29)

Checklist of brief `docs/SPEC.md` "PHASE 12 — STABLE RELEASE" (line 1150): the 12 "Before declaring stable" items and the 6
"Create" items. Labels per rule 3 / 7: **PASS** (evidence run), **PARTIAL** (part run, part NOT TESTED), **FAIL**,
**NOT TESTED**. Nothing is upgraded: a UNIT TESTED area is not claimed as tested on hardware, desktop or any distribution.

**All counts and results below are the state at 4.0.0 (2026-11-29).**

CI evidence: GitHub Actions run **46255446750** (commit 0f2dd73): lint success; unit 3.11 / 3.12 / 3.13 failed on one
host-dependent `--check` test (fixed in f991dc0); containers: every stage green on Arch, Debian 13, Ubuntu 24.04, Ubuntu 26.04,
Fedora; `verify_catalog` green on Arch, red elsewhere (mapping fixed in ed4c97e). Run **46262262007** (commit 22d86ae, after the
fixes): conclusion success, all 9 jobs success (`gh run view 46262262007 --json conclusion,jobs`) - lint; unit 3.11 / 3.12 / 3.13;
container arch, debian-13, ubuntu-24.04, ubuntu-26.04, fedora with every stage incl. `verify_catalog` (INTEGRATION TESTED, container).

### A. Before declaring stable

| # | Brief item | Result | Evidence |
|---|---|---|---|
| 1 | All required features have registry entries | PASS | `fai_linop/data/features.toml`: 224 rows; `tests/unit/test_features.py` (validator, pinned M0 ids in `tests/data/feature_ids_m0.txt`, Markdown in sync), `tests/unit/test_m11_rows.py::test_every_arcon_and_v3_feature_is_still_referenced` (ArCoN F01–F33, v3.1.0 F01–F36 / F22b / N1–N5) |
| 2 | All planned mandatory features are implemented | PARTIAL | Registry: Tested 204, Implemented 6, Partially Supported 5 (SYS-016, SYS-019, SYS-030, TRM-008, TRM-016, each with a reason in the row), Removed 7, Deferred 2 (DSK-005, SYS-047, each with reason + replacement), Planned 0. Implemented / Tested = UNIT TESTED; hardware / desktop behaviour NOT TESTED (item 3) |
| 3 | No known critical bugs remain | PARTIAL | No open critical bug is recorded in `docs/PROGRESS.md` (M1–M11 "Known issues"). Catalog findings from run 46255446750 were fixed (ed4c97e) and were verified against the real repositories by run 46262262007 (`verify_catalog` green on all five images). The item stays PARTIAL only because of the native NOT TESTED areas below. GPU / NVIDIA, monitors, desktops, gaming: NOT TESTED outside the owner's machine (D20), so bugs there cannot be excluded |
| 4 | Safety tests pass | PASS (unit / container level) | `tests/unit/test_package_safety.py`, `test_debloat.py` (protected set), `test_reset.py` (D19), `test_backup.py` (sha256, no overwrite of first copy), `test_dotfiles.py` + `tests/golden/` (D8 / D18), `test_runner.py` + `test_architecture.py` (subprocess only in `core/runner.py`, no shell strings), `test_m11_coverage.py` (no unit test imports `subprocess` or sets `LINOP_REAL_RUN`); container stages `rollback` and `reset` dry run, run 46255446750. Security services (firewall, sysctl, sshd, USBGuard): UNIT TESTED only |
| 5 | Supported distributions are documented | PASS | README, `docs/INSTALL.md`, `docs/RELEASE_NOTES.md`, `docs/COMPATIBILITY_MATRIX.md` (targets D34j; labels copied from the matrix) |
| 6 | Installation is documented | PASS | `docs/INSTALL.md`, README "Quick start"; `setup.sh` ran in all five containers (stage `bootstrap`, run 46255446750). `setup.sh` on a native machine: NOT TESTED |
| 7 | Recovery is documented | PASS | `docs/INSTALL.md` "Undo", `docs/TROUBLESHOOTING.md`, `docs/MIGRATION.md` (reset), `docs/ARCHITECTURE.md` §5; behaviour: `tests/unit/test_recovery.py`, `test_reset.py`, container `rollback` stage (files + login shell back, packages NOT rolled back, D6). Snapshot restore and resume after a real interruption: NOT TESTED |
| 8 | Dry-run is functional | PASS | `tests/unit/test_flow.py`, `test_cli.py` (`plan`, `--dry-run`: no mutating call, no profile / journal / backup written), `test_runner.py`; container stage `plan` with `profiles/mrfedai.toml` and the container profile, run 46255446750 |
| 9 | Configuration backups work | PASS (unit / container level) | `tests/unit/test_backup.py`, `test_dotfiles.py`, `test_recovery.py`; container stage `rollback` restores the watched files, run 46255446750. Root-owned file backup through sudo and `dconf dump /`: UNIT TESTED (FakeRunner), NOT TESTED natively |
| 10 | Feature registry is complete | PASS | `docs/FEATURE_REGISTRY.md` generated from `features.toml` (D36); statuses at M12: Deferred 2, Implemented 6, Partially Supported 5, Removed 7, Tested 204 (total 224). SYS-050 and SYS-051 moved Planned → Implemented, SYS-047 Planned → Deferred in M12. The generator was not run in this session; the Markdown was matched by hand and is checked by `test_features.py::test_registry_markdown_is_generated_and_in_sync` (orchestrator regenerates at the gate) |
| 11 | README is accurate | PASS (reviewed) | README commands and flags (the full table is in `docs/USAGE.md`) copied from `fai_linop/cli.py` (`build_parser`): `menu`, `plan`, `apply [-y]`, `check`, `dotfiles deploy|diff|capture [NAME ...] [-y]`, `runs`, `rollback [RUN] [-y]`, `resume [RUN] [-y]`, `reset [--confirm WORD]`; global `--dry-run`, `--check`, `-v`, `--profile`, `--version`. No "rebuild in progress" text left |
| 12 | No fake or placeholder features remain | PASS | `grep -rn "TODO\|NotImplementedError\|FIXME" fai_linop/ main.py setup.sh` → **0 hits**; no module registered without `plan()` / `apply()`; Partially Supported rows state what is missing. SYS-047 (screenshots) is Deferred, not faked |

### B. Create

| # | Brief item | Result | Evidence |
|---|---|---|---|
| 13 | CHANGELOG | PASS | `CHANGELOG.md` (`## v4.0.0: FAI_LinOP rebuild (2026-11-29)`, M0–M11 by area) |
| 14 | Release notes | PASS | `docs/RELEASE_NOTES.md` (highlights, breaking changes, labelled distro table, limitations) |
| 15 | Installation guide | PASS | `docs/INSTALL.md` (paths read from `fai_linop/core/state.py`, root refusal from `core/preflight.py`) |
| 16 | Troubleshooting guide | PASS | `docs/TROUBLESHOOTING.md` (messages taken from `fai_linop/`; `grep` of the strings) plus `docs/MIGRATION.md` for the CLI change |
| 17 | Compatibility matrix | PASS (content as labelled) | `docs/COMPATIBILITY_MATRIX.md`, checked by `tests/unit/test_m11_rows.py` (no empty cell, rule-3 labels only). Cells say what ran (container runs 46255446750 / 46262262007, catalog check PASS in the latter) and what is NOT TESTED |
| 18 | Architecture documentation | PASS | `docs/ARCHITECTURE.md` (every path in the tree verified with `ls` in M12; drift fixed: `ui/checklist.py` → `apps/checklist.py`, added `detect/system.py`, `desktop/wallpaper.py`, `display/monitors.py`, `gaming/*`, `security/*`, `optimize/*`, `recovery/*`, `data/shortcuts.toml`, error classes) |

### C. Checks

- **Placeholder scan:** `grep -rn "TODO\|NotImplementedError\|FIXME" fai_linop/` → 0 hits (also 0 in `main.py`, `setup.sh`).
- **Registry status counts** (224 rows): Tested 204 · Implemented 6 (SYS-026, SYS-027, SYS-048, SYS-049, SYS-050, SYS-051) ·
  Partially Supported 5 · Removed 7 (DSK-025, APP-008…APP-013) · Deferred 2 (DSK-005, SYS-047) · Planned 0.
- **Not decided by this audit (owner):** version bump, tag `v4.0.0`, merge `dev` → `main` (D33).

### D. NOT TESTED (explicit)

GPU / NVIDIA paths · monitor detection and mode application · GNOME, Hyprland, KDE, XFCE sessions · gaming · security
services (firewall, sysctl, sshd, OpenSnitch, USBGuard) · snapshot tools · resume after a real interruption · Debloat on a real
system · derivatives · any VM run. The owner's checklist: `docs/TESTING.md` §3 (D20).

### Verdict at 4.0.0

Documentation and registry: complete. Software: UNIT TESTED everywhere, INTEGRATION TESTED (container) for the container-safe
module set on five images. Not "stable" in the NATIVE sense until the owner's checklist is run and recorded.
