# Changelog

All notable changes to FAI_LinOP. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Test labels follow
`CLAUDE.md` rule 3; see `docs/COMPATIBILITY_MATRIX.md` for what was actually run where.

## 1.0.0 — 2026-12-24

**Version numbers start again.** 1.0.0 is the same program as 4.7.1; only the number and the documents changed. It is newer than every 4.x release. 4.x is the old series and is not used again; its tags and releases were removed; the commits stay in `main`.

The latest fix, from 4.7.1: a run of plain `linop` or `linop -m NAME` writes its journal, so it can be rolled back and resumed. NATIVE TESTED on the owner's Ubuntu 26.04 laptop (2026-12-24): a plain `linop` run is listed, a rollback that failed half-way was finished by the next one, and both changed settings came back. NATIVE NOT TESTED: `linop resume`.

## 4.7.1 — 2026-12-24

One critical fix, found by the native checklist on the owner's Ubuntu 26.04 laptop. Evidence: unit tests (FakeRunner, `tmp_path`), `ci` job 2817 passed. NATIVE NOT TESTED: the fix itself; steps N5, N9 – N12 and N15 of `docs/TESTING.md` 3 are to be repeated.

### Fixed
- **A run of plain `linop` or `linop -m NAME` can be rolled back and resumed.** These runs wrote their file backups but no journal, so `linop runs` did not list them, `linop resume` could not continue them, `linop check --report` said "no run yet", and `linop rollback` offered an older run instead. `linop apply` and `linop menu` were not affected. The gap was there since `linop` started without a menu (2026-11-29), in every 4.x release.

### Known limits
- **Runs made by plain `linop` before 4.7.1 stay without a journal.** Their originals are in `~/.local/state/linop/runs/<run-id>/backup/` and are restored by hand; before you confirm `linop rollback`, check the date of the run it names.

## 4.7.0 — 2026-12-23

Evidence from the real machine: a report file, a short native checklist, and graphics drivers left completely alone. Evidence: unit tests (FakeRunner, `tmp_path`), `ci` job 2808 passed. NATIVE NOT TESTED: every change below; the owner's checklist (`docs/TESTING.md` 3) has no result yet.

### Added
- **`linop check --report`:** saves one text file with the system, the graphics cards and their driver version, known display errors in the kernel log (kind, code and count of the last five boots), the last real result of each module with its reason, and how far your dotfiles differ. No user name, host name, home path, serial number or network address; nothing is sent. With `--dry-run` it is only printed.
- **"The screen is corrupted now and then"** in `docs/TROUBLESHOOTING.md`: what is known, and how to compare two reports.

### Changed
- **Graphics drivers are never installed, whatever the profile says:** a driver named in `packages.extra` or in the custom list (for example `nvidia-open`) is reported in one line and left out; the profile line stays. Before, it was queued like any other package.
- **Graphics firmware is only reported.** Wi-Fi, Bluetooth and audio firmware is offered as before.
- **The native checklist is one pass of 15 steps** for Ubuntu 26.04 with one command and one expected result each; the rest moved to "Extra checks". The KDE Plasma / Xfce virtual machine list is postponed.

### Fixed
- **A file error no longer stops a rollback:** the module it happens in is marked failed, the others are still undone, and running `linop rollback` again does the rest.
- **A factory reset that did part of its work is recorded as partial.**
- **`linop check` no longer says "supported: supported distribution".**

### Security
- **Firmware lock (D41):** `update-grub` and `update-grub2` are refused in every form; FAI_LinOP runs neither.

## 4.6.0 — 2026-12-23

A consistent screen, documents that match it, isolated tests. No new feature, no new question. Evidence: unit tests (FakeRunner, `tmp_path`), `ci` job 2741 passed. NATIVE NOT TESTED: the changes below in a real terminal run.

### Changed
- **Flathub is asked once per run:** a "no" in Applications also holds at the summary, which names the apps it skips. The "no" is not saved; the next run may ask again.
- **After the Flathub "yes" only the new packages are printed** (`+ flatpak`), not the whole install line again.
- **The network check starts with your distribution's own server** (Arch, Debian, Ubuntu, Fedora), then `cloudflare.com`. Before, every distribution tried `archlinux.org` first.
- **The profile template has no `orphans` key any more:** FAI_LinOP does not remove orphans during setup. An older profile that has the key stays valid and keeps it.

### Fixed
- **A failed step says why:** the last error line stands next to the exit code (or "timed out", "not found"), on one terminal line; the log file keeps the full text.
- **The overview screen reads each module's questions once** when it opens, not twice.
- **Documents match the screen:** the example output in `docs/USAGE.md` is real 4.6.0 output; the test steps, `docs/INSTALL.md` and `setup.sh` describe the overview screen and the recommended ticks as they are since 4.4.0.
- **Tests no longer read the `/etc` of the machine they run on.**

## 4.5.0 — 2026-12-23

