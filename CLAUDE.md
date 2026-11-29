# FAI_LinOP v4.0 — Project Rules (persistent, read every session)

## Mission
Rebuild FAI_LinOP from scratch as v4.0.0 (D32, D33) from ArCoN v2.5 (the project formerly called "ArCoN v3", renamed on 2026-11-27 — D29): Python, object-oriented, modular, testable, portable across distributions. The owner's full brief: `docs/SPEC.md`. Old code (tag `v3.1.0`, branch `archive/kademeli-kurulum`, ArCoN `v3.0`) is reference only: `docs/REFERENCE.md`.
Primary user today: the owner, on ONE machine. Later: all users. Design for one machine, do not block multi-user later.
Order of priority: 1) protect the owner's configuration, 2) preserve v2.5 intent, 3) improve architecture, 4) add new features.
This is a rebuild that preserves v2.5 intent and the owner's dotfiles (D8), NOT a blind rewrite: every ArCoN feature is tracked in the feature registry (D36).

## Final decisions (made by the owner — do not re-litigate)
If you find a strong technical reason to deviate, STOP, explain the reason and wait. Do not deviate silently.

| ID | Decision |
|----|----------|
| D1 | Language: Python 3.11+. Single entry point `linop`. `setup.sh` / `setup.ps1` are thin bootstrap only (install uv, create environment, launch linop). No business logic in shell. |
| D2 | Ultimate-style Windows performance tweaks are OUT OF SCOPE (separate project). Do not add registry/service/boot tweaks. |
| D3 | **SUPERSEDED by D31 (2026-11-28).** Was: Windows and macOS = skeleton only. |
| D4 | Full Linux scope: Arch, Debian, Ubuntu, Fedora. Debian and Ubuntu share ONE Debian-family provider; differences via config or a small subclass. |
| D5 | Distribution: thin bootstrap + uv. No PyInstaller/binaries in v3.0. |
| D6 | Rollback is HYBRID: use filesystem snapshot (Btrfs/Snapper/Timeshift, etc.) when available; otherwise per-file backup of every file changed. A JSON-lines journal is ALWAYS written and drives resume/idempotency. Never claim package installs were rolled back unless verified. |
| D7 | New CLI + migration guide. v2.5 CLI compatibility is NOT required. |
| D8 | **Dotfiles are sacred and stay in their NATIVE format.** `configs/gno.conf` (dconf keyfile), `configs/terminator/config` (ConfigObj), `configs/hypr/*.conf` (Hyprland syntax) are NEVER converted to TOML. They are deployed byte-identical except for the substitutions listed in D18. Acceptance test: diff between repo file and deployed file shows ONLY D18 substitutions. The owner's dark theme (`color-scheme='prefer-dark'`, `gtk-theme='adw-gtk3-dark'`), terminal colors/fonts and keybindings must survive migration unchanged. |
| D9 | TOML is ONLY for FAI_LinOP's own profile: selected modules, package lists, user choices, monitor layout. Read with stdlib `tomllib`. For writing, choose one writer library explicitly and justify it. |
| D10 | **Dotfile manager is built into FAI_LinOP** (no chezmoi dependency). Minimal scope: `deploy`, `capture` (live machine → repo), `diff`. Rule: no file is overwritten without (a) showing a diff and (b) a backup recorded in the journal. |
| D11 | **Source of truth for dotfiles in v3.0 = the files currently in the repo.** The owner will refresh them later with `linop capture`. Do not pull from the live machine automatically. |
| D12 | **Desktop: GNOME is primary and must be fully supported. Hyprland is optional** — installable by anyone who selects it, but not the default. Gaming, terminal, shell and security modules MUST NOT depend on GNOME or Hyprland (remove the v2.5 "gaming requires GNOME" coupling). |
| D13 | **Monitors:** layout (position, scale, primary) is the owner's personal setting, stored in the profile and changeable. Mode (resolution + refresh rate) is DETECTED automatically: pick the maximum supported mode per monitor. Match monitors by identity (vendor/model/serial), never by connector name (`eDP-1` vs `eDP-2` changes with the driver). After applying a mode, verify it is active; if not (cable/port bandwidth), fall back to the next best mode and report it. Tie-break when max resolution and max refresh cannot coexist: **resolution first** (default, configurable in profile). Owner has 1 machine with 2–3 monitors. GNOME: apply through Mutter's display-config interface (it persists `monitors.xml` itself) — do not hand-write XML unless justified. Hyprland: generate monitor lines. |
| D14 | **SUPERSEDED by D30 (2026-11-28).** Was: all questions up front → one summary → ONE confirmation → silent apply. Still valid from D14: answers are saved to the profile, mid-run prompts only when unavoidable inside a module (sudo password, AUR PKGBUILD review), all output is also written to a log file. |
| D15 | **Privilege model:** FAI_LinOP runs as the normal user. Only individual commands are elevated via sudo through `CommandRunner`. Refuse to run the whole process as root (it breaks `$HOME`/`$USER`). |
| D17 | **Existing `v3.0` branch (Bash + PowerShell, 2026-09-23) is a REFERENCE, not the base.** v3.0 is rebuilt in Python on `v3-dev` (branched from `main` / tag `v2.5.0`). Reuse from `v3.0`: bug-fix knowledge, `data/packages.catalog` and `data/optimizations.catalog` (after re-verification), bats tests as behavior specification. Do NOT trust its documentation claims without evidence: many docs it links (ARCHITECTURE, SECURITY, PLATFORMS, FINAL-AUDIT, TESTING, CHANGELOG, MIGRATION) do not exist on the branch. Never delete or rewrite the `v3.0` branch. |
| D18 | **Allowed dotfile substitutions (exhaustive list — anything else is a D8 violation).** (1) `gno.conf`: `USER_PLACEHOLDER` → user name; the wallpaper keys `picture-uri`, `picture-uri-dark`, `picture-options` in `[org/gnome/desktop/background]` and `[org/gnome/desktop/screensaver]` are driven by the profile `wallpaper` setting. **Default wallpaper = none → solid black** (`picture-uri=''`, `picture-uri-dark=''`, `picture-options='none'`; `primary-color='#000000000000'` already in the file). (2) `hyprland.conf`: the `monitor=` lines are replaced by ONE generated block between `# >>> FAI_LinOP monitors (generated) >>>` and `# <<< FAI_LinOP monitors <<<`; every other line untouched. (3) `hyprlock.conf`: when Ax-Shell is not installed, line `source = ~/.config/Ax-Shell/config/hypr/colors.conf` → `source = ~/.config/hypr/linop-colors.conf`, and `linop-colors.conf` is deployed. Golden files in `tests/golden/v3/` encode these rules. |
| D19 | **Smart Factory Reset is kept**, restricted: every path to delete and every package to remove is listed explicitly in the plan (no `~/.config/<pkg>` guessing), the protected-package list is enforced for configs too, a verified backup (incl. `dconf dump /`) is taken first, typed confirmation stays. |
| D20 | **Owner environment:** Arch Linux, dual-boot on the owner's machine, NVIDIA GPU. The NVIDIA path gets the most careful tests. Native tests (Phase 7) are run by the owner on that machine; this session only reaches the Windows side. |
| D21 | **UI:** English (UI, logs, docs). Coloured CLI with `rich` (tables, progress bars) on top of stdlib `argparse`; no TUI. TOML writer: `tomlkit` — keeps comments and ordering when the wizard rewrites a hand-edited profile (`tomli-w` would drop them). |
| D22 | **Packages missing from a distro's repos fall back to Flatpak (Flathub)**, marked "Flatpak" in the up-front summary; no extra prompt. |
| D23 | **Security module: everything kept, everything opt-in** (tools, scans, sysctl, firewall, SSH, OpenSnitch, USBGuard). USBGuard and SSH password-auth disable require typed confirmation. |
| D24 | **Hyprland in v3.0 = FAI_LinOP's own config only.** Third-party theme installers (Ax-Shell, HyDE, ML4W, JaKooLit) are deferred to v3.1. D16 still applies to the remaining third-party code (BlackArch `strap.sh`); Oh-My-Zsh and plugins are installed by pinned `git clone`, never `curl \| sh`. |
| D25 | **Wallpapers leave the public repo.** `wallp/` is removed from v3 (stays in git history / `v2.5.0`). Optional private repo, default `MrFedai/wallp` (`https://github.com/MrFedai/wallp`, owner decision 2026-11-27; configurable `wallpaper.repo`), cloned with the user's own git credentials. Default wallpaper stays solid black (D18). |
| D26 | **Owner profile `profiles/mrfedai.toml`:** GNOME settings + Terminator + **Zsh + Oh-My-Zsh**, optimization + cleanup ON; package groups base + essentials + media + cyber (D28); Gaming, BlackArch, security hardening OFF by default (selectable in the wizard). |
| D27 | **Release:** when done, `dev` → `main`, tag `v3.0.0`; the Bash `v3.0` branch is kept as `archive/v3.0-bash`. `v2.5.0` tag untouched. |
| D28 | **Package groups (v3):** base (always), essentials, media, cyber, remote, privacy, power; timeshift → recovery, ananicy-cpp → optimization; removed: x11vnc, stacer, stirling-pdf, pinokio, flameshot, switcheroo. Full table: `docs/PACKAGE_REVIEW.md`. Owner profile default groups: base + essentials + media + cyber. |
| D16 | **Third-party installers** (Ax-Shell, Hyprdots/HyDE, ML4W, JaKooLit, oh-my-zsh, BlackArch strap.sh — anything `curl | sh` or `git clone && ./install.sh`) are kept as OPTIONAL actions labeled **ONE-WAY**: excluded from rollback promises, shown with a warning in the summary, never selected by default. |
| D29 | **Name (2026-11-27): v3 is FAI_LinOP**, not "ArCoN v3". Display name, repository and folder: `FAI_LinOP` (this capitalisation). Command: `linop`. Python package: `fai_linop` (distribution `fai-linop`). Everything FAI_LinOP owns on the machine uses `linop`: `~/.config/linop`, `~/.local/state/linop`, `linop-colors.conf`, `/etc/sysctl.d/99-linop-security.conf`, sshd drop-in `10-linop.conf`, environment variables `LINOP_*`. **v2.5 keeps the name ArCoN**: repo `MrFedai/ArCoN`, `legacy/`, the v2.5 characterization tests and goldens, the v2.5 audit docs, the historical entries in `docs/PROGRESS.md`. Unchanged on purpose: test user `arcontest`. Wallpaper repo: `MrFedai/wallp` (D25). |
| D30 | **Interaction model (2026-11-28, replaces D14): staged, one module at a time — the v2.5 ArCoN flow.** `linop` walks the modules in execution order; per module: ONE yes/no question → that module's own questions → a short summary of what changes → one confirmation → apply → next module. Nothing is asked for a module before the previous one has finished. Answers are saved to the profile after every module and are the defaults of the next run. Preflight (disk, network, sudo) and the snapshot run once, right before the first module that really changes something. `linop apply` stays the unattended batch flow (saved profile, one confirmation or `--yes`); `linop plan` stays the dry run. **Output is short by default**: one line per action, package names and the full tables only with `-v`; file diffs are always shown (D10). Everything still goes to the log file. |
| D31 | **Linux only (2026-11-28, replaces D3).** Windows and macOS leave this project (the owner builds them in a separate repo, e.g. WinOP): no stubs, no `setup.ps1`, no `Family.WINDOWS/MACOS`. Scope stays D4: Arch, Debian, Ubuntu, Fedora; known derivatives run as "experimental". On any other system `linop` exits with "Linux only". |
| D32 | **Rebuild (owner, 2026-11-28).** `dev` restarts from scratch: old code, tests and docs are removed; kept: `configs/` (byte-identical, D8), `legacy/v2.5/`, `LICENSE`, `.gitignore`, `.graphifyignore`. Rule 6 reason: owner decision ("outside Arch my fonts / settings break"). History and tags stay; no force push. Ideas, tests and bug knowledge may be taken from the old code; a copied file states why in its commit. |
| D33 | **Release (owner, 2026-11-28).** One release, v4.0.0. The brief's phases 0–12 = milestones M0–M12 (the brief's v0.1.0…v1.0.0 are names only). After every M: commit + `docs/PROGRESS.md` report + registry comparison. Tag only at the end, by the owner. |
| D34 | **Brief ↔ D1–D31 reconciliation (owner approved 2026-11-29).** a) Profile and data in TOML (D9), no YAML. b) UI = rich + argparse (D21): the brief's numbered main menu (§8) and app list use rich prompts; no curses / Textual; works over SSH. A module picked from the menu follows D30 (one yes/no → its questions → short summary → confirm → apply); `linop apply` (batch) and `linop plan` stay. c) Entry `linop` (D1) + thin `main.py` (`python3 main.py --dry-run / --check` reach the same CLI); bootstrap `setup.sh` (the brief's install.sh, thin per D1); no `requirements.txt`, `uv.lock` instead (D5). d) Tree: one axis `fai_linop/<domain>/<provider>.py` (architecture rules). e) Dotfiles per D8 / D18; the font fallback does NOT change a dotfile: FAI_LinOP's own fontconfig file `~/.config/fontconfig/conf.d/50-linop-fallback.conf` (`<alias>` + `<accept>`: the requested font when installed, otherwise the profile order); no new D18 substitution. f) Shortcuts: a portable model in the profile (extracted from gno.conf + hyprland.conf; a test checks the model against both files); GNOME / Hyprland use their native files (D8), KDE / XFCE are generated from the model. g) Desktops: GNOME primary and complete (D12), Hyprland optional (D24), KDE Plasma + XFCE new (dark theme, shortcuts, fonts, monitors); unknown desktop → correct manual instructions; gaming / terminal / shell / security never depend on a desktop. h) Push: the /surum flow pushes to `dev`; `main`, tags and releases are the owner's. i) Wallpapers per D25 (default solid black, D18). j) Targets: Arch (rolling), Debian 13, Ubuntu 24.04 + 26.04 LTS, current Fedora; derivatives "experimental" (D31); unknown Linux → compatibility report, never a crash; non-Linux → "Linux only". |
| D35 | **Configuration dependencies (owner approved 2026-11-29).** Every dotfile declares the fonts / GTK themes / extensions / apps / paths it needs in `fai_linop/data/requirements.toml`. Resolution order per distro: native package → Flatpak where it makes sense (D22) → fallback (fonts: fontconfig chain, D34e) → "unsupported" report. **No external downloads for appearance dependencies in v4.0** (owner decision 2026-11-29: fallback + report, not pinned downloads). Never fail silently: the summary shows how each dependency is satisfied. |
| D36 | **Machine-readable feature registry (owner approved 2026-11-29).** `fai_linop/data/features.toml` is the single source; `docs/FEATURE_REGISTRY.md` is generated from it. A test guarantees that ArCoN F01–F33, the `v3.1.0` FEATURE_MATRIX rows and FAI_LinOP additions (monitor mode, capture/diff, journal/rollback, dry run, staged flow) never drop out; Removed / Deferred / Unsupported rows keep a reason and a replacement. Statuses as in brief §4. |

