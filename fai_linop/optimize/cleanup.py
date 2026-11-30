"""Cleanup module ``optimize.cleanup`` (OPT-004, OPT-006, OPT-007, OPT-008; ArCoN F27 "Arch Cleanup" + F32).

Rule 2 fixes of the v2.5 behaviour (``pacman -Rns $(pacman -Qdtq)``, ``pacman -Scc``):

- Orphans: the package manager's read-only orphan query (``pacman -Qdtq``, ``apt-get -s autoremove``,
  ``dnf repoquery --unneeded``) gives a list; protected packages are filtered out (``debloat/protected.py``), the
  dependency impact is queried, the plan shows the whole list and the removal command names exactly those packages.
  The staged flow asks a second yes for that shown list (default no, v4.0.1); ``linop apply`` keeps its one
  confirmation. Never claimed reversible (D6); the reinstall command is printed.
- Package cache: keep the last 3 versions — ``paccache -rk3`` (pacman-contrib installed first when missing; skipped
  when ``paccache -dk3`` finds nothing), ``apt-get autoclean``, ``dnf clean packages``. Never ``pacman -Scc``.
- Leftovers: ``staging/`` folders of earlier runs (copies of files already installed; rollback uses the backups).
Defaults come from the profile ``[cleanup]`` table (``orphans``, ``cache = "trim"``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fai_linop.core.module import Check, Context, Plan
from fai_linop.debloat.base import add_removal, plan_removal, verify_removed
from fai_linop.debloat.protected import protected_set
from fai_linop.fonts.manager import package_manager
from fai_linop.optimize.base import OptimizeModule
from fai_linop.optimize.catalog import Item
from fai_linop.package.pacman import PacmanProvider
from fai_linop.security.base import Step, install_plan, resolvable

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
    order = 990  # last: after debloat and the other modules
    reversible = False
    features = ("OPT-004", "OPT-006", "OPT-007", "OPT-008")

    def item_default(self, ctx: Context, item: Item) -> bool:
        if item.id == "orphans":
            value = ctx.profile.setting("cleanup", "orphans")
            return bool(value) if isinstance(value, bool) else item.default
        if item.id == "cache":
            value = ctx.profile.setting("cleanup", "cache")
            return value == "trim" if isinstance(value, str) else item.default
        return item.default

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        items = {item.id: item for item in self.items()}
        if answers.get("orphans"):
            self._orphans(ctx, plan)
        if answers.get("cache"):
            self._cache(ctx, plan, items["cache"])
        if answers.get("temp"):
            self._temp(ctx, plan, items["temp"])
        return plan

    def _orphans(self, ctx: Context, plan: Plan) -> None:
        orphans = package_manager(ctx).native.orphans()
        if not orphans:
            plan.notes.append("orphans: none found — nothing to remove")
            return
        protected = protected_set(ctx)
        plan.notes.append(f"orphans found ({len(orphans)}): {' '.join(orphans)}")
        add_removal(ctx, plan, "cleanup.orphans", "orphan packages", plan_removal(ctx, orphans, protected))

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
                                 details=item.explain()))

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
        checks = verify_removed(ctx, plan.actions)
        if not ctx.dry_run:
            checks += [Check(f"removed:{d}", not d.exists()) for d in staging_dirs(ctx)
                       if any(a.id == "cleanup.temp" and str(d) in a.argv for a in plan.actions)]
        return checks