Safer runs and a safer way back: rollback, resume and command timeouts finish what they start. No new feature. Evidence: unit tests (FakeRunner, `tmp_path`; the timeout tests stop real child processes), `ci` job 2720 passed. NATIVE NOT TESTED: every change below on a real system.

### Changed
- **An unfinished rollback can be continued:** when `linop rollback` fails or is interrupted, running it again undoes only the steps that are left. A file you changed since the first attempt is kept and named. `linop runs` shows such a run as "partly rolled back by …", and `linop clean` keeps the unfinished attempt.
- **One snapshot instead of two:** when `optimize.snapshot` is the only module that changes something, the start-of-run snapshot is skipped (the reason is in the journal).
- **`linop runs` shows `partial`** for a run whose failed modules did part of their work.

### Fixed
- **AUR builds use the PKGBUILD you reviewed:** the text is read again right before the build (the clone's file for the helper itself). A package whose PKGBUILD changed, cannot be read or was never shown is left out and reported; the other packages and steps go on. With yay / paru this narrows the gap, it does not close it: the helper downloads the file once more itself. Only the PKGBUILD is compared, not the other files of the AUR repository.
- **Installed AUR packages no longer plan an AUR helper:** the helper was planned (and its build reviewed) even when every AUR package was already installed.
- **A timeout stops the whole command:** the processes a command started are stopped with it (TERM, then KILL after 5 seconds; those started through sudo while sudo still remembers the password). One that cannot be stopped is named in a warning.
- **Resuming a resumed run:** `linop resume` knows the finished steps of every earlier run in the chain, not only of the last one.
- **GNOME settings are loaded only after a verified backup:** when the `dconf` dump is empty or does not read back as written, nothing is reset or loaded and the module says why.
- **A failed mirror ranking no longer stops the upgrade** when a stale pacman lock is removed in the same run (Arch); the old mirrorlist comes back.
- **Desktop metapackages are protected on every desktop** (`gnome`, `plasma-meta`, `kde-standard`, `xfce4`, …), not only those of the running one.

### Security
- **Firmware lock (D41):** `grub-mkconfig -o` into `/boot` or `/efi` and `timedatectl set-time` are refused too; FAI_LinOP runs neither. `grub-mkconfig` that only prints stays free.

## 4.4.3 — 2026-12-22

Firmware lock, after the owner's audit question whether FAI_LinOP runs anything that could damage the BIOS: no command did, and the lock keeps it that way. Evidence: unit tests (FakeRunner; `tests/unit/test_firmware_lock.py`); dry run on Ubuntu 26.04 + GNOME (`linop plan` and the owner's `linop --dry-run`: no command refused). A real (non-dry) run with the lock: NATIVE NOT TESTED.

### Added
- **Firmware lock (D41):** a command that writes firmware, UEFI variables, the hardware clock, the boot loader, a partition table or a raw disk is refused before it runs, in dry run too; so are file commands that write or delete in `/sys/firmware`, `/boot`, `/efi` or `/dev`. FAI_LinOP ran no such command before; the lock keeps it that way. Package managers and the initramfs tools are not affected.

### Fixed
- **CPU microcode, `fwupd` and `os-prober` are protected packages:** the orphan cleanup of `linop reset` could remove them; `linop reset` and debloat now always keep them.

## 4.4.2 — 2026-12-13

Readable apply-stage reports and one install / update command, after the owner's first 4.4.1 run in a ~65-column terminal. Evidence: unit tests (FakeRunner, `tmp_path`; `tests/unit/test_report_rows.py` fixes the width at 60 / 65 / 40 columns), `ci` job 2308 passed; the install command was run against a missing, an outdated and a current clone (zsh + bash) and pasted into an interactive Oh-My-Zsh shell. NOT TESTED: the new report rows in a real terminal run (NATIVE).

### Fixed
- **Apply-stage report lines are one terminal line each:** label + value (`Boot`, `Memory`, `Packages`, `Optional`, `Services`, `Startup`; also Network, Disk and `linop -m review`), GiB and seconds with one decimal, `0 failed` green and a failure red; the log file is named once, last, and is never cut. The full sentences stay with `-v` and in the log file. Before, these lines wrapped onto two lines (D30).
- **"No start snapshot" line fits:** `! no start snapshot (Timeshift rsync is slow) · file backups` (60 characters, yellow, logged as a warning); it was cut mid-word with `…`.
- **Install command survives a paste into Zsh:** the README command used `;` right after the repository URL, which Oh-My-Zsh escapes to `\;` on paste — the clone was skipped and `git pull` ran in the home directory ("not a git repository"). The command now uses `&&` only.

### Changed
- **One command installs and updates (README, `docs/INSTALL.md`):** it clones when the `FAI_LinOP` folder is missing and runs `git pull --ff-only` when it exists (a second `git clone` stopped with "destination path already exists"); the pull never overwrites local edits.

## 4.4.1 — 2026-12-13

