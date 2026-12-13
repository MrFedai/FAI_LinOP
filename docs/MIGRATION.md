# Migration guide — ArCoN v2.5 / FAI_LinOP v3.1.0 → FAI_LinOP 4.0

The 4.0 CLI is **not compatible** with either predecessor (D7). Your dotfiles are: they stay in their native formats (D8).
Per-feature details: [`MIGRATION_MATRIX.md`](MIGRATION_MATRIX.md); registry: `fai_linop/data/features.toml`.

## From ArCoN v2.5 (`bash setup.sh`, interactive wizard)

| v2.5 | 4.0 |
|---|---|
| `bash setup.sh` → menu 1 "Start installation" | `./setup.sh` → `linop` starts at the first module, like "Start installation" (D37); `linop menu` picks one section (`11` = full run; Enter after a section continues with the next) |
| menu 2 "Smart Factory Reset" | `linop reset` (D19): explicit lists, protected list also for configs, verified backup first, typed `CLEAN`; try `linop --dry-run reset`. Uninstall removes only packages FAI_LinOP's journal says it installed (a group app that came with the distribution, as a dependency or by hand is listed "kept: not installed by FAI_LinOP"); an unknown dependency impact, or one touching a protected package, removes no native package (reason in the plan) (v4.0.1) |
| "resume" (never worked) | `linop resume` (journal-driven) |
| answers lost after the run | saved to `~/.config/linop/profile.toml`, reused as defaults |
| no dry run | `linop plan` / `linop --dry-run` |
| no undo | `linop runs`, `linop rollback [RUN]` |
| `pacs.txt` | `[packages] extra` or `custom_file` in the profile |
| five package groups in the wizard | `[packages] groups`: base (always) + `recommended` (8 starred apps, owner 2026-12-11); every other app picked one by one (`[packages] extra`); the former names essentials, media, cyber, remote, privacy, power are read and ignored |
| wallpapers from the repo (`wallp/`) | none by default (solid black); optional private repo `MrFedai/wallp` (D25) |
| v2.5 GNOME / Terminator / Hyprland files | `configs/` byte-identical; `linop dotfiles deploy` (diff + backup) |

## From FAI_LinOP v3.1.0 (tag `v3.1.0`)

| v3.1.0 command | 4.0 |
|---|---|
| `linop plan` / `linop apply` | same names; `apply [-y]` |
| `linop wizard` | `linop` (overview screen, D39; saves the selection and answers; staged flow only via `linop -m NAME` / `linop menu`) |
| `linop resume` / `linop rollback` / `linop runs` | same names (`RUN` optional, `-y`) |
| `linop doctor` | `linop check` (or `--check`) |
| `linop profile` | edit `~/.config/linop/profile.toml`; schema in `fai_linop/data/profile.template.toml`; validated at every start |
| `linop display` | module `display.monitors` (menu 4, Desktop Customization) |
| `linop dotfiles` | `linop dotfiles deploy`, `diff`, `capture` `[NAME ...]` |
| `linop reset --uninstall --gnome --shell` | `linop reset` only: the plan lists every path and package; those flags are gone. `--confirm CLEAN` without a terminal |
| `--keep-going` | no equivalent flag in 4.0 |

## From 4.3 to 4.4

- The overview screen no longer reads the saved ticks and answers: it opens with the recommended set every time (Start
  still saves the selection; `linop apply` / `plan` use the saved profile, `linop -m` / `menu` use it as defaults).
- A profile with `ohmyzsh = false` reads as Zsh theme `none` (plain Zsh, no Oh-My-Zsh).
- Timeshift is no longer ★ (it stays in the catalog); the end-of-run snapshot is off in the recommended set; an rsync
  Timeshift is not run at the start of a run.

## Profile keys

