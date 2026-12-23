"""`linop runs`: every run FAI_LinOP journaled (D6), newest first, with its status read from the journal.

A run is ``completed`` / ``failed`` when its final run entry exists, ``aborted`` when it was not confirmed,
``interrupted`` when the journal stops before the end (killed, power loss) — the case `linop resume` continues.
A run whose journal cannot be read at all is ``unreadable``: listed, never resumed.
A failed run whose failed modules all did part of their work is shown as ``partial`` (journal field ``partial``,
v4.5.0; an older journal does not have it and reads ``failed``).
Rollback runs say which run they undid; a run that was rolled back says by which run, and one whose rollback failed
or was interrupted says "partly rolled back": `linop rollback` goes on with it (V6).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fai_linop.core.journal import read_journal
from fai_linop.core.state import COMPLETED, FAILED, MODULE, RUN, SKIPPED, STARTED, Paths, RunState

INTERRUPTED, ABORTED, EMPTY, UNREADABLE = "interrupted", "aborted", "empty", "unreadable"
ROLLBACK = "rollback"  # `flow` value of a rollback run
_LOG = logging.getLogger(__name__)


@dataclass
class RunInfo:
    id: str
    started: str = ""
    flow: str = ""  # staged | batch | rollback | reset | dotfiles ("" = not recorded)
    modules: list[str] = field(default_factory=list)
    status: str = EMPTY
    target: str = ""  # rollback: the run it undid; resume: the run it continued
    rolled_back_by: str = ""
    entries: list[dict[str, Any]] = field(default_factory=list, repr=False)
    partial: bool = False  # failed, but every failed module did part of its work (V5); ``status`` stays "failed"
    attempts: list[RunInfo] = field(default_factory=list, repr=False)  # its unfinished rollbacks, oldest first

    @property
    def partly_rolled_back_by(self) -> str:
        """The latest rollback that failed or was interrupted half-way (V6); "" = none, or finished since."""
        return self.attempts[-1].id if self.attempts and not self.rolled_back_by else ""

    @property
    def changed(self) -> bool:
        """True when the run applied something (a module reached apply, or a file / step was written)."""
        return any(e.get("phase") == "apply" and e.get("status") in (STARTED, COMPLETED) and not e.get("dry_run")
                   for e in self.entries)

    @property
    def date(self) -> str:
        return self.started.replace("T", " ")[:19] if self.started else self.id[:15]


def run_info(run_id: str, entries: list[dict[str, Any]]) -> RunInfo:
    info = RunInfo(run_id, entries=entries)
    if not entries:
        return info
    info.started = str(entries[0].get("ts", ""))
    start = next((e for e in entries if e.get("action") == RUN and e.get("status") == STARTED), None)
    end = next((e for e in reversed(entries) if e.get("action") == RUN and e.get("status") != STARTED), None)
    if start is not None:
        info.flow = str(start.get("flow", ""))
        info.target = str(start.get("target") or start.get("resumes") or "")
    state = RunState.from_entries(entries)
    info.modules = state.planned or sorted({str(e["module"]) for e in entries if e.get("module")})
    if end is not None:
        info.status = {COMPLETED: COMPLETED, SKIPPED: ABORTED}.get(str(end.get("status")), FAILED)
        last = {e.get("module"): e for e in entries if e.get("action") == MODULE}
        info.partial = info.status == FAILED and bool(state.failed) and all(
            last[m].get("partial") is True for m in state.failed)
    elif start is not None or open_steps(entries):
        info.status = INTERRUPTED
    else:  # a command without run entries (`linop dotfiles deploy`) whose every step closed
        info.status = COMPLETED
    return info


def open_steps(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """STARTED step entries without a later entry of another status for the same module + action."""
    pending: dict[tuple[Any, Any], dict[str, Any]] = {}
    for e in entries:
        key = (e.get("module"), e.get("action"))
        if e.get("action") in (RUN, MODULE):
            continue
        if e.get("status") == STARTED:
            pending[key] = e
        else:
            pending.pop(key, None)
    return list(pending.values())


def list_runs(paths: Paths) -> list[RunInfo]:
    """Every run directory with a journal, newest first (run ids are timestamped and sortable)."""
    root = paths.runs_dir
    if not root.is_dir():
        return []
    runs = [_read_run(d) for d in sorted(root.iterdir(), reverse=True) if (d / "journal.jsonl").is_file()]
    by_id = {r.id: r for r in runs}
    for run in reversed(runs):  # oldest first, so a later rollback wins
        if run.flow != ROLLBACK or run.target not in by_id:
            continue
        if run.status == COMPLETED:
            by_id[run.target].rolled_back_by = run.id
        elif run.status in (FAILED, INTERRUPTED) and any(
                e.get("action") == MODULE and e.get("phase") == ROLLBACK for e in run.entries):  # it reached a module
            by_id[run.target].attempts.append(run)
    return runs


def _read_run(directory: Path) -> RunInfo:
    """One damaged run never hides the others."""
    journal = directory / "journal.jsonl"
    try:
        return run_info(directory.name, read_journal(journal))
    except (ValueError, OSError) as exc:
        _LOG.warning("%s: unreadable journal: %s", journal, exc)
        return RunInfo(directory.name, status=UNREADABLE)


def load_run(paths: Paths, run_id: str) -> RunInfo | None:
    journal = paths.journal_file(run_id)
    if not Path(journal).is_file():
        return None
    return next((r for r in list_runs(paths) if r.id == run_id), None)
