"""`linop clean` (v4.1.2 #202, owner K-202 / K-202b): trim the run state FAI_LinOP keeps in ``~/.local/state/linop``.

Every run leaves ``runs/<id>/`` (journal + per-file backups) and ``logs/<id>.jsonl``. The newest ``KEEP`` runs stay;
older ones are listed and deleted after ONE ``[y/N]`` (default no). A run that rollback or resume still needs is
never listed: an interrupted or unreadable run, the newest run that can be rolled back, and the run in progress.
The state folder is the user's own, so plain ``shutil.rmtree`` is used (no system command, no sudo).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from rich.table import Table

from fai_linop.core.errors import ExitCode
from fai_linop.core.flow import Interaction
from fai_linop.core.module import Context
from fai_linop.core.state import Paths
from fai_linop.recovery.commands import pick_target
from fai_linop.recovery.runs import INTERRUPTED, UNREADABLE, RunInfo, list_runs

KEEP = 20


@dataclass
class StaleRun:
    id: str
    date: str
    size: int
    paths: list[Path] = field(default_factory=list)


def tree_size(path: Path) -> int:
    if path.is_symlink() or path.is_file():
        try:
            return path.lstat().st_size
        except OSError:
            return 0
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def megabytes(size: int) -> str:
    return f"{size / (1024 * 1024):.1f} MB"


def protected_ids(runs: list[RunInfo]) -> set[str]:
    """Runs that rollback / resume may still use: never deleted."""
    keep = {r.id for r in runs if r.status in (INTERRUPTED, UNREADABLE)}
    newest_undoable = pick_target(runs, None)
    if newest_undoable is not None:
        keep.add(newest_undoable.id)
    # an unfinished rollback says what is left to undo and which files the user changed since (v4.5.0, V6)
    keep |= {attempt.id for r in runs if not r.rolled_back_by for attempt in r.attempts}
    return keep


def find_stale(paths: Paths, current: str = "", keep: int = KEEP) -> list[StaleRun]:
    """Runs to delete: everything beyond the newest ``keep`` that is not protected (newest first)."""
    root = paths.runs_dir
    dirs = sorted((d for d in root.iterdir() if d.is_dir() and not d.is_symlink()), key=lambda d: d.name,
                  reverse=True) if root.is_dir() else []
    ids = [d.name for d in dirs if d.name != current]
    if len(ids) <= keep:
        return []
    runs = list_runs(paths)
    spared = protected_ids(runs) | {current}
    dates = {r.id: r.date for r in runs}
    stale: list[StaleRun] = []
    for run_id in ids[keep:]:
        if run_id in spared:
            continue
        targets = [paths.run_dir(run_id)]
        if paths.log_file(run_id).exists():
            targets.append(paths.log_file(run_id))
        stale.append(StaleRun(run_id, dates.get(run_id) or run_id[:15], sum(tree_size(t) for t in targets), targets))
    oldest_kept = ids[min(keep, len(ids)) - 1]
    root_logs = paths.logs_dir
    if root_logs.is_dir():  # logs of commands that kept no run folder, older than every kept run
        known = {s.id for s in stale} | set(ids)
        for log in sorted(root_logs.glob("*.jsonl")):
            if log.stem < oldest_kept and log.stem not in known and log.stem != current:
                stale.append(StaleRun(log.stem, log.stem[:15], tree_size(log), [log]))
    return stale


def reclaimable(paths: Paths, current: str = "") -> tuple[int, int]:
    """(number of stale runs, bytes) — cheap enough for the one dim line at the start of a run."""
    stale = find_stale(paths, current)
    return len(stale), sum(s.size for s in stale)


def hint(ctx: Context) -> None:
    """One dim line at the start of `linop` / `linop apply` when more than ``KEEP`` runs piled up. Never asks."""
    try:
        count, size = reclaimable(ctx.paths, ctx.journal.run_id)
    except OSError:
        return
    if count:
        ctx.log.record("info", f"clean hint: {count} old run(s), {megabytes(size)}")
        ctx.log.console.print(f"linop clean frees {megabytes(size)}", style="dim", highlight=False)


def run_clean(ctx: Context, ui: Interaction, *, yes: bool = False) -> int:
    """`linop clean`: list what goes, ask once (default no), delete. A dry run only lists."""
    log = ctx.log
    stale = find_stale(ctx.paths, ctx.journal.run_id)
    if not stale:
        log.info(f"Nothing to clean: {KEEP} newest runs are kept, none older.")
        return int(ExitCode.OK)
    table = Table(title=f"Old runs ({len(stale)}, the {KEEP} newest and any run rollback / resume needs stay)")
    for column in ("Run id", "Date (UTC)", "Size"):
        table.add_column(column)
    for item in stale:
        table.add_row(item.id, item.date, megabytes(item.size))
    log.console.print(table)
    total = sum(s.size for s in stale)
    log.record("info", "clean", runs=[s.id for s in stale], bytes=total)
    if ctx.dry_run:
        log.info(f"Dry run: nothing deleted ({megabytes(total)} would be freed).")
        return int(ExitCode.OK)
    log.info(f"{megabytes(total)} would be freed.")
    if not yes and not ui.confirm(f"Delete {len(stale)} old runs?", False):  # D37: short, no brackets
        log.warning("Nothing deleted.")
        return int(ExitCode.OK)
    failed = 0
    for item in stale:
        for target in item.paths:
            try:
                shutil.rmtree(target) if target.is_dir() and not target.is_symlink() else target.unlink(missing_ok=True)
            except OSError as exc:
                failed += 1
                log.warning(f"{target}: not deleted ({exc.strerror or exc})")
    log.success(f"Deleted {len(stale) - failed} run(s), freed {megabytes(total)}.")
    return int(ExitCode.OK if not failed else ExitCode.PARTIAL)
