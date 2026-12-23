"""Resume after interruption (REC-009, brief phase 10): driven by the journal, never by line numbers.

The interrupted run's journal says which modules completed and which steps of the interrupted module finished.
A resumed run (a new run, its journal names the run it continues) skips the completed modules, plans the
others again and drops the steps that already completed, so it starts at the first step that was STARTED
without being DONE. Planning again is what keeps resume safe: a module's plan only lists what still differs
from the wanted state, so a repeated run does not duplicate configuration or reinstall software.

The interrupted run may itself be a resume (v4.5.0, V4): its journal does not repeat the steps it skipped, so the
chain of runs it continues is read back (``resumes``) and their finished steps and modules are merged, oldest first.
No journal is rewritten. A missing or unreadable run, or a loop, ends the chain there.

v2.5 read ``~/.arcon_progress.log``, which nothing ever wrote — that bug is not ported (rule 2).
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from fai_linop.core.module import Plan
from fai_linop.core.state import COMPLETED, FAILED, MODULE, STARTED, Paths, RunState
from fai_linop.recovery.runs import INTERRUPTED, UNREADABLE, RunInfo, list_runs

RESUMABLE_FLOWS = ("staged", "batch", "overview")  # overview: interactive `linop` (D39)


@dataclass
class ResumePoint:
    run_id: str
    flow: str
    modules: list[str] = field(default_factory=list)  # what the interrupted run set out to do, in order
    completed: set[str] = field(default_factory=set)
    done_actions: dict[str, set[str]] = field(default_factory=dict)  # module -> step ids that completed
    current: str = ""  # module that was applying when the run stopped
    step: str = ""  # its first step STARTED without DONE ("" = it stopped between steps)

    # ------------------------------------------------- the flow's Resume hook
    def module_done(self, module_id: str) -> bool:
        return module_id in self.completed

    def trim(self, plan: Plan) -> Plan:
        """The plan without the steps the interrupted run already completed."""
        done = self.done_actions.get(plan.module_id, set())
        if not done or not any(a.id in done for a in plan.actions):
            return plan
        trimmed = copy.copy(plan)
        trimmed.actions = [a for a in plan.actions if a.id not in done]
        skipped = len(plan.actions) - len(trimmed.actions)
        trimmed.notes = [*plan.notes, f"resumed from run {self.run_id}: {skipped} completed step(s) skipped"]
        return trimmed

    # ------------------------------------------------------------- report
    def describe(self) -> str:
        where = f"{self.current} / {self.step}" if self.step else (self.current or "between modules")
        return (f"run {self.run_id} ({self.flow}) stopped at {where}; "
                f"{len(self.completed)} of {len(self.modules)} module(s) completed")

    @property
    def remaining(self) -> list[str]:
        return [m for m in self.modules if m not in self.completed]

    @classmethod
    def from_chain(cls, links: Sequence[RunInfo]) -> ResumePoint:
        """``links``: the interrupted run last, the runs it continued before it (``resume_chain``).

        Where it stopped and what it set out to do come from the last run; what is done comes from all of them, a
        later run winning: a step it started again counts only when it completed there. A run that was rolled back,
        even partly, counts for nothing: its modules are planned again."""
        run = links[-1]
        entries = [e for link in links if not link.rolled_back_by and not link.attempts for e in link.entries]
        modules = list(RunState.from_entries(run.entries).planned)
        completed = set(RunState.from_entries(entries).completed) & set(modules)
        current, step = _stopped_at(run.entries)
        return cls(run.id, run.flow, modules, completed, _done_actions(entries), current, step)


def _is_step(entry: dict[str, Any]) -> bool:
    """An apply step of a module (not the module's own entry, a verify check or a dry-run step)."""
    action = str(entry.get("action") or "")
    return bool(entry.get("module")) and action != MODULE and entry.get("phase") == "apply" \
        and not action.startswith("verify:") and not entry.get("dry_run")


def _done_actions(entries: list[dict[str, Any]]) -> dict[str, set[str]]:
    """module -> steps whose last word in ``entries`` is COMPLETED; one that failed or started after is tried again."""
    done: dict[str, set[str]] = {}
    for e in entries:
        if _is_step(e):
            steps = done.setdefault(str(e["module"]), set())
            (steps.add if e.get("status") == COMPLETED else steps.discard)(str(e.get("action") or ""))
    return done


def _stopped_at(entries: list[dict[str, Any]]) -> tuple[str, str]:
    """(module that was applying when the run stopped, its first step STARTED without an end); "" = none."""
    current = ""
    open_steps: dict[str, list[str]] = {}
    for e in entries:
        module, action, status = str(e.get("module") or ""), str(e.get("action") or ""), e.get("status")
        if module and action == MODULE:
            if status == STARTED and e.get("phase") == "apply":
                current = module
            elif status in (COMPLETED, FAILED) and current == module:
                current = ""
        elif _is_step(e):
            steps = open_steps.setdefault(module, [])
            if status != STARTED:
                if action in steps:
                    steps.remove(action)
            elif action not in steps:
                steps.append(action)
    return current, next(iter(open_steps.get(current, [])), "")


def resume_chain(run: RunInfo, runs: Sequence[RunInfo]) -> list[RunInfo]:
    """``run`` and every run it continued, oldest first; ends at a missing / unreadable run or at a loop."""
    by_id = {r.id: r for r in runs}
    links, seen = [run], {run.id}
    while links[-1].target:
        previous = by_id.get(links[-1].target)
        if previous is None or previous.id in seen or previous.flow not in RESUMABLE_FLOWS:  # unreadable: no flow
            break
        seen.add(previous.id)
        links.append(previous)
    return links[::-1]


def find_interrupted(paths: Paths, run_id: str | None = None,
                     runs: Sequence[RunInfo] | None = None) -> RunInfo | None:
    """The run to resume: ``run_id`` when given and interrupted; otherwise the newest staged / batch run, but
    only when that one is interrupted (an older interruption followed by a finished run is stale). Nothing older
    than an unreadable run is resumed. A resume attempt that preflight refused changed nothing, so it does not make
    the run it tried to continue stale. ``runs``: the list when the caller already read it."""
    runs = [r for r in (list_runs(paths) if runs is None else runs)
            if (r.flow in RESUMABLE_FLOWS or r.status == UNREADABLE) and not _refused_resume(r)]
    if run_id:
        run = next((r for r in runs if r.id == run_id), None)
        return run if run is not None and run.status == INTERRUPTED else None
    return runs[0] if runs and runs[0].status == INTERRUPTED else None


def _refused_resume(run: RunInfo) -> bool:
    return bool(run.target) and any(e.get("action") == "preflight" and e.get("status") == FAILED for e in run.entries)


def resume_point(run: RunInfo, runs: Sequence[RunInfo] = ()) -> ResumePoint:
    """Where to go on with ``run``; ``runs`` (every journaled run) lets a resume of a resume see the whole chain."""
    return ResumePoint.from_chain(resume_chain(run, runs))
