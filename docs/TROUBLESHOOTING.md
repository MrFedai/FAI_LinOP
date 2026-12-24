# Troubleshooting — FAI_LinOP 4.7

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
| `<name>: graphics drivers are not installed` | your profile's `extra` list or custom file names a graphics driver (D38) | nothing to do: the line in your profile stays; install the driver with your distribution's own tool if you want it |
| `<card>: … reported, not installed` (missing drivers) | the kernel could not load a graphics firmware file | FAI_LinOP installs no graphics firmware; look at your distribution's firmware package |
| `Flathub not allowed in this run: … will be reported and skipped` | you said no to Flathub earlier in this run | nothing is saved: run again and say yes, or untick the apps |
| AUR helper prompts (Arch) | AUR packages need `yay` (default `aur_helper = "yay"`); the PKGBUILD is shown for review | read it, answer; non-Arch distros never use the AUR |
| `preflight failed: …` / `preflight disk: … (need 10 GB)` / `no network: none of the probe hosts answered` | a fatal preflight check failed (the network check tries your distribution's own server, then `cloudflare.com`) | free space or restore the network; `preflight speed: slow connection` is only a warning |
| `another FAI_LinOP run is active (lock: …)` | a second mutating run | wait for the first; the lock frees itself when the process ends |
| `profile <path>: <problem>` / `<path>: invalid TOML: …` | the profile does not validate | fix the named key (`data/profile.template.toml` documents every key); exit 1 |
| `refusing to write dotfiles whose diff was not shown (D10)` / `<dotfile>: rendering violates D8/D18, not deployed` | dotfile safety gates | run `linop dotfiles diff` first; do not edit `configs/` by hand-substitution |
| `found 'BEGIN' without 'END': the managed block is damaged — fix it by hand` | a FAI_LinOP block in a shell / config file was edited | repair the markers, run again |
| `<module>: unsupported here — …` | the module's `validate()` rejects this distro, desktop or hardware | read the reason; the module is skipped |
| `<module>: verification failed: <check> …` | an action ran but its read-back differs | look at the log; re-run is idempotent |
| `Live system detected: every change is lost at the next reboot.` | live USB / ISO | install first |
| no snapshot taken | no Snapper / Timeshift / Btrfs `/.snapshots` (the reason is printed) | nothing to fix: every changed file has a per-file backup in `runs/<run-id>/backup/`, and the journal drives rollback (D6) |
| `The newest run <id> was interrupted: linop resume continues it.` | the previous run did not finish | `linop resume` (menu 9); a plain `linop apply` also continues it |
| ``The newest run <id> was interrupted: `linop rollback` continues it.`` / `partly rolled back by <run>` in `linop runs` | a rollback failed or was interrupted half-way | run `linop rollback` again: it undoes only the steps that are left |
| `<file>: changed since the earlier rollback — kept` | you changed the file between two rollback attempts | nothing was overwritten; the original is in `runs/<run-id>/backup/` when you want it back by hand |
| a run is missing in `linop runs`, or `linop rollback` names an older run | before 4.7.1, plain `linop` and `linop -m` wrote no journal | answer no; copy the file you want back from `runs/<run-id>/backup/` by hand (the newest folders are the newest runs). Runs made with 4.7.1 or later are listed |
| `PKGBUILD changed since the review — run again` | the AUR text is not the one you read (or it could not be shown / read; the reason follows in brackets); that package was not built, everything else went on | run `linop` again, read the new PKGBUILD and answer |
| `still running after its timeout, could not be stopped: process …` | a command ran into its time limit and one of its processes could not be stopped | look at it with `ps -p <number>`; end it by hand or restart before the next run |
| `dconf dump / is empty: no backup of your settings, nothing loaded` / `… does not read back as written: no backup, nothing loaded` | the GNOME settings could not be backed up | nothing was changed; run it inside your desktop session and check the free disk space, then run again |
| `run <id> not found (see linop runs)` | wrong id | `linop runs` |
| `rollback refused: …` / `restored copy of … does not match its backup; original left untouched` | a backup failed its sha256 check | nothing was overwritten; restore that file by hand from `runs/<id>/backup/` |
| `N package install(s) were NOT rolled back (D6): remove them by hand …` | expected: rollback never claims package removal | remove them with your package manager |
| `Smart Factory Reset needs the typed confirmation: without a terminal pass --confirm CLEAN.` | `linop reset` without a terminal | `linop reset --confirm CLEAN`, after `linop --dry-run reset` |
| `unknown dotfile 'x' (known: …)` | wrong name for `linop dotfiles` | use one of the names in the message |
| `refused broad command (…)` / `refused: …` | a removal was too broad or touched a protected package | the protected list is not overridable; remove explicitly by hand if you are sure |

Monitors, GPU, desktop settings and gaming are NOT TESTED outside the owner's machine ([`COMPATIBILITY_MATRIX.md`](COMPATIBILITY_MATRIX.md));
if one misbehaves, `linop rollback` restores the files and `linop check -v` shows what was detected. Report with the run id and the log file.
Gaming, monitor setup, Hyprland and the security modules (firewall, hardening, SSH, scans) are Deferred (D38): `linop` does not run them.

## The screen is corrupted now and then

What is known:

- A read-only inventory of 2026-12-11 found no display, driver, kernel or sysctl change made by FAI_LinOP on the
  machine that shows it ([`PROGRESS.md`](PROGRESS.md), "v4.1.0 — 1.1").
- The cause was not found. FAI_LinOP names none and does not try to repair it: it does not install, change or remove
  graphics drivers (D38).

When it happens:

1. Note the time.
2. Save a report. It reads only, and writes nothing but its own file:

   ```bash
   linop check --report
   ```

3. Do the same at a time when the screen is fine.
4. Compare the section "Display errors in the kernel log" of the two files. It counts the known kinds of kernel
   messages (NVIDIA Xid numbers, NVIDIA memory errors, amdgpu ring timeouts and resets, flip timeouts) for this boot and
   the four before it:

   ```bash
   grep -A 6 "Display errors" ~/.local/state/linop/reports/*.txt
   ```

A count next to the time you noted is a lead for a bug report to the driver's or the distribution's own tracker, not a
proof of the cause. `none` means that no known kind was logged, not that nothing is wrong. `not readable` means that
your user may not read the kernel log; FAI_LinOP does not ask for sudo to read it.

The report holds no user name, host name, home path, serial number or network address, and no kernel line itself. Read
it once before you share it.
