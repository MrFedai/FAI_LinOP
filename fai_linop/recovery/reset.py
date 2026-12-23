"""Smart Factory Reset (REC-001…REC-008, D19), `linop reset` and menu 9.

Intent kept from ArCoN v2.5 (``legacy/v2.5/setup.sh:157-284``): yes/no, then type ``CLEAN``; back up first; clean
the configuration of the application groups; optionally remove their packages and the orphans; optionally put the
login shell and the GNOME settings back. Restricted by D19 and rule 2:

* every path to delete and every package to remove is listed by name in the plan — config paths come only from
  ``CONFIG_PATHS`` (the v2.5 package → folder table); a package without an entry keeps its files: no
  ``~/.config/<pkg>`` guessing;
* the protected set (``debloat/protected.py`` ``protected_set`` + ``RESET_KEEP``, each kept name with its reason
  from ``ProtectedSet.why``) is enforced for packages AND configs: a protected package is never removed, its config
  never deleted, and protected orphans stay;
* only packages FAI_LinOP installed are removed: the native targets are the names its journals (every run) record
  as installed, intersected with what is installed now; a target installed by the distribution, a dependency or
  the user is listed as kept ("not installed by FAI_LinOP"), never removed. The removal itself is planned by
  ``debloat.base.plan_removal``: an unknown dependency impact, or one that would take a protected package, drops
  the whole native removal with the reason in the notes;
* a verified backup comes first: every file under the paths to delete (sha256, mode, owner — core/backup.py),
  ``dconf dump /`` through the CommandRunner and the list of packages to remove; one failed copy and nothing is
  deleted;
* the typed confirmation stays; without a terminal it must be given as ``--confirm CLEAN``, otherwise refused.
  Every package to remove (native, Flatpak, orphans) is shown by name before the word is asked; the reset never
  runs inside the staged flow, so its CLEAN is the one confirmation of its removals (no ``Action.removes`` prompt);
* NOT ported: ``dconf reset -f /`` (wiped every setting of every application) → only the keys FAI_LinOP set from
  ``configs/gno.conf`` are reset, each one named; config deletion that ignored the protected list.

Not a registered module: it never runs inside a full staged run or `linop apply`, and its answers are never
saved to the profile. It still follows the Module lifecycle (detect / validate / questions / plan / apply / verify /
rollback). ``reversible = False``: removed packages are not reinstalled by rollback (D6), files and dconf are.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import logging
import os
import shutil
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fai_linop.core.backup import BackupRecord
from fai_linop.core.errors import BackupError, LinopError
from fai_linop.core.module import Action, Check, Context, Module, ModuleResult, Plan, Problem, Question
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED, STARTED, private_open
from fai_linop.core.journal import read_journal
from fai_linop.core.runner import failure_reason
from fai_linop.debloat.base import plan_removal
from fai_linop.debloat.protected import ProtectedSet, broad_command, protected_set
from fai_linop.desktop.gnome import DUMP, GNO_DOTFILE, parse_keyfile
from fai_linop.dotfiles.deploy import REPO_ROOT
from fai_linop.fonts.manager import package_manager
from fai_linop.package.mapping import Catalog
from fai_linop.recovery.rollback import installed_names
from fai_linop.require.resolver import home_of

_LOG = logging.getLogger(__name__)
WORD = "CLEAN"
MODULE_ID = "recovery.reset"
# D28 application groups whose packages the reset targets (base is the system itself: never a target)
TARGET_GROUPS = ("essentials", "media", "cyber", "remote", "privacy", "power")
DCONF_DUMP_FILE = "dconf-dump.ini"
PACKAGES_FILE = "removed-packages.json"
LINKS_FILE = "symlinks.json"

# Never removed, their configs never deleted: the machine's protected set (debloat/protected.py — static per-family
# table, the D19 / v2.5 list setup.sh:185-198, running kernel, active desktop, display manager, login shell,
# current terminal) plus what a reset in particular must keep: the way back and FAI_LinOP itself.
RESET_KEEP: dict[str, tuple[str, ...]] = {
    "recovery tool (the way back)": ("timeshift", "snapper", "btrfs-progs"),
    "FAI_LinOP runtime": ("python", "python3", "git", "uv"),
    "display driver (D20: NVIDIA)": ("nvidia", "nvidia-dkms", "nvidia-open", "nvidia-open-dkms", "nvidia-utils"),
}

# Package (catalog id or ArCoN v2.5 name) -> config paths relative to $HOME (v2.5 setup.sh:200-235, explicit only).
CONFIG_PATHS: dict[str, tuple[str, ...]] = {
    "hyprland": (".config/hypr",),
    "hyprlock": (".config/hypr",),
    "waybar": (".config/waybar",),
    "kitty": (".config/kitty",),
    "alacritty": (".config/alacritty",),
    "neovim": (".config/nvim",),
    "vim": (".config/vim", ".vim"),
    "code": (".config/Code",),
    "google-chrome": (".config/google-chrome",),
    "discord": (".config/discord",),
    "wofi": (".config/wofi",),
    "dunst": (".config/dunst",),
    "mako": (".config/mako",),
    "ranger": (".config/ranger",),
    "terminator": (".config/terminator",),
    "rofi": (".config/rofi",),
    "cava": (".config/cava",),
    "fastfetch": (".config/fastfetch",),
    "btop": (".config/btop",),
}
# The shell part (v2.5 setup.sh:281): Oh-My-Zsh, .zshrc, Starship config — listed by name, backed up first.
SHELL_PATHS = (".oh-my-zsh", ".zshrc", ".config/starship.toml")


@dataclass
class ResetPlan(Plan):
    home: str = ""
    configs: list[str] = field(default_factory=list)  # absolute paths to delete (existing only)
    kept_configs: list[str] = field(default_factory=list)  # "path (package): reason"
    native: list[str] = field(default_factory=list)  # native package names to remove
    native_cmd: tuple[str, ...] = ()
    flatpaks: list[str] = field(default_factory=list)
    flatpak_cmd: tuple[str, ...] = ()
    orphans: list[str] = field(default_factory=list)
    orphan_cmd: tuple[str, ...] = ()
    protected: list[str] = field(default_factory=list)  # targets kept because protected
    not_ours: list[str] = field(default_factory=list)  # installed targets FAI_LinOP did not install: kept
    shell_paths: list[str] = field(default_factory=list)
    login_shell: str = ""  # current login shell when it is changed to bash ("" = unchanged)
    dconf_keys: list[str] = field(default_factory=list)  # "/org/gnome/…/key"

    @property
    def deleted_paths(self) -> list[str]:
        return [*self.configs, *self.shell_paths]


# ===================================================================== pure helpers
def reset_protected(ctx: Context) -> ProtectedSet:
    """The machine's protected set plus ``RESET_KEEP`` (a copy: the run's cached set stays as debloat built it)."""
    base = protected_set(ctx)
    pset = ProtectedSet(names=dict(base.names), prefixes=base.prefixes, detected=list(base.detected))
    for reason, names in RESET_KEEP.items():
        pset.add(names, reason)
    return pset


def why_protected(pset: ProtectedSet, *names: str) -> str | None:
    """The reason the first protected name of ``names`` is kept, or None when none is protected."""
    return next((reason for reason in (pset.why(n) for n in names if n) if reason), None)


def linop_installed(ctx: Context) -> set[str]:
    """Package names FAI_LinOP installed, from the journal of every run (``~/.local/state/linop/runs/*``)."""
    root = ctx.paths.runs_dir
    if not root.is_dir():
        return set()
    entries: list[dict[str, Any]] = []
    for run in sorted(root.iterdir()):
        if not (run / "journal.jsonl").is_file():
            continue
        try:
            entries += read_journal(run / "journal.jsonl")
        except OSError as exc:
            _LOG.warning("%s: journal unreadable, not counted (%s)", run.name, exc)
    return set(installed_names(entries, skip_module=MODULE_ID))


def config_paths_for(pid: str, v25: str = "") -> tuple[str, ...]:
    return CONFIG_PATHS.get(pid) or CONFIG_PATHS.get(v25) or ()


def gno_keys(text: str) -> list[str]:
    """Every dconf key configs/gno.conf sets, as ``/section/key`` (what the GNOME module applied)."""
    return [f"/{section}/{key}" for section, keys in parse_keyfile(text).items() for key in keys]


def files_under(path: Path) -> tuple[list[Path], list[Path]]:
    """(regular files, symlinks) under ``path`` (a file, a link or a folder); links are never followed."""
    if path.is_symlink():
        return [], [path]
    if path.is_file():
        return [path], []
    files: list[Path] = []
    links: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(path):
        base = Path(dirpath)
        for name in [*filenames, *dirnames]:
            item = base / name
            if item.is_symlink():
                links.append(item)
            elif item.is_file():
                files.append(item)
    return sorted(files), sorted(links)


def _within(path: Path, home: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(home.resolve(strict=False))
    except ValueError:
        return False
    return path.resolve(strict=False) != home.resolve(strict=False)


# ===================================================================== the module
class ResetModule(Module):
    id = MODULE_ID
    title = "Smart Factory Reset"
    features = ("REC-001", "REC-002", "REC-003", "REC-004", "REC-005", "REC-006", "REC-007", "REC-008")
    reversible = False  # removed packages are not reinstalled (D6); files and dconf keys are restored
    menu = ""  # menu 9 reaches it through the recovery menu (cli.py), never through a staged run

    def __init__(self, *, home: Path | None = None, gno_conf: Path | None = None) -> None:
        self.home = home
        self.gno_conf = gno_conf or REPO_ROOT / GNO_DOTFILE

    # ----------------------------------------------------------- lifecycle
    def detect(self, ctx: Context) -> dict[str, Any]:
        return {"dconf": ctx.runner.which("dconf") is not None, "user": getpass.getuser()}

    def questions(self, ctx: Context) -> list[Question]:
        return [
            Question("remove_packages", "Uninstall group packages?", default=False,
                     detail="the packages of the application groups"),
            Question("orphans", "Remove orphan packages?", default=False,
                     detail="packages nothing needs any more"),
            Question("shell_gnome", "Reset shell and GNOME keys?", default=False,
                     detail="login shell back to bash, and the GNOME keys FAI_LinOP set"),
        ]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        if answers.get("confirm") != WORD:
            return [Problem(f"typed confirmation missing: type {WORD} (or pass --confirm {WORD})")]
        return []

    def plan(self, ctx: Context, answers: dict[str, Any]) -> ResetPlan:
        home = self.home or home_of()
        plan = ResetPlan(self.id, home=str(home))
        targets = self._targets(ctx)
        pset = reset_protected(ctx)
        plan.notes += [f"detected: {line}" for line in pset.detected]
        self._plan_configs(plan, home, targets, pset)
        if answers.get("remove_packages"):
            self._plan_packages(ctx, plan, targets, pset)
        if answers.get("orphans"):
            self._plan_orphans(ctx, plan, pset)
        if answers.get("shell_gnome"):
            self._plan_shell(ctx, plan, home)
        self._actions(ctx, plan)
        return plan

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        assert isinstance(plan, ResetPlan)
        result = ModuleResult(self.id)
        if plan.empty:
            return result
        try:
            self._backup(ctx, plan)
        except LinopError as exc:  # verified backup first: nothing is deleted without it (D19)
            ctx.journal.record(self.id, "reset.backup", FAILED, kind="backup", phase="apply", message=str(exc))
            return ModuleResult(self.id, status=FAILED, failed=["reset.backup"],
                                messages=[f"backup failed, nothing deleted or removed: {exc}"])
        result.done.append("reset.backup")
        steps = (
            ("reset.configs", lambda: self._delete(ctx, plan.configs, "reset.configs")),
            ("reset.packages", lambda: self._command(ctx, "reset.packages", plan.native_cmd, plan.native)),
            ("reset.flatpaks", lambda: self._command(ctx, "reset.flatpaks", plan.flatpak_cmd, plan.flatpaks)),
            ("reset.orphans", lambda: self._command(ctx, "reset.orphans", plan.orphan_cmd, plan.orphans)),
            ("reset.shell", lambda: self._shell(ctx, plan)),
            ("reset.dconf", lambda: self._dconf(ctx, plan)),
        )
        planned = {a.id for a in plan.actions}
        for step, run in steps:
            if step not in planned:
                continue
            ok, message = run()
            (result.done if ok else result.failed).append(step)
            if message:
                result.messages.append(message)
        if plan.native or plan.flatpaks or plan.orphans:
            result.messages.append("removed packages are not reinstalled by rollback (D6); "
                                   f"the list is in {ctx.backup.root / PACKAGES_FILE}")
        if result.failed:
            result.status = FAILED if len(result.done) <= 1 else "partial"
        return result

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        assert isinstance(plan, ResetPlan)
        if ctx.dry_run:
            return []
        checks = [Check(f"deleted:{p}", not Path(p).exists() and not Path(p).is_symlink())
                  for p in plan.deleted_paths]
        if plan.native_cmd and plan.native:
            pm = ctx.facts.get("package_manager")
            still = pm.native.installed(plan.native) if pm is not None else set()
            checks.append(Check("packages-removed", not still, " ".join(sorted(still))))
        return checks

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        """Files back from the reset's verified backups (bytes, mode, owner), symlinks re-created, the dconf
        dump loaded again, the login shell put back. Removed packages are listed, never reinstalled (D6)."""
        result = ModuleResult(self.id)
        done = {e.get("action") for e in entries if e.get("status") == COMPLETED and e.get("phase") == "apply"}
        deleted = [Path(p) for e in entries if e.get("action") in ("reset.configs", "reset.shell")
                   and e.get("status") in (COMPLETED, FAILED) for p in e.get("paths", [])]
        for record in ctx.backup.records():
            if not any(Path(record.original) == d or d in Path(record.original).parents for d in deleted):
                continue
            if Path(record.original).exists():
                continue  # re-created since the reset: kept
            try:
                ctx.backup.restore(record)
                result.done.append(f"restore:{record.original}")
            except LinopError as exc:
                result.failed.append(f"restore:{record.original}")
                result.messages.append(str(exc))
        links_file = ctx.backup.root / LINKS_FILE
        if deleted and links_file.is_file():
            for link, target in json.loads(links_file.read_text(encoding="utf-8")).items():
                if not Path(link).exists() and not Path(link).is_symlink():
                    if not ctx.dry_run:
                        Path(link).parent.mkdir(parents=True, exist_ok=True)
                        os.symlink(target, link)
                    result.done.append(f"symlink:{link}")
        shell = next((e for e in entries if e.get("action") == "reset.shell" and e.get("status") == COMPLETED), None)
        if shell and shell.get("previous_shell"):
            res = ctx.runner.run(["chsh", "-s", shell["previous_shell"], shell.get("user", getpass.getuser())],
                                 sudo=True)
            (result.done if res.ok else result.failed).append("login-shell")
        if "reset.dconf" in done:
            dump = ctx.backup.root / DCONF_DUMP_FILE
            if dump.is_file():
                res = ctx.runner.run(["dconf", "load", "/"], input=dump.read_text(encoding="utf-8"))
                (result.done if res.ok else result.failed).append("dconf")
            else:
                result.failed.append("dconf")
                result.messages.append("dconf dump of the reset is missing — dconf keys not restored")
        removed = [n for e in entries if e.get("kind") == "package" and e.get("status") == COMPLETED
                   for n in e.get("packages", [])]
        if removed:
            result.messages.append(f"removed packages are NOT reinstalled (D6): {' '.join(removed)}")
        if result.failed:
            result.status = FAILED if not result.done else "partial"
        elif not result.done:
            result.status = SKIPPED
        return result

    # ------------------------------------------------------------ planning
    def _targets(self, ctx: Context) -> list[tuple[str, str]]:
        """(catalog id, v2.5 name) of every target: the application groups + the profile's own additions."""
        catalog = Catalog.load()
        ids = [pid for group in TARGET_GROUPS for pid in catalog.group(group)]
        profile = ctx.profile
        ids += list(profile.setting("packages", "extra") or [])
        ids += [v for v in (profile.setting("apps", k) for k in ("browser", "file_manager", "editor")) if v]
        out = []
        for pid in dict.fromkeys(ids):
            pkg = catalog.packages.get(pid)
            out.append((pid, pkg.v25 if pkg is not None else pid))
        return out

    def _plan_configs(self, plan: ResetPlan, home: Path, targets: Iterable[tuple[str, str]],
                      pset: ProtectedSet) -> None:
        for pid, v25 in targets:
            for rel in config_paths_for(pid, v25):
                path = home / rel
                if not (path.exists() or path.is_symlink()):
                    continue
                owners = [p for p, v in CONFIG_PATHS.items() if rel in v]
                reason = why_protected(pset, pid, v25, *owners)
                if reason:  # D19: the protected list covers configs too
                    entry = f"{path} ({pid}): protected ({reason}) — config kept"
                    if entry not in plan.kept_configs:
                        plan.kept_configs.append(entry)
                elif not _within(path, home):
                    plan.kept_configs.append(f"{path} ({pid}): resolves outside the home folder — kept")
                elif str(path) not in plan.configs:
                    plan.configs.append(str(path))

    def _plan_packages(self, ctx: Context, plan: ResetPlan, targets: list[tuple[str, str]],
                       pset: ProtectedSet) -> None:
        try:
            pm = package_manager(ctx)
        except LinopError as exc:
            plan.notes.append(f"packages: not removed here — {exc}")
            return
        native: list[str] = []
        flat: list[str] = []
        for (pid, v25), res in zip(targets, pm.resolve([t[0] for t in targets]), strict=True):
            reason = why_protected(pset, pid, v25, res.name)
            if reason:
                plan.protected.append(f"{pid} ({reason})")
            elif res.method in ("repo", "aur", "ppa", "copr"):
                native.append(res.name)
            elif res.method == "flatpak":
                flat.append(res.name)
        present = pm.native.present_of(native)
        ours = linop_installed(ctx) if present else set()
        plan.not_ours = [n for n in present if n not in ours]  # distribution / dependency / the user's: kept
        native = [n for n in present if n in ours]
        if native:
            removal = plan_removal(ctx, native, pset)
            plan.protected += [f"{n} ({reason})" for n, reason in removal.refused.items()]
            if removal.blocked:  # impact unknown or it would take a protected package: nothing native goes
                plan.notes.append(f"packages: {removal.blocked}")
                native = []
            else:
                native = list(removal.requested)
                plan.native_cmd = removal.argv
        plan.native = native
        plan.flatpaks = pm.flatpak.present_of(flat) if flat else []
        plan.flatpak_cmd = pm.flatpak.remove_argv(plan.flatpaks) if plan.flatpaks else ()

    def _plan_orphans(self, ctx: Context, plan: ResetPlan, pset: ProtectedSet) -> None:
        try:
            pm = package_manager(ctx)
        except LinopError as exc:
            plan.notes.append(f"orphans: not removed here — {exc}")
            return
        found = [n for n in pm.native.orphans() if n not in plan.native]
        allowed, refused = pset.split(found)
        plan.protected += [f"{n} (orphan, {reason})" for n, reason in refused.items()]
        plan.orphans = allowed
        plan.orphan_cmd = pm.native.remove_argv(plan.orphans) if plan.orphans else ()

    def _plan_shell(self, ctx: Context, plan: ResetPlan, home: Path) -> None:
        plan.shell_paths = [str(home / rel) for rel in SHELL_PATHS if (home / rel).exists() or (home / rel).is_symlink()]
        user = getpass.getuser()
        res = ctx.runner.run(["getent", "passwd", user], mutating=False)
        current = res.stdout.strip().split(":")[-1] if res.ok and res.stdout.strip() else os.environ.get("SHELL", "")
        if current and Path(current).name != "bash":
            plan.login_shell = current
        if ctx.runner.which("dconf") is None:
            plan.notes.append("GNOME: dconf is not installed — no GNOME keys to reset")
        elif self.gno_conf.is_file():
            plan.dconf_keys = gno_keys(self.gno_conf.read_text(encoding="utf-8"))

    def _actions(self, ctx: Context, plan: ResetPlan) -> None:
        backup_dir = ctx.backup.root
        if plan.protected:
            plan.notes.append("protected, never removed: " + ", ".join(plan.protected))
        plan.notes += [f"kept: {k}" for k in plan.kept_configs]
        plan.notes += [f"kept: {n}: not installed by FAI_LinOP" for n in plan.not_ours]
        changes = plan.configs or plan.native or plan.flatpaks or plan.orphans or plan.shell_paths or \
            plan.login_shell or plan.dconf_keys
        if not changes:
            return
        plan.actions.append(Action(
            "reset.backup", f"Back up {len(plan.deleted_paths)} path(s), `dconf dump /` and the package list into "
            f"{backup_dir} — verified before anything is deleted", kind="backup",
            details=[*plan.deleted_paths, "dconf dump /", PACKAGES_FILE]))
        if plan.configs:
            plan.actions.append(Action("reset.configs", f"Delete {len(plan.configs)} configuration path(s)",
                                       kind="file", details=list(plan.configs)))
        for step, names, cmd, label in (("reset.packages", plan.native, plan.native_cmd, "package(s)"),
                                        ("reset.flatpaks", plan.flatpaks, plan.flatpak_cmd, "Flatpak app(s)"),
                                        ("reset.orphans", plan.orphans, plan.orphan_cmd, "orphaned package(s)")):
            broad = broad_command(cmd) if names else None
            if broad:  # rule 2: never a blanket command, even if a provider produced one
                plan.notes.append(f"{step}: refused — {broad}")
            elif names:
                plan.actions.append(Action(step, f"Remove {len(names)} {label}: {cmd[0]}", kind="package",
                                           reversible=False, sudo=True, argv=cmd, details=list(names)))
                # details print only with -v: the names go into the notes so they are shown before CLEAN (D19)
                plan.notes.append(f"{label} to remove: {' '.join(names)}")
        if plan.shell_paths or plan.login_shell:
            details = list(plan.shell_paths)
            if plan.login_shell:
                details.append(f"login shell {plan.login_shell} -> /bin/bash")
            plan.actions.append(Action("reset.shell", "Reset the shell setup (Oh-My-Zsh, .zshrc, Starship config, "
                                       "login shell)", kind="file", details=details))
        if plan.dconf_keys:
            plan.actions.append(Action("reset.dconf", f"Reset {len(plan.dconf_keys)} dconf key(s) FAI_LinOP set from "
                                       "configs/gno.conf (not `dconf reset -f /`)", kind="dconf",
                                       details=list(plan.dconf_keys)))

    # ------------------------------------------------------------- applying
    def _backup(self, ctx: Context, plan: ResetPlan) -> None:
        journal = ctx.journal
        journal.record(self.id, "reset.backup", STARTED, kind="backup", phase="apply")
        records: list[BackupRecord] = []
        links: dict[str, str] = {}
        for raw in plan.deleted_paths:
            files, symlinks = files_under(Path(raw))
            records += [ctx.backup.backup(f) for f in files]
            links.update({str(link): os.readlink(link) for link in symlinks})
        dump_sha = ""
        if ctx.runner.which("dconf") is not None:
            dump = ctx.runner.run(DUMP, mutating=False)
            if not dump.ok:
                raise BackupError(f"`dconf dump /` failed ({failure_reason(dump)})")
            dump_sha = self._write(ctx, DCONF_DUMP_FILE, dump.stdout)
        self._write(ctx, PACKAGES_FILE, json.dumps({"native": plan.native, "flatpak": plan.flatpaks,
                                                    "orphans": plan.orphans}, indent=2))
        if links:
            self._write(ctx, LINKS_FILE, json.dumps(links, indent=2))
        problems = [] if ctx.dry_run else ctx.backup.verify_all(records)
        if problems:
            raise BackupError("; ".join(problems))
        journal.record(self.id, "reset.backup", COMPLETED, kind="backup", phase="apply", files=len(records),
                       links=len(links), dconf_dump=dump_sha or None, backup_dir=str(ctx.backup.root))

    def _write(self, ctx: Context, name: str, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if ctx.dry_run:
            return digest
        target = ctx.backup.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8", opener=private_open) as fh:
            fh.write(text)
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise BackupError(f"{target} does not read back as written")
        return digest

    def _delete(self, ctx: Context, paths: list[str], step: str) -> tuple[bool, str]:
        ctx.journal.record(self.id, step, STARTED, kind="file", phase="apply", paths=paths)
        failed = []
        for raw in paths:
            path = Path(raw)
            if ctx.dry_run:
                continue
            try:
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
            except OSError as exc:
                failed.append(f"{path}: {exc.strerror or exc}")
        status = FAILED if failed else COMPLETED
        ctx.journal.record(self.id, step, status, kind="file", phase="apply", paths=paths,
                           message="; ".join(failed) or None)
        return not failed, "; ".join(failed)

    def _command(self, ctx: Context, step: str, argv: tuple[str, ...], names: list[str]) -> tuple[bool, str]:
        ctx.journal.record(self.id, step, STARTED, kind="package", phase="apply", packages=names, reversible=False)
        res = ctx.runner.run(argv, sudo=True, timeout=3600)
        ctx.journal.record(self.id, step, COMPLETED if res.ok else FAILED, kind="package", phase="apply",
                           packages=names, rc=res.returncode, dry_run=res.dry_run or None)
        return res.ok, "" if res.ok else f"{step}: {argv[0]}: {failure_reason(res)}"

    def _shell(self, ctx: Context, plan: ResetPlan) -> tuple[bool, str]:
        user = getpass.getuser()
        ctx.journal.record(self.id, "reset.shell", STARTED, kind="file", phase="apply", paths=plan.shell_paths,
                           previous_shell=plan.login_shell or None, user=user)
        ok, message = True, ""
        if plan.login_shell:
            res = ctx.runner.run(["chsh", "-s", "/bin/bash", user], sudo=True)
            if not res.ok:
                ok, message = False, f"chsh: {failure_reason(res)}"
        for raw in plan.shell_paths:
            path = Path(raw)
            if ctx.dry_run:
                continue
            try:
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
            except OSError as exc:
                ok, message = False, f"{path}: {exc.strerror or exc}"
        ctx.journal.record(self.id, "reset.shell", COMPLETED if ok else FAILED, kind="file", phase="apply",
                           paths=plan.shell_paths, previous_shell=plan.login_shell or None, user=user,
                           message=message or None)
        return ok, message

    def _dconf(self, ctx: Context, plan: ResetPlan) -> tuple[bool, str]:
        ctx.journal.record(self.id, "reset.dconf", STARTED, kind="dconf", phase="apply", keys=len(plan.dconf_keys))
        failed = [key for key in plan.dconf_keys if not ctx.runner.run(["dconf", "reset", key]).ok]
        ctx.journal.record(self.id, "reset.dconf", FAILED if failed else COMPLETED, kind="dconf", phase="apply",
                           keys=len(plan.dconf_keys), failed_keys=failed or None)
        return not failed, f"dconf reset failed for {len(failed)} key(s)" if failed else ""
