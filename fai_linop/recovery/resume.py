"""Resume after interruption (REC-009, brief phase 10): driven by the journal, never by line numbers.

The interrupted run's journal says which modules completed and which steps of the interrupted module finished.
A resumed run (a new run, its journal names the run it continues) skips the completed modules, plans the
others again and drops the steps that already completed, so it starts at the first step that was STARTED
without being DONE. Planning again is what keeps resume safe: a module's plan only lists what still differs
from the wanted state, so a repeated run does not duplicate configuration or reinstall software.

v2.5 read ``~/.arcon_progress.log``, which nothing ever wrote — that bug is not ported (rule 2).
"""

from __future__ import annotations

import copy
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
    def from_entries(cls, run_id: str, flow: str, entries: list[dict[str, Any]]) -> ResumePoint:
        state = RunState.from_entries(entries)
        point = cls(run_id, flow, modules=list(state.planned), completed=set(state.completed))
        open_steps: dict[str, list[str]] = {}
        for e in entries:
            module, action, status = str(e.get("module") or ""), str(e.get("action") or ""), e.get("status")
            if not module:
                continue
            if action == MODULE:
                if status == STARTED and e.get("phase") == "apply":
                    point.current = module
                elif status in (COMPLETED, FAILED) and point.current == module:
                    point.current = ""
                continue
            if e.get("phase") != "apply" or action.startswith("verify:") or e.get("dry_run"):
                continue
            steps = open_steps.setdefault(module, [])
            if status == STARTED:
                if action not in steps:
                    steps.append(action)
            else:
                if action in steps:
                    steps.remove(action)
                if status == COMPLETED:
                    point.done_actions.setdefault(module, set()).add(action)
                else:  # a failed step is tried again
                    point.done_actions.get(module, set()).discard(action)
        if point.current:
            point.step = next(iter(open_steps.get(point.current, [])), "")
        return point


def find_interrupted(paths: Paths, run_id: str | None = None) -> RunInfo | None:
    """The run to resume: ``run_id`` when given and interrupted; otherwise the newest staged / batch run, but
    only when that one is interrupted (an older interruption followed by a finished run is stale). Nothing older
    than an unreadable run is resumed. A resume attempt that preflight refused changed nothing, so it does not make
    the run it tried to continue stale."""
    runs = [r for r in list_runs(paths)
            if (r.flow in RESUMABLE_FLOWS or r.status == UNREADABLE) and not _refused_resume(r)]
    if run_id:
        run = next((r for r in runs if r.id == run_id), None)
        return run if run is not None and run.status == INTERRUPTED else None
    return runs[0] if runs and runs[0].status == INTERRUPTED else None


def _refused_resume(run: RunInfo) -> bool:
    return bool(run.target) and any(e.get("action") == "preflight" and e.get("status") == FAILED for e in run.entries)


def resume_point(run: RunInfo) -> ResumePoint:
    return ResumePoint.from_entries(run.id, run.flow, run.entries)
