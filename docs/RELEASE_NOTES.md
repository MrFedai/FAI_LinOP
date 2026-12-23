# Release notes — FAI_LinOP 4.0.0

FAI_LinOP 4.0 is a rebuild (D32): Python, object-oriented, modular, testable, Linux only. It keeps the intent of ArCoN v2.5
and the owner's dotfiles and drops the bugs. Full list: [`../CHANGELOG.md`](../CHANGELOG.md); evidence: [`PROGRESS.md`](PROGRESS.md).

## Highlights

- **One tool, one flow:** `linop` walks the modules one at a time (yes/no → questions → short summary → one confirmation → apply, D30);
  `linop apply` is the unattended batch, `linop plan` / `--dry-run` writes nothing.
  (Since 4.3.0 `linop` opens the overview screen instead: tick modules, one summary, one confirmation, D39;
  the staged flow stays for `linop -m NAME` and `linop menu`.)
- **Your configuration is protected (D8, D10, D18):** dotfiles stay in their native formats, are deployed byte-identical except
  the listed substitutions, and nothing is overwritten without a shown diff and a journaled backup. Golden tests check it.
- **Recoverable (D6):** JSON-lines journal for every mutating run, per-file backups, filesystem snapshot when Snapper /
  Timeshift / Btrfs is available, `linop rollback`, `linop resume`. Package installs are never claimed as rolled back.
- **Cross-distribution (D4, D34):** Arch, Debian 13, Ubuntu 24.04 / 26.04, Fedora through one provider interface and an
  explicit per-distro package mapping (official / AUR / Flatpak / unavailable — never guessed).
- **Monitors (D13):** best mode per monitor matched by EDID identity, your layout kept, verified after applying.
- **Configuration dependencies (D35):** fonts / themes your dotfiles need are installed, replaced by a fontconfig fallback, or reported.
- **Opt-in security, gaming, debloat, optimisation**; Smart Factory Reset with explicit lists and a verified backup (D19, D23).
  (Since 4.1.0 gaming and the security firewall / hardening / SSH / scan modules are Deferred, D38.)
- **Feature registry (D36):** 224 rows in `fai_linop/data/features.toml` at 4.0.0 (229 in 4.3.2); nothing from ArCoN F01–F33 or v3.1.0 silently dropped.

## Breaking changes (vs ArCoN v2.5 and FAI_LinOP v3.1.0)

- **New CLI (D7):** no v2.5 or v3.1.0 command works unchanged — see [`MIGRATION.md`](MIGRATION.md).
- **TOML profile (D9):** `~/.config/linop/profile.toml`; `[modules]` keys are module ids (`"terminal.zsh"`). v3.1.0 profiles must be adapted.
- **Linux only (D31):** Windows and macOS are not part of this project.
- **Wallpapers are out of the repo (D25):** default is a solid black desktop; optional private repo `MrFedai/wallp`.
- **Packages (D28):** x11vnc, stacer, stirling-pdf, pinokio, flameshot, switcheroo removed; groups renamed / split.
- **Unsafe v2.5 behaviour is not ported (rule 2):** no GPG wipe per run, no `pacman -Scc`, no `dconf reset -f /`.
- **Hyprland theme installers (Ax-Shell, HyDE, ML4W, JaKooLit) are deferred (D24).**

## Supported distributions and honest test labels

Source: [`COMPATIBILITY_MATRIX.md`](COMPATIBILITY_MATRIX.md) (state at M11, GitHub Actions runs 46255446750 and 46262262007).
Nothing here is upgraded. Run 46262262007 (commit 22d86ae, after the fixes): all 9 jobs success, incl. `verify_catalog` on every image.
(Since 4.3.2 the matrix shows the 4.3.2 state; its current CI run is 49096352091, commit 3b6b6f9.)

| Distribution | Support | What actually ran |
|---|---|---|
| Arch (rolling) | supported | UNIT TESTED; INTEGRATION TESTED (container) PASS: bootstrap, check, plan, real apply of the container module set, second apply = no change, rollback, reset dry run, catalog check |
| Debian 13 | supported | same container stages PASS; catalog check PASS in run 46262262007 (FAILED in 46255446750, names fixed in ed4c97e) |
| Ubuntu 24.04 LTS | supported | same container stages PASS; catalog check PASS in run 46262262007 (FAILED in 46255446750, fixed) |
| Ubuntu 26.04 LTS | supported (owner's laptop, D20) | same container stages PASS (job was allowed to fail if the image is missing; it passed in run 46262262007); catalog check PASS there |
| Fedora (current) | supported | same container stages PASS; catalog check PASS in run 46262262007 (FAILED in 46255446750, fixed) |
| Derivatives | experimental (D31) | NOT TESTED |
| Other Linux | compatibility report only | detection UNIT TESTED |
| Windows / macOS | not supported | exits with "Linux only" |

The container run covers only the container-safe module set (`apps.install` group base, Terminator, Zsh, fonts); the owner
profile runs as a dry-run plan. Every other module is UNIT TESTED only.

## Known limitations

- **NOT TESTED (needs the owner's machine, D20: an Ubuntu 26.04 laptop):** GPU paths, monitor detection and modes, GNOME / Hyprland / KDE /
  XFCE sessions, gaming, security services (firewall, sysctl, sshd, OpenSnitch, USBGuard), resume after a real interruption,
  snapshot tools, Debloat. Containers cannot show them; the native checklist is in [`TESTING.md`](TESTING.md). No VM run exists.
  (Since 4.1.0 the driver, gaming, monitor, Hyprland and security service modules are Deferred, D38: out of the flow.)
- Packages not in a distro's repositories are `unavailable` or Flatpak; Hyprland packages are Arch-only (Fedora needs COPR,
  never added automatically).
- Appearance dependencies are never downloaded from outside (D35): fallback + report.
- README screenshots deferred (SYS-047).
- Version number and tag are set by the owner at release closing (D33).