Speed fix after the owner's first 4.4.0 run (the overview took ~21 s to appear; v4.3.2: ~13 s). Measured on the owner's Ubuntu 26.04 laptop with `linop --dry-run` (numbered mode, quit at the screen / Start to the summary): screen ~21 s → ~3 s; cursor moves no longer re-run package queries. Evidence: unit tests (FakeRunner, `tmp_path`), `ci` job. NOT TESTED: a real terminal session with the arrow keys (redraw cost measured through the numbered form only), Arch / Fedora timing.

### Fixed
- **Remove apps list computed once per run:** the overview asked for the debloat candidates four times on opening and again on every redraw, each time simulating one removal per entry (`apt-get -s remove`, ~0.5 s each); the answer is now kept while the installed set is the same, and the simulations run side by side (read-only).
- **GPU names without waking devices:** the start-up header read every PCI device through `lspci`, which woke the sleeping NVIDIA GPU and nine other suspended devices (~3 s, and battery); names now come from hwdata's `pci.ids` file (`lspci` only when that file is missing).

## 4.4.0 — 2026-12-13

Recommended set on every start, one Zsh question, instant-only start snapshot (K-1 … K-8), owner 2026-12-13. Evidence: unit tests (FakeRunner, `tmp_path`), `ci` job 2295 passed. NOT TESTED: a real Timeshift / Btrfs snapshot, a real terminal.

### Changed
- **Start snapshot (K-1):** only an instant (copy-on-write) snapshot is taken at the start (Snapper, plain Btrfs, Timeshift in Btrfs mode); a Timeshift in rsync mode is skipped (mode from `timeshift.json` `btrfs_mode`, unreadable = rsync); one screen line. `optimize.snapshot` is off in the recommended set.
- **Overview (K-2, K-8):** opens with the recommended set on every run — ticks and the modules' own answers come from the set / catalog defaults, not the saved profile; the ★ row is `[x]` at open. `linop apply` / `plan` still read the saved profile.
- **"Checking this system…" (K-5):** no counter or module name (only with `-v`).
- **Recommended apps (K-3):** ★ = 8 apps; Timeshift leaves the star (stays in the catalog).
- **Oh-My-Zsh (K-6):** not ONE-WAY; rollback removes the `~/.oh-my-zsh` the run created, and the default plugins fetched into it; plugins into an existing folder and powerlevel10k stay ONE-WAY.

### Added
- **One Zsh theme question (K-3):** agnoster (default) · robbyrussell · bira · powerlevel10k · none = plain Zsh, no Oh-My-Zsh; the recommended set is Zsh + Oh-My-Zsh + agnoster.
- **Debloat recommended ticks (K-4, K-7):** 10 catalog entries carry `recommended = true`; the list opens with them ticked and a cyan `recommended` tag; the module stays off in the recommended set.

## 4.3.2 — 2026-12-13

Short output (K-1 … K-4), owner 2026-12-13. Evidence: unit tests (FakeRunner, `tmp_path`), `ci` job 2254 passed. NOT TESTED: live list on a real terminal, a real sudo prompt, the progress parsers against real tool output (apt / pacman / dnf / flatpak / Timeshift; formats are CANDIDATES), a 65-column NATIVE run. Report: `docs/PROGRESS.md`.

### Added
- **Ticked apply list (K-3):** live list on a terminal (`[ ]` pending, running with spinner + elapsed time, `✓` + short note such as `1 installed`, `✗` + one-line reason, `–` + reason); one line per module without a terminal; preflight is one line; the end is one count line + the failed modules, the results table only with `-v` and never in a dry run; the sudo password is taken before the list opens and an expired one pauses the list.
- **Progress on long steps (K-4):** `CommandRunner` streamed run (`on_line`); parsers for apt (`Status-Fd`), pacman, dnf, flatpak, AUR builds, Timeshift and git; the bar sits under the running module row; speed only when the tool prints one, remaining time from the percentage. Formats are candidates (native NOT TESTED).
- **KDE / Xfce keep the GNOME habits (D40):** window buttons, title-bar right-click, Alt + drag, night light 3700 K (KDE, sunset → sunrise), solid black wallpaper (KDE, D18 rule), native file manager preferences (Thunar Ctrl+D = trash; Dolphin preferences), font rendering, animations off, hot corner off (KDE), NumLock; values read from `gno.conf`.

