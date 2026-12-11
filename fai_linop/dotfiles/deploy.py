"""Dotfile deploy (D8, D10, D11, D18, CFG-001): repo file -> D18 substitutions -> diff -> backup + journal -> write.

Rules enforced here:
  * the source of truth is the repo (``configs/``, D11); the rendered bytes differ from it only by D18
    (``substitute.check`` must pass, otherwise nothing is written);
  * a file whose content is already right is not written again (idempotent);
  * no existing file is overwritten unless its diff was shown (``show()``) and a verified backup of it was
    recorded in the journal first (D10); a file that changed since it was planned is not touched;
  * dry run shows everything and writes nothing (no backup, no journal file);
  * a symlinked target is never replaced (it belongs to another dotfile manager): reported instead.

``configs/gno.conf`` has no file target: the GNOME module loads its rendering with ``dconf load /`` after a
``dconf dump /`` backup (M6a, ARCHITECTURE §6). Its D18 rendering lives in ``substitute.render_gno``.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fai_linop.core.backup import BackupStore
from fai_linop.core.errors import BackupError, PlanError
from fai_linop.core.journal import Journal
from fai_linop.core.log import RunLog
from fai_linop.core.profile import Profile
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED, STARTED
from fai_linop.dotfiles.diff import CREATE, SAME, UPDATE, FileChange, read_bytes
from fai_linop.dotfiles.substitute import AXSHELL_COLORS, Inputs, Wallpaper, check, monitor_block, render

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE = "dotfiles"


@dataclass(frozen=True)
class Dotfile:
    name: str
    source: str  # relative to the repo root
    target: str | None  # relative to $HOME; None = not a file (gno.conf -> dconf, M6a)
    rule: str  # substitute.RULES key
    group: str  # terminal | hyprland | gnome


DOTFILES: tuple[Dotfile, ...] = (
    Dotfile("terminator", "configs/terminator/config", ".config/terminator/config", "verbatim", "terminal"),
    Dotfile("hyprland", "configs/hypr/hyprland.conf", ".config/hypr/hyprland.conf", "hyprland", "hyprland"),
    Dotfile("hypridle", "configs/hypr/hypridle.conf", ".config/hypr/hypridle.conf", "verbatim", "hyprland"),
    Dotfile("hyprlock", "configs/hypr/hyprlock.conf", ".config/hypr/hyprlock.conf", "hyprlock", "hyprland"),
    Dotfile("linop-colors", "configs/hypr/linop-colors.conf", ".config/hypr/linop-colors.conf", "verbatim",
            "hyprland"),
    Dotfile("gno", "configs/gno.conf", None, "gno", "gnome"),
)
FILE_DOTFILES = tuple(d.name for d in DOTFILES if d.target is not None)


def get(name: str) -> Dotfile:
    for d in DOTFILES:
        if d.name == name:
            return d
    raise PlanError(f"unknown dotfile '{name}' (known: {', '.join(d.name for d in DOTFILES)})")


def axshell_installed(home: Path) -> bool:
    return (home / AXSHELL_COLORS).is_file()


def inputs_from(profile: Profile, *, user: str, home: Path, monitors: Sequence[Any] = ()) -> Inputs:
    """D18 inputs from the profile (wallpaper, monitor layout) + detection (monitors) + the machine (Ax-Shell)."""
    wallpaper = Wallpaper(profile.setting("wallpaper", "mode"), profile.setting("wallpaper", "file"),
                          profile.setting("wallpaper", "options"))
    layout = profile.setting("display", "monitors")
    return Inputs(user=user, home=home, wallpaper=wallpaper, monitor_block=monitor_block(layout, monitors),
                  axshell=axshell_installed(home))


def selected(profile: Profile, home: Path) -> list[str]:
    """File dotfiles the profile's choices bring along (D26: owner = Terminator only; Hyprland is optional)."""
    names: list[str] = []
    if profile.setting("terminal", "emulator") == "terminator" or profile.module_enabled("terminal.terminator"):
        names.append("terminator")
    if profile.setting("desktop", "primary") == "hyprland" or profile.module_enabled("desktop.hyprland"):
        names += ["hyprland", "hypridle", "hyprlock"]
        if not axshell_installed(home):
            names.append("linop-colors")  # D18 #3
    return names


def render_dotfile(dotfile: Dotfile, inputs: Inputs, repo_root: Path = REPO_ROOT) -> bytes:
    """The bytes to deploy; refuses (PlanError) a rendering that differs from the repo by more than D18."""
    source = (repo_root / dotfile.source).read_bytes()
    rendered = render(dotfile.rule, source, inputs)
    problems = check(dotfile.rule, source, rendered, inputs=inputs)
    if problems:
        raise PlanError(f"{dotfile.name}: rendering violates D8/D18, not deployed: {'; '.join(problems[:3])}")
    return rendered


