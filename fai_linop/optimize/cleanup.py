"""Cleanup module ``optimize.cleanup`` (OPT-004, OPT-007, OPT-008; ArCoN F27 "Arch Cleanup" + F32).

No package is removed: the orphan step is gone (D38 f). A profile ``[cleanup] orphans`` is read and ignored;
``linop reset`` keeps its own orphan question. Rule 2 fix of the v2.5 behaviour (``pacman -Scc``):

- Package cache: keep the last 3 versions — ``paccache -rk3`` (pacman-contrib installed first when missing; skipped
  when ``paccache -dk3`` finds nothing), ``apt-get autoclean``, ``dnf clean packages``. Never ``pacman -Scc``.
- Leftovers: ``staging/`` folders of earlier runs (copies of files already installed; rollback uses the backups).
Defaults come from the profile ``[cleanup]`` table (``cache = "trim"``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fai_linop.core.module import Check, Context, Plan
from fai_linop.core.runner import failure_reason
from fai_linop.fonts.manager import package_manager
from fai_linop.optimize.base import OptimizeModule, describe
from fai_linop.optimize.catalog import Item
from fai_linop.package.base import run_with_progress
from fai_linop.package.pacman import PacmanProvider
from fai_linop.security.base import Outcome, Step, install_plan, resolvable


def _clean_with_progress(ctx: Context, step: Step) -> Outcome:
    """The cache cleaning command with a bar under the module's row (v4.3.2 K-4): the stage + elapsed time."""
    res = run_with_progress(ctx, step.argv, label="Cleaning the package cache", sudo=step.sudo,
                            mutating=step.mutating, timeout=step.timeout)
    return Outcome(res.ok, "" if res.ok else failure_reason(res), {"rc": res.returncode})

KEEP = 3  # cached versions kept per package (paccache default; downgrade path, D6)


def staging_dirs(ctx: Context) -> list[Path]:
    """``runs/<id>/staging`` of earlier runs (never the current run's)."""
    runs = ctx.paths.runs_dir
    if not runs.is_dir():
        return []
    return [d / "staging" for d in sorted(runs.iterdir())
            if d.is_dir() and d.name != ctx.journal.run_id and (d / "staging").is_dir()]


class CleanupModule(OptimizeModule):
    id = "optimize.cleanup"
    title = "System cleanup"
    ask = "Clean up the system"
    summary = "the package cache and staging files of earlier runs"
    order = 990  # last: after debloat and the other modules
    reversible = False
    features = ("OPT-004", "OPT-007", "OPT-008")

    def item_default(self, ctx: Context, item: Item) -> bool:
        if item.id == "cache":
            value = ctx.profile.setting("cleanup", "cache")
            return value == "trim" if isinstance(value, str) else item.default
        return item.default

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        for item in self.selected(ctx, answers):
            before = len(plan.actions)
            {"cache": self._cache, "temp": self._temp}[item.id](ctx, plan, item)
            describe(item, plan.actions[before:])
        return plan

    def _cache(self, ctx: Context, plan: Plan, item: Item) -> None:
        pm = package_manager(ctx)
        if isinstance(pm.native, PacmanProvider):
            if ctx.runner.which("paccache") is not None:
                probe = ctx.runner.run(["paccache", "-dk", str(KEEP)], mutating=False)
                if probe.ok and "no candidate packages found" in probe.stdout.lower():
                    plan.notes.append(f"package cache: nothing beyond the last {KEEP} versions — nothing to clean")
                    return
            else:
                ok, reason = resolvable(ctx, "pacman-contrib")
                if not ok:
                    plan.notes.append(f"package cache: paccache unavailable ({reason}); pacman -Scc is never used")
                    return
                sub = install_plan(ctx, self.id, ["pacman-contrib"])
                plan.actions += sub.actions
                plan.notes += sub.notes
            argv: tuple[str, ...] = ("paccache", f"-rk{KEEP}")
        else:
            argv = pm.native.clean_cache_argv(KEEP)
        plan.actions.append(Step("cleanup.cache", f"Clean the package cache, keep the last {KEEP} versions "
                                 f"({' '.join(argv)})", kind="command", reversible=False, argv=argv, sudo=True,
                                 details=item.explain(), run=_clean_with_progress))

    def _temp(self, ctx: Context, plan: Plan, item: Item) -> None:
        dirs = staging_dirs(ctx)
        if not dirs:
            plan.notes.append("leftovers: no staging folders from earlier runs")
            return
        plan.actions.append(Step(
            "cleanup.temp", f"Remove {len(dirs)} staging folder(s) of earlier FAI_LinOP runs", kind="command",
            reversible=False, argv=("rm", "-rf", "--", *(str(d) for d in dirs)),
            details=[*(str(d) for d in dirs), *item.explain()]))

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        checks: list[Check] = []
        if not ctx.dry_run:
            checks += [Check(f"removed:{d}", not d.exists()) for d in staging_dirs(ctx)
                       if any(a.id == "cleanup.temp" and str(d) in a.argv for a in plan.actions)]
        return checks