### Changed
- **Short summary (K-1, K-2):** a file diff is one line per file (`+3 −7 lines`) in the summary and in `linop dotfiles diff | deploy | capture`, the full diff with `-v` and in the log; summary lines are cut with `…`; read-only reports are one line together; the system header is one line; optimisation reports are one short line each, the log path once at the end.
- dconf key list is not printed when more than 10 keys change (the action line counts them; `-v` and the log are full).
- The "no snapshot" line leaves the default screen (log + `-v`).
- `setup.sh` runs `uv run --quiet`; the first run prints one line `FAI_LinOP: preparing (first run) ...`.
- Docs: `linop install` help = the overview screen (D39); MIGRATION lists `security.tools` as deferred (10 deferred modules); RELEASE_NOTES carry a current 4.0 note.
- **List rows (`fai_linop/ui/keys.py`):** every checklist row is one terminal line — `[x]` / `[ ]`, name, one coloured level tag (safe, recommended, advanced), a short note; after the list one line `N of M selected` (names with `-v`).
- **Esc goes back:** in a list or a sub-screen Esc returns one screen and keeps the selection; on the overview screen it does nothing. Quit with `q` or Ctrl+C.
- The overview row "Remove apps" counts the candidates listed on this machine, not the catalog size.
- README shortened to the WinOP layout (194 → 66 lines); flow, command table, examples and deferred modules moved to `docs/USAGE.md`.
- `docs/COMPATIBILITY_MATRIX.md` follows v4.3.2: Deferred modules marked, rows for missing drivers, the overview screen, the end-of-run snapshot and the D40 settings; latest CI run 49096352091 (commit 3b6b6f9). No label was raised.
- `docs/TESTING.md` §4: VM checklist for the D40 settings in a KDE Plasma / XFCE session (not run yet).

### Fixed
- **XFCE keeps your own wallpaper (D18):** with no profile picture, a picture inside your home directory and a solid colour you chose are kept (`wallpaper: kept (yours)`); a picture that ships with the system is the distribution default and becomes solid black. Before, every backdrop was turned black. UNIT TESTED; NOT TESTED in an XFCE session.

## 4.3.1 — 2026-12-12

Owner rule K-1 (2026-12-12): the Flathub question (D38 g) belongs to the overview flow's summary stage. Evidence: unit tests (FakeRunner, `tmp_path`), `ci` job 2142 passed. NOT TESTED: a real run, container matrix, NATIVE. Report: `docs/PROGRESS.md`.

### Fixed
- **Flathub in the overview flow (`fai_linop/core/flow.py`):** when an app falls back to Flatpak and Flathub is not yet allowed, `linop` asks ONE `Add Flathub for N apps?` after the summary, before the PKGBUILD reviews and `Apply N modules?` — also when the Applications row was never opened (before: the Flatpak was skipped as "Flathub not approved" without a question). Yes → saved to the profile, the waiting modules are planned again and only their new lines are printed; no → each module reports the skipped names, the profile is unchanged. One question for every module; not asked when Flathub is already allowed. Dry run: not asked (like the PKGBUILD reviews), one line says what waits.
- The overview summary no longer prints a "skipped: Flathub not approved" note right before that question.

### Unchanged
- `linop -m NAME`, `linop menu`, `linop apply`, `linop plan`.

## 4.3.0 — 2026-12-12

D39 (owner 2026-12-12): one overview screen instead of module-by-module questions. Evidence: unit tests (FakeRunner, `tmp_path`); dry run on the orchestrator machine. NOT TESTED: arrow keys on a real terminal, a real run, container matrix, NATIVE. Report: `docs/PROGRESS.md`.

### Added
- **Overview screen (`fai_linop/ui/overview.py`):** `✔ Start — N selected`, `★ recommended settings` (`[x]` / `[~]`), one row per module; ↑/↓ + Space / Enter, numbered form without a terminal; a module that cannot apply is dim with a short reason; Snapshot follows Applications.
- **Recommended set in one place:** `fai_linop/data/recommended.toml` + `fai_linop/core/recommended.py`.
- **`OverviewFlow` (`fai_linop/core/flow.py`):** saves the selection, prints ONE summary with an attention block (overwrites, removals, ONE-WAY), shows AUR PKGBUILD reviews before the confirmation, asks ONE confirmation (default yes only when the attention block is empty), applies without further questions; stale-plan guard ("changed since the summary — run again"); journal flow name `overview` (resume knows it).
- **Summary dedupe:** the same file write / command is shown once, in the first module; a module left with nothing says "no new changes (shown above)".

### Changed
- `linop`, `linop install` and `linop --dry-run` open the overview screen (D39).
- `test_short_output`: helper-step expectation no longer depends on the host machine.

### Breaking / changed behaviour
- Interactive `linop` no longer asks module by module; use `linop -m NAME` or `linop menu` for the staged flow. `linop plan` / `apply` are unchanged.

## 4.2.0 — 2026-12-12

Owner rules K-1…K-8. Evidence: unit tests (FakeRunner, `tmp_path`) and CI; no real installs (rule 3). Report: `docs/PROGRESS.md`.

### Added
- **Timeshift is a recommended app (★ Essential, 9 recommended apps).**
- **`optimize.snapshot`:** last module of the run; takes ONE snapshot of the finished system (Timeshift sets itself up on the first run).
- **GNOME `System` app folder** in the grid, written on every distribution.
- **powerlevel10k:** a ready `~/.p10k.zsh` (FAI_LinOP template), no wizard; ASCII icons without a Nerd font.