## Architecture rules
- ONE axis: `fai_linop/<domain>/<provider>.py` (e.g. `package/apt.py`, `hardware/linux.py`). No separate `platforms/` tree.
- Target tree (starting point; M0 fixes it in `docs/ARCHITECTURE.md`):
  `main.py` · `setup.sh` · `pyproject.toml` · `uv.lock` · `configs/` (D8) · `legacy/v2.5/` · `profiles/mrfedai.toml`;
  `fai_linop/`: `cli.py`, `ui/` (menu, checklist, report, progress), `core/` (runner, module lifecycle, registry, profile, journal, backup, state, features, log, errors, preflight),
  `detect/` (distro, session, hardware, gpu, monitor/EDID, virt), `package/` (base, pacman, aur, apt, dnf, flatpak, mapping, repos), `require/` (D35), `dotfiles/`, `fonts/`,
  `terminal/` (terminator, kitty, alacritty, zsh, fish, bash, starship), `desktop/` (base, gnome, hyprland, kde, xfce, generic, shortcuts, theme),
  `display/` (select D13, mutter, hyprland, kscreen, xrandr), `apps/`, `security/`, `gaming/`, `optimize/`, `debloat/`, `recovery/` (snapshot, rollback, resume, reset D19),
  `data/` (packages, apps, requirements, fonts, features, optimizations, profile.template — all TOML).