@dataclass
class DeployPlan:
    kind: str  # deploy | capture
    changes: list[FileChange] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    shown: bool = False

    @property
    def pending(self) -> list[FileChange]:
        return [c for c in self.changes if c.status != SAME]


@dataclass
class WriteResult:
    written: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


def plan_deploy(names: Iterable[str], inputs: Inputs, *, home: Path, repo_root: Path = REPO_ROOT) -> DeployPlan:
    plan = DeployPlan("deploy")
    for name in dict.fromkeys(names):
        d = get(name)
        if d.target is None:
            plan.notes.append(f"{d.name}: {d.source} is loaded with dconf by the GNOME module (M6a), not copied")
            continue
        target = home / d.target
        plan.changes.append(FileChange(d.name, target, render_dotfile(d, inputs, repo_root), read_bytes(target),
                                       f"live:~/{d.target}", f"repo:{d.source} (rendered)"))
    return plan


def show(plan: DeployPlan, log: RunLog, *, verbose: bool = False) -> None:
    """One line per file; the diff of every file that would be OVERWRITTEN is always shown (D10)."""
    detail = log.info if verbose else log.debug
    for note in plan.notes:
        log.info(note)
    for change in plan.changes:
        if change.status == SAME:
            detail(change.summary)
            continue
        log.info(change.summary)
        if change.status == UPDATE:
            log.info(change.diff.rstrip("\n"))
        else:  # a new file overwrites nothing: its full content only with -v
            detail(change.diff.rstrip("\n"))
    plan.shown = True


def sha256(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def write_atomic(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` through a temporary file in the same folder; keeps the old permission bits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.linop-tmp")
    try:
        tmp.write_bytes(data)
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o7777)
        os.replace(tmp, path)
    finally:  # a failed write (read-only folder, full disk) leaves no temporary file behind
        tmp.unlink(missing_ok=True)


def write_changes(plan: DeployPlan, *, journal: Journal, backup: BackupStore, dry_run: bool) -> WriteResult:
    """Apply a shown plan: backup + journal before every overwrite, verify after. Dry run writes nothing."""
    result = WriteResult()
    if plan.pending and not plan.shown:
        raise PlanError("refusing to write dotfiles whose diff was not shown (D10)")
    for change in plan.changes:
        action = f"{plan.kind}:{change.name}"
        if change.status == SAME:
            result.unchanged.append(change.name)
            continue
        if dry_run:
            continue
        reason = _refuse_reason(change)
        if reason:
            journal.record(MODULE, action, SKIPPED, kind="file", phase="apply", path=str(change.target),
                           message=reason)
            result.failed.append(change.name)
            result.messages.append(f"{change.name}: {reason}")
            continue
        copy = None
        if change.status == UPDATE:
            try:
                record = backup.backup(change.target)
            except BackupError as exc:
                journal.record(MODULE, action, FAILED, kind="file", phase="apply", path=str(change.target),
                               message=str(exc))
                result.failed.append(change.name)
                result.messages.append(f"{change.name}: not written — {exc}")
                continue
            copy = record.copy
        journal.record(MODULE, action, STARTED, kind="file", phase="apply", path=str(change.target),
                       before=sha256(change.old), after=sha256(change.new), backup=copy,
                       created=change.status == CREATE, reversible=True)
        try:
            write_atomic(change.target, change.new)
        except OSError as exc:  # read-only folder, full disk: this file fails, the others still run
            reason = exc.strerror or str(exc)
            journal.record(MODULE, action, FAILED, kind="file", phase="apply", path=str(change.target),
                           message=reason)
            result.failed.append(change.name)
            result.messages.append(f"{change.name}: not written — {reason}")
            continue
        if read_bytes(change.target) != change.new:
            journal.record(MODULE, action, FAILED, kind="file", phase="verify", path=str(change.target),
                           message="read-back does not match")
            result.failed.append(change.name)
            result.messages.append(f"{change.name}: written but the read-back does not match")
            continue
        journal.record(MODULE, action, COMPLETED, kind="file", phase="verify", path=str(change.target))
        result.written.append(change.name)
    return result


def _refuse_reason(change: FileChange) -> str:
    if change.target.is_symlink():
        return f"{change.target} is a symlink (managed elsewhere): not replaced"
    if read_bytes(change.target) != change.old:
        return f"{change.target} changed since the plan was shown: not touched, run again"
    return ""