### Changed
- **Fonts:** Terminator uses the current settings with JetBrains Mono 10; GNOME monospace is JetBrains Mono 11.
- **"Set up fonts?" is no longer asked:** each module installs the fonts of its own dotfiles; `linop -m fonts` stays.
- **"Review packages and services?" is no longer asked:** its four read-only reviews are report steps of `optimize.steps`.
- **Application list:** `Done` is first, the cursor starts on it, `[x]` is visible.
- **Debloat catalog:** 13 entries (7 new GNOME apps), none ticked; a candidate whose removal touches a protected package is not listed.

### Fixed
- **Speed test:** sends a `linop` User-Agent; an HTTP error reads "unavailable" instead of a speed.

## 4.1.2 — 2026-12-12

Audit fixes. Evidence: unit tests (FakeRunner, `tmp_path`) and CI; no real installs (rule 3). Report: `docs/PROGRESS.md`.

### Added
- **`linop clean`:** deletes old run folders; the last 20 runs stay and a run that rollback / resume still needs is never
  deleted. It prints the list and asks one `[y/N]`.

### Fixed
- **CI is green again:** `fonts-adwaita` is requested only on Ubuntu 26.04 (24.04 uses the fontconfig fallback);
  `setup-uv` is pinned to v10.4.2.
- **AUR PKGBUILD review is real (K-201):** the PKGBUILD is printed and "Build and install from the AUR?" is asked
  (default no); `linop apply` and `--yes` skip the AUR package.
- **Batch and dry runs:** `linop apply` no longer asks about a skipped module (and prints its reason); dry-run texts say "planned, would change N" and "would overwrite" and ask
  no second question (K-3).
- **Error paths:** an `OSError` in a module's `plan` / `detect` drops that module, not the run; Ctrl+C at a question no
  longer suggests resume; command runner rc 126, EOF at a prompt, a profile that is not UTF-8, the speed test and a
  network step timeout are handled.
- **Short questions:** the reset and Flathub confirmations follow D37 (short question, dim detail line).
- **Robustness:** a broken backup manifest line is skipped; an unreadable journal does not stop reset; BlackArch cleanup
  runs even when the strap step is dropped; `pgrep` failures count as "unknown" and no lock is deleted.
- **Packages:** the Flathub remote is added after Flatpak is installed; Debian `non-free-firmware` alone no longer counts as the `non-free` component; a failed dnf query is not "not in the
  repository"; Flatpak availability is one `remote-ls`; the `gnome` metapackage is protected from cleanup; reflector
  failing no longer stops the upgrade; `powerline-fonts` and `drivers.toml` names are checked by `verify_catalog`.
- **File permissions:** sudo restore uses one `install -m -o -g`; the dconf dump and reset backups are 0600.
- **Wallpaper comment and old preset names:** the owner profile comment matches D18 (`mode = "none"` keeps your own picture); a note explains that old preset
  names (essentials / media / cyber / remote / privacy / power) are read and ignored.
- **Cleanup:** dead code removed (`Item.question` / `detail` / `prompt` of the optimisation catalogue, unused helpers);
  one home-directory helper.

### Documentation
- `docs/ARCHITECTURE.md` and `COMPATIBILITY_MATRIX.md` follow the code (10 deferred modules, short questions, second
  confirmation rules, 11 application categories, one preset); README lists `linop clean`, the `recommended` preset and the
  short dconf diff; the profile template lists the `optimize.*` item keys; `docs/PROGRESS.md` is English.

### Changed
- **Install progress counts packages:** the applications bar shows packages (`3/7`), names the one being installed and
  shows the elapsed time on narrow terminals too. Flatpak apps are installed one command each, so the bar moves during
  long downloads; apt / dnf / pacman stay one command.
- **One application preset (owner 2026-12-11):** the apps screen shows one row, ★ `recommended` — exactly 8 apps
  (Google Chrome, Telegram, LibreOffice, Visual Studio Code, Vim, btop, Fastfetch, Proton VPN) — instead of
  "preset all" and the six D28 presets; numbered mode uses `r`. Older profiles naming essentials / media / cyber /
  remote / privacy / power load without error; the names stay in the file and are ignored; installed apps are never
  removed. The owner profile selects base + recommended.
- **Short GNOME key diff (owner 2026-12-11):** `desktop.gnome` prints one line per changed dconf key (a list shows only
  the items it gains / loses); the full diff with `-v` and always in the log file. File diffs (D10) are unchanged.

## v4.1.1: short questions and output, one application list, safer writes (2026-12-11)

Audit of v4.1.0 plus the owner's dry-run review (2026-12-11). Owner decisions: CLAUDE.md D37 (short questions), D18
(wallpaper rule, BlackArch folder, Chrome desktop name), D22 / D38 g (one Flathub yes), D38 h (`security.tools` Deferred).
Evidence: unit tests (FakeRunner, `tmp_path`; 1945 passed), dry runs on the owner's Ubuntu 26.04 machine; no real installs
and no real `sudo` (rule 3). Per-item reports: `docs/PROGRESS.md`.