- Every system call goes through a `CommandRunner` interface (dry-run, mocking, logging, timeouts, sudo). No direct `subprocess` elsewhere.
- Every module declares: `detect()`, `validate()`, `plan()` (what would change), `apply()`, `verify()`, `rollback()` and `reversible: bool`; dry run and idempotency are mandatory.
- Depend on abstractions; register providers explicitly; no giant `if OS ==` chains.
- Package names are mapped per distro in a data table (official repo / AUR / Flatpak / unavailable). Missing mapping = reported, never guessed.
- Do not wrap trivial code in classes. Abstraction only where there is real variation.
- Human-readable structure beats clever structure. Do not reorganize files for aesthetics.

## Non-negotiable rules
1. No silent feature loss. Track every v2.5 feature in `docs/FEATURE_MATRIX.md`: keep / replace / fix / N-A (with reason).
2. **Port the intent, not the bugs.** v2.5 behavior identified as a bug or unsafe in the audit is marked `fix` in the matrix and is NOT ported as-is without owner approval (e.g. wiping `/etc/pacman.d/gnupg` every run, `pacman -Scc`, `dconf reset -f /`, config deletion that ignores the protected list).
3. Test status labels, always: UNIT TESTED / INTEGRATION TESTED (container) / VM TESTED / NATIVE TESTED / NOT TESTED. Never claim more than was actually run. Containers do not validate hardware, GPU, monitors, gaming or desktop behavior.
4. Every mutating action supports dry-run and is idempotent. No unsafe or unjustified system changes. Do not modify package repositories without explicit user intent.
5. Never touch the `v2.5.0` tag or the `v3.0` reference branch. Work on `dev` (task branches start from `dev` and merge into `dev`); `main` is the release branch — merging into it, tagging and publishing are the owner's call.
6. Do not overwrite working code without a documented reason.
7. Report facts with evidence (command + output). If something was not run, say NOT TESTED.

