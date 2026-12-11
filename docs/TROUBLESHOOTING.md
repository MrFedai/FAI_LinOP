# Troubleshooting — FAI_LinOP 4.0

First look at the log of the failing run: `~/.local/state/linop/logs/<run-id>.jsonl` (newest file; JSON lines, secrets masked).
`linop runs` lists journaled runs; `-v` adds package names and full tables. State lives in `~/.local/state/linop/`; `linop clean` frees the space of old runs (the 20 newest and any run `rollback` / `resume` needs stay). Exit codes: 0 ok · 1 failure · 2 usage ·
3 partial (some actions failed) · 4 unsupported system · 130 aborted.

| Message (as printed) | Meaning | What to do |
|---|---|---|
| `FAI_LinOP is Linux only (this system: …).` | not Linux (D31); exit 4 | use a Linux machine |
| `Do not run FAI_LinOP as root or with sudo: it breaks $HOME / $USER. …` | process runs as root (D15) | run as your normal user; single commands ask for sudo themselves |
| `Support level: … — <reason>` / `Unknown distribution: modules that install packages are unavailable here; …` | distro not in the target list | `linop check` gives the compatibility report; derivatives run as experimental; unknown families get no package mapping (never a crash) |
| `<id>: no mapping for <distro> (write the name or an explicit unavailable)` / package shown as `unavailable` with a reason | the catalog has no name for that package on your distro | it is reported, never guessed; install it by hand with your package manager |
| package marked Flatpak in the summary | not in the distro repos, Flathub fallback (D22) | needs `flatpak`; set `flatpak_fallback = false` in `[packages]` to refuse it |
| AUR helper prompts (Arch) | AUR packages need `yay` (default `aur_helper = "yay"`); the PKGBUILD is shown for review | read it, answer; non-Arch distros never use the AUR |
| `preflight failed: …` / `preflight disk: … (need 10 GB)` / `no network: none of the probe hosts answered` | a fatal preflight check failed | free space or restore the network; `preflight speed: slow connection` is only a warning |
| `another FAI_LinOP run is active (lock: …)` | a second mutating run | wait for the first; the lock frees itself when the process ends |
| `profile <path>: <problem>` / `<path>: invalid TOML: …` | the profile does not validate | fix the named key (`data/profile.template.toml` documents every key); exit 1 |
| `refusing to write dotfiles whose diff was not shown (D10)` / `<dotfile>: rendering violates D8/D18, not deployed` | dotfile safety gates | run `linop dotfiles diff` first; do not edit `configs/` by hand-substitution |
| `found 'BEGIN' without 'END': the managed block is damaged — fix it by hand` | a FAI_LinOP block in a shell / config file was edited | repair the markers, run again |
| `<module>: unsupported here — …` | the module's `validate()` rejects this distro, desktop or hardware | read the reason; the module is skipped |
| `<module>: verification failed: <check> …` | an action ran but its read-back differs | look at the log; re-run is idempotent |
| `Live system detected: every change is lost at the next reboot.` | live USB / ISO | install first |
| no snapshot taken | no Snapper / Timeshift / Btrfs `/.snapshots` (the reason is printed) | nothing to fix: every changed file has a per-file backup in `runs/<run-id>/backup/`, and the journal drives rollback (D6) |
| `The newest run <id> was interrupted: linop resume continues it.` | the previous run did not finish | `linop resume` (menu 9); a plain `linop apply` also continues it |
| `run <id> not found (see linop runs)` | wrong id | `linop runs` |
| `rollback refused: …` / `restored copy of … does not match its backup; original left untouched` | a backup failed its sha256 check | nothing was overwritten; restore that file by hand from `runs/<id>/backup/` |
| `N package install(s) were NOT rolled back (D6): remove them by hand …` | expected: rollback never claims package removal | remove them with your package manager |
| `Smart Factory Reset needs the typed confirmation: without a terminal pass --confirm CLEAN.` | `linop reset` without a terminal | `linop reset --confirm CLEAN`, after `linop --dry-run reset` |
| `unknown dotfile 'x' (known: …)` | wrong name for `linop dotfiles` | use one of the names in the message |
| `refused broad command (…)` / `refused: …` | a removal was too broad or touched a protected package | the protected list is not overridable; remove explicitly by hand if you are sure |

Monitors, GPU, desktop settings and gaming are NOT TESTED outside the owner's machine ([`COMPATIBILITY_MATRIX.md`](COMPATIBILITY_MATRIX.md));
if one misbehaves, `linop rollback` restores the files and `linop check -v` shows what was detected. Report with the run id and the log file.
Gaming, monitor setup, Hyprland and the security modules (firewall, hardening, SSH, scans) are Deferred (D38): `linop` does not run them.