### Changed
- **Short questions (D37):** a question line is at most 50 characters, one verb, no brackets or codes; what it does is one
  dim line before it. Questions whose answer cannot change the plan are no longer asked (login shell already set, Zsh theme
  without Oh-My-Zsh, fonts already in place). The second confirmation names what it confirms (`Overwrite ~/.zshrc?`).
- **Short output (D30):** by default a note is shown only when it needs attention (fallback, unsupported, skipped, needs
  your yes, failed), one line of at most 100 characters, once per run, without internal codes or repository paths;
  "already present" lines, helper steps (restart, reload) and full reasons only with `-v`. The log file keeps everything.
  Dry runs print no progress bar and say "would install". The package rollback note is one footnote under the summary.
- **One question per module:** System optimisation, System cleanup and the read-only review ask one yes/no; the steps come
  from the profile (else the catalogue default) and each plan line says what it does and why.
- **Application list:** a `preset all` row, a three-state box on every category (Space = the whole category, Enter = open
  it), numbered mode `p all` / `t <n>`; Google Chrome is ticked on a first run (data field, never base).
  (The `preset all` row was replaced in 4.1.2 by one `recommended` preset.)
- **`security.tools` is Deferred (D38 h):** its tools are optional apps of the Cybersecurity category; the flow has 21
  modules.
- **Flathub is asked once for every module (D38 g):** fonts, desktop, terminal and apps share the one yes saved in
  `approved_repos`; without it a Flatpak fallback is reported as needing your yes.
- **`configs/gno.conf` (owner-approved content edits):** removed `last-selected-power-profile` and settings that only repeat
  the default or do nothing on Wayland (`terminate:ctrl_alt_bksp`, `toolbar-*`); app folders also list the Flatpak desktop
  names; apps removed in D28 left the folders. New D18 substitutions: the `blackArch` folder only when BlackArch is
  selected; `google-chrome.desktop` → `com.google.Chrome.desktop` when only the Flatpak is installed.
- **Wallpaper (D18):** without a profile `wallpaper` setting, a wallpaper you chose is kept ("wallpaper: kept (yours)");
  only the distribution default becomes solid black.
- **Adwaita Sans / Mono** map to `fonts-adwaita` on Ubuntu (verified); other distributions keep the fontconfig fallback.
- Debian / Ubuntu upgrade uses `--with-new-pkgs` (never removes); a stale pacman lock is handled by `system.base`.

### Fixed
- **Failure reasons:** a failed command says why — "timed out after N s", "<program> not found" or "exit code N: <last
  stderr line>" — in package steps, fonts, wallpaper clone, sudo check, lspci and chsh; a failed step has its own line.
- **Write errors:** a read-only folder or full disk fails that file or module only (journal entry closed, no temporary file
  left, the next module runs) instead of a traceback; a missing or failed snapshot is shown in the summary (D6).
- **Root writes:** files for root (`/etc/pacman.conf`, repository files, sysctl, sshd) go to `sudo install` on stdin, no
  staging file the user could change during the password prompt; BlackArch `strap.sh` runs from a root-only copy that is
  hashed again before it runs.
- **Private state:** `~/.config/linop`, `~/.local/state/linop` and its runs, logs and backups are 0700, journals, logs and
  backup copies 0600 (existing folders are narrowed on start).
- Broken journal lines are skipped, a refused preflight is "failed", a failed `dconf load` keeps a way back;
  `wallpaper.repo` accepts only https / ssh / git@ addresses; BlackArch off → the cyber tools still install; the driver
  report is accurate; dead code removed.

### Removed
- `configs/scrn/` (ArCoN v2.5 wizard screenshots, unused; kept in tag `v2.5.0`).

### Notes
- CI: Ubuntu 26.04 is a required job; every job records the distribution version; `setup.sh` pins uv between bounds.
- NOT TESTED: real `sudo` paths (`install /dev/stdin`, BlackArch root copy), the new application list on a real terminal
  with ↑/↓, other distributions natively. The owner's native checklist is `docs/TESTING.md`.

## v4.1.0: no driver changes, risky modules out of the flow, debloat as one list (2026-12-11)

Owner decisions D38 (2026-12-08 / 2026-12-11): FAI_LinOP does not touch drivers, parts that could break the system leave the
staged flow, and the remaining steps get narrower. Evidence: unit tests (FakeRunner, `tmp_path`), dry runs on the owner's
Ubuntu 26.04 machine, CI container matrix; no real installs (rule 3). Per-item reports: `docs/PROGRESS.md`.

### Added
- **Missing drivers (`hardware.drivers`, D38 b):** right after Base system; finds devices with no kernel driver bound, firmware
  load failures, Wi-Fi without a phy and Bluetooth without a controller, maps them through `data/drivers.toml` to the firmware
  package of the distribution's own repository (Arch, Debian, Ubuntu, Fedora) and installs it after one yes. No driver is
  changed or removed, no repository is added, no DKMS, nothing downloaded; a device without a known package is reported.
  Passed over with "no missing driver" when nothing is missing. UNIT TESTED; native test is the owner's (D20).