## Status (2026-11-29)
v4.0.0 rebuild M0–M12 done on `dev` (version 4.0.0; CI run 46262262007 green: unit + five containers). Native checklist (`docs/TESTING.md`, D20), tag `v4.0.0` and `dev` → `main` are the owner's. Old v3 code: tag `v3.1.0`, branch `archive/kademeli-kurulum`.

## Milestone roadmap (v4.0.0, continuous mode)
Work through the milestones without waiting for approval between them. STOP only when a decision is genuinely the owner's (a new trade-off not covered by D1–D36). One Conventional commit per milestone (`feat(mN): …`). After every milestone: append the report to `docs/PROGRESS.md`.

Gate for every M: registry test green (no row dropped; this M's rows Implemented / Tested or reasoned Partial / Unsupported / Deferred) · all earlier tests green (unit tests never change the real system: FakeRunner, `tmp_path`) · `FEATURE_REGISTRY.md` regenerated, `COMPATIBILITY_MATRIX.md` only with tests actually run · no placeholders (`NotImplementedError` / `TODO` only if the registry row is Partial with a reason).

- M0 Audit + plan: SOURCE_AUDIT, FEATURE_REGISTRY, MIGRATION_MATRIX, ARCHITECTURE, DEVELOPMENT_ROADMAP, COMPATIBILITY_MATRIX + `data/features.toml`. No code.
- M1 Core foundation: CommandRunner, module lifecycle, registry, profile, journal, backup, logging, CLI + menu shell, preflight, `main.py`, `setup.sh`, CI.
- M2 System + distro detection (distro, session, hardware, GPU, monitors/EDID, virtualisation).
- M3 Package manager abstraction (pacman, AUR helper, apt, dnf, flatpak, mapping table, third-party repo isolation).
- M4 Personal profile + settings migration (profile schema, D35 resolver, dotfile manager deploy / capture / diff, golden tests).
- M5 Terminal, fonts, Zsh (priority).
- M6a Desktop: GNOME + Hyprland + monitors (D13). M6b Desktop: KDE + XFCE + portable shortcuts.
- M7 Application selection + install.
- M8a Security. M8b Gaming.
- M9 Debloat + optimisation. M10 Backup, recovery, resume.
- M11 Integration + compatibility (container matrix).
- M12 Stable release docs (README, CHANGELOG 4.0.0, RELEASE_NOTES, INSTALL, TROUBLESHOOTING, MIGRATION, FINAL_AUDIT).

## Open questions (do not decide these yourself — list them when relevant)
- None at the moment.

## Reporting format after every phase (in `docs/PROGRESS.md`)
Version, milestone, features, files, tests run, result, carried over, known issues, next (brief §13) · What was done · Evidence · What is NOT tested · Risks · Deviations from these rules (should be none) · Questions for the owner.