| v3.1.0 | 4.0 |
|---|---|
| `[modules] packages` | `"apps.install"` |
| `[modules] gnome` | `"desktop.gnome"` (`[gnome] debloat` → `"debloat.gnome"`) |
| `[modules] hyprland` | `"desktop.hyprland"` |
| `[modules] display` | `"display.monitors"` |
| `[modules] dotfiles`, `terminal` | `"terminal.terminator"` (and `"terminal.kitty"`, …) |
| `[modules] shell` | `"terminal.zsh"` (and fish, bash, starship) |
| `[modules] gaming` | `"gaming.setup"` |
| `[modules] blackarch` | `"security.blackarch"` |
| `[modules] security` | `"security.tools"`, `"security.hardening"` (and `[security] items`) |
| `[modules] optimization` / `cleanup` | `"optimize.steps"` / `"optimize.cleanup"` |
| `[packages] groups` | same; the owner profile now lists `"base"` too |
| `[display] prefer` | `[display] tie_break = "resolution"` |
| `[wallpaper] mode`, `repo` | same keys (`mode = "none"` is solid black) |
| `[cleanup]`, `[terminal]`, `[shell]` | same names; v4 adds `[apps]`, `[theme]`, `[fonts]`, `[desktop]`, `[shortcuts]`, `[gaming]`, `[security]` |

Since v4.1.1 optimisation / cleanup / review steps are no longer asked one by one; pick them in the profile (`["optimize.steps"] zram = false`, `["optimize.cleanup"] temp = false`, `["debloat.review"] services = false`).

Start from `profiles/mrfedai.toml` or the template. An unknown module id or package fails validation and names the key.

## Removed, deferred, changed on purpose

| Item | Status | Why / replacement |
|---|---|---|
| Windows, macOS | removed | D31: Linux only (separate project) |
| ArCoN wallpapers in the public repo (DSK-025) | removed | D25: optional private repo |
| x11vnc, stacer, stirling-pdf, pinokio, flameshot, switcheroo (APP-008…013) | removed | D28; e.g. x11vnc is X11-only: GNOME Remote Desktop / `remote` group |
| Hyprland third-party theme installers (DSK-005) | deferred | D24 / D16: ONE-WAY; FAI_LinOP's own Hyprland config only (DSK-004) |
| v4.1.0: `gaming.setup`, `gaming.drivers` (+ NVIDIA modeset step) | deferred | D38 a / c: FAI_LinOP never installs, changes or removes a driver; missing drivers → missing-driver module `hardware.drivers` (v4.1.0 1.3); gaming: manual for now |
| v4.1.0: `desktop.hyprland`, `display.monitors` | deferred | D38 e: monitors are set in GNOME Settings (detection + report stay); `configs/hypr` stays byte-identical (D8) |
| v4.1.0: `security.firewall`, `security.hardening`, `security.ssh`, `security.hardened`, `security.scan` | deferred | D38 e: could break the system — configure manually; `security.blackarch` stays (off by default) |
| v4.1.1: `security.tools` | deferred | D38 h: security tools are picked in the application list (Cybersecurity category) |

The ten deferred modules are in no staged run, menu, `linop plan` / `apply` or `linop -m list`; `linop -m <name>` prints
`deferred (D38): <reason>` and changes nothing. Their profile keys (`[modules]`, `[display]` / `[[display.monitors]]`,
`[gaming]`, `[security]`, saved answers) still load, are ignored and are never deleted, so nothing has to be edited.
`linop rollback` of an older run that used one of them still works; `linop reset` is unchanged.
| README screenshots (SYS-047) | deferred | the old images show the ArCoN wizard |
| GPG keyring wipe every run (F12), `pacman -Scc` (F32), `dconf reset -f /` (F10), protected-list-blind deletion | fixed | rule 2: opt-in keyring repair, trimmed cache, scoped app-folders reset, protected list enforced |
| wizard first, one confirmation (D14) | replaced | D30 staged flow, then (v4.3.0) D39 overview screen with one summary + one confirmation (batch is `linop apply`) |
| curl-piped installers (Oh-My-Zsh, Starship) | fixed | pinned `git clone` (D16, D24) |
| `timeshift`, `ananicy-cpp` as packages | moved | recovery / optimisation modules |

Everything else from F01–F33 is kept, replaced or fixed: `MIGRATION_MATRIX.md` has one row per feature with the 4.0 module
that implements it.