### Changed
- **Nine modules are Deferred (D38 c / e):** `gaming.setup`, `gaming.drivers` (with the NVIDIA modeset step),
  `desktop.hyprland`, `display.monitors`, `security.firewall`, `security.hardening`, `security.ssh`, `security.hardened`,
  `security.scan` leave the staged flow, `linop menu`, `plan` / `apply` and `-m list`; `linop -m <name>` prints the reason and
  runs nothing. Code and tests are kept; saved profile answers are read, ignored and never deleted; `configs/hypr/` stays
  byte-identical (D8).
- **Debloat is one list (D38 d):** the installed, unprotected candidates in one checklist (↑/↓ + Space / Enter, numbered without
  a terminal), nothing ticked by default; no candidate = passed over. The package-removal confirmation (default no) stays.
- **No second upgrade, no orphan removal (D38 f):** `optimize.steps` drops its `update` step and `optimize.cleanup` its `orphans`
  step; `[cleanup] orphans` in a profile is ignored. `linop reset` keeps its own orphan question.
- **Flathub is asked once (D38 g):** `apps.install` adds the Flathub remote only after a yes (saved in `approved_repos`); without
  it the Flatpak apps are skipped and reported, native installs go on.
- **README:** "How a run works" — the flow chart in execution order, the per-module loop, real dry-run output, the Deferred table.

### Notes
- Read-only inventory of the owner's machine (item 1.1): FAI_LinOP's v4 runs changed fonts, terminal, shell and GNOME settings
  only; none of the Deferred modules changed anything there, and `~/.config/monitors.xml` was written by GNOME.

## v4.0.1: cross-distribution safety fixes and the ArCoN flow (2026-11-30)

Audit on Ubuntu 26.04.1 + NVIDIA 595 (owner, 2026-11-30): what works on Arch must not remove or break what Ubuntu, Debian or
Fedora ship. Evidence: unit tests (FakeRunner, `tmp_path`), `linop --dry-run`, CI container matrix; no real installs on the
audit machine (rule 3). Per-item reports: `docs/PROGRESS.md`.

### Added
- **ArCoN flow (D37):** `linop` starts at the first module (Base system) without a menu; terminal and shell are one numbered
  pick; lists use ↑/↓ + Space / Enter on a real terminal (numbered prompts without one); a closed list collapses to one line;
  `linop -m NAME` runs one module.
- **Applications (D37):** a preset holds only the recommended apps (★, top of each of the 11 categories); apps the distribution
  does not package are neither listed nor installed (log only).
- **GNOME:** Ubuntu with Yaru keeps the dark Yaru of the current accent colour (D18 #1); dock adds Telegram and Claude; Ctrl+D in
  Files moves the selection to the trash (`gio trash`, never a permanent delete); cursor size 24 (GNOME and Hyprland).

### Fixed
- **Package removal needs a second confirmation** in the staged flow (default no); `linop apply` keeps its one confirmation.
- **Dry run:** verification is not run, so a dry run never reports a failed check.
- **apt never removes another package** while installing (`--no-remove`); dnf / pacman are pinned by tests not to erase either.
- **GNOME theme:** where adw-gtk3 is neither installed nor installable (Debian, Ubuntu without Yaru), `gtk-theme` is deployed as
  GTK's built-in `Adwaita-dark` (D18 #1 addendum); the repo's `gno.conf` is unchanged (D8).
- **`linop reset`:** removes only packages FAI_LinOP's journals record as installed by it; an unknown dependency impact or one
  that touches a protected package removes nothing; every package to remove is shown before `CLEAN`.
- **Firewall:** ufw's state is read without sudo from `/etc/ufw/ufw.conf` and `/etc/default/ufw`; an unreadable policy plans no
  default-policy step (never "not installed").
- **firejail:** keeping snaps out of firejail removes only symbolic links to firejail; any other file is kept and reported.
- **Ubuntu safety:** NVIDIA stack, kernel headers and desktop metapackages are protected from cleanup / debloat; NVIDIA 560+
  counts as modeset on; MOK warning under Secure Boot; ufw sees `ssh.socket`; firecfg never wraps snap apps; apt removal never
  uses `--autoremove`; Debian / Ubuntu keep their SysRq value; the clipboard question is asked only where the extension installs.

### Not tested
- Native runs on Debian, Fedora, Arch and real hardware (GPU, monitors, firewall, firejail): owner checklist `docs/TESTING.md`.

## v4.0.0: FAI_LinOP rebuild (2026-11-29)

Full rebuild (D32, D33) of FAI_LinOP, itself the successor of ArCoN v2.5 (Bash) and FAI_LinOP v3.1.0 (earlier Python line,
tag `v3.1.0`). Milestones M0–M11 are done; M12 is this documentation. Version number and tag are set at release closing by
the owner. Per-milestone evidence: `docs/PROGRESS.md`.

### Added
- **Core (M1):** `CommandRunner` (dry run, FakeRunner, timeouts, sudo per command, secret masking; the only place that calls
  `subprocess`), module lifecycle (`detect / validate / questions / plan / apply / verify / rollback`) with an explicit registry,
  staged flow (D30) and batch flow, TOML profile (read with `tomllib`, written with `tomlkit`), JSON-lines journal,
  per-file backup with sha256, rich console + JSON-lines log, preflight (disk, network, sudo, speed), `linop` CLI with a numbered
  menu, `main.py`, `setup.sh` (thin bootstrap: uv from PyPI), CI (lint + unit on Python 3.11–3.13).
- **Detection (M2):** distro / family / support tier (derivatives experimental), session, hardware, GPU, monitors by EDID
  identity, virtualisation and live-system warning; `linop check` compatibility report.
- **Packages (M3):** providers for pacman, AUR helper (PKGBUILD review), apt (Debian + Ubuntu), dnf and Flatpak; per-distro
  mapping table (official / AUR / Flatpak / unavailable, never guessed); third-party repository isolation; `scripts/verify_catalog.py`.
- **Profile and dotfiles (M4):** profile schema and template, `profiles/mrfedai.toml`, D35 dependency resolver
  (package → Flatpak → fallback → unsupported report), dotfile manager (`dotfiles deploy / diff / capture`) with D18
  substitutions only, diff always shown, golden tests.
- **Terminal, fonts, Zsh (M5):** Terminator (byte-identical config), Kitty, Alacritty, GNOME Terminal, Zsh + Oh-My-Zsh + plugins
  by pinned `git clone`, Fish, Bash, Starship, font manager and FAI_LinOP's own fontconfig fallback file.
- **Desktops and monitors (M6a/M6b):** GNOME (dark theme, keybindings, app folders from `gno.conf`), optional Hyprland (own
  config only), KDE Plasma, XFCE and a generic fallback with manual instructions, portable shortcut model, wallpaper from an
  optional private repo (default solid black), monitor layout and best mode per monitor through Mutter, Hyprland, kscreen, xrandr (D13).
- **Applications (M7):** catalog with 12 categories and the D28 package groups, selection checklist, custom list, services.
- **Security (M8a):** tools, scans, firewall (ufw / firewalld), sysctl and SSH hardening drop-ins, OpenSnitch and USBGuard
  (typed confirmation), BlackArch (Arch only, ONE-WAY); everything opt-in (D23).
- **Gaming (M8b):** Steam, Lutris, Heroic, Wine, GameMode, MangoHud; detected GPU and confirmed drivers; no desktop coupling (D12).
- **Optimisation and debloat (M9):** leveled optimisation catalogue, cleanup with orphans listed first, GNOME debloat with
  dependency impact and protected packages.
- **Recovery (M10):** snapshot hook (Snapper / Timeshift / Btrfs), `linop runs`, `linop rollback`, `linop resume`,
  Smart Factory Reset (`linop reset`, D19).
- **Integration (M11):** container matrix in CI (Arch, Debian 13, Ubuntu 24.04, Ubuntu 26.04, Fedora): bootstrap, check,
  plan, real apply, second apply = no change, rollback, reset dry run, catalog check; `docs/TESTING.md`, honest
  `docs/COMPATIBILITY_MATRIX.md`.
- **Feature registry (D36):** `fai_linop/data/features.toml` (224 rows) with generated `docs/FEATURE_REGISTRY.md` and a no-drop test.
- **Documentation (M12):** README, install guide, troubleshooting, migration guide, release notes, final audit, architecture
  (SYS-050, SYS-051).

### Changed
- New CLI (D7): `linop [menu|plan|apply|check|dotfiles|runs|rollback|resume|reset]`; v2.5 / v3.1.0 commands are not compatible.
- Interaction is staged, one module at a time (D30); output is short by default, `-v` for tables.
- Package groups follow D28 (base always; essentials, media, cyber, remote, privacy, power); timeshift → recovery, ananicy-cpp → optimisation.
- Profile keys are module ids (`"terminal.zsh" = true`); see `docs/MIGRATION.md`.

### Removed
- Windows and macOS (D31): Linux only.
- Wallpapers from the public repo (D25); optional private repo `MrFedai/wallp`.
- Packages x11vnc, stacer, stirling-pdf, pinokio, flameshot, switcheroo (D28, reasons in the registry).
- v2.5 behaviours that were bugs or unsafe (rule 2): GPG wipe on every run, `pacman -Scc`, `dconf reset -f /`, config deletion
  that ignored the protected list.

### Deferred
- Hyprland third-party theme installers (Ax-Shell, HyDE, ML4W, JaKooLit) (D24, D16).
- README screenshots (SYS-047): the files in `configs/scrn/` show the ArCoN v2.5 wizard, so the README does not embed
  them; new ones come after the owner's native run.

### Known limitations
- GPU / NVIDIA, monitors, desktop sessions and gaming are NOT TESTED outside the owner's machine (D20); the owner's native
  checklist is in `docs/TESTING.md`.

[4.0.0]: https://github.com/MrFedai/FAI_LinOP/tree/dev
