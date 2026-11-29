"""GNOME debloat module ``debloat.gnome`` (DBL-001 ArCoN F18, DBL-003 protected set, DBL-004 pipeline).

The catalogue is the ``debloat`` group of ``data/packages.toml`` (gnome-tour, gnome-weather, gnome-maps,
gnome-contacts, gnome-music, epiphany — the v2.5 list), mapped per distro; a missing mapping is reported, never
guessed. Each entry is its own question and defaults to "no": nothing is removed because it looks unused, only
what the user ticks. Installed entries only (v2.5 checked ``pacman -Qs``); the plan names every package that goes,
incl. the dependency impact, and refuses protected packages (``debloat/protected.py``).
"""

from __future__ import annotations

from typing import Any

from fai_linop.core.module import Check, Context, Plan, Problem, Question
from fai_linop.debloat.base import RemovalModule, add_removal, plan_removal, verify_removed
from fai_linop.debloat.protected import protected_set
from fai_linop.fonts.manager import package_manager, unsupported_family
from fai_linop.package.mapping import Catalog

GROUP = "debloat"
REMOVABLE = ("repo", "ppa", "copr", "aur")  # resolution methods removed through the native package manager


def catalogue(catalog: Catalog | None = None) -> list[tuple[str, str]]:
    """(logical id, description) of the debloat catalogue, in table order."""
    catalog = catalog or Catalog.load()
    return [(pid, pkg.description) for pid, pkg in catalog.packages.items() if GROUP in pkg.groups]


class GnomeDebloatModule(RemovalModule):
    id = "debloat.gnome"
    title = "GNOME debloat"
    order = 750
    menu = "debloat"
    reversible = False  # package removals are not rolled back (D6)
    features = ("DBL-001", "DBL-003", "DBL-004")

    def questions(self, ctx: Context) -> list[Question]:
        return [Question(pid, f"Remove {desc} ({pid})?", default=False) for pid, desc in catalogue()]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        selected = [pid for pid, _ in catalogue() if answers.get(pid)]
        if not selected:
            plan.notes.append("GNOME debloat: nothing ticked — nothing is removed")
            return plan
        pm = package_manager(ctx)
        names: list[str] = []
        for res in pm.resolve(selected):
            if res.method in REMOVABLE:
                names.append(res.name)
            else:
                plan.notes.append(f"{res.id}: no package to remove on {pm.column} ({res.reason or res.method}); "
                                  "reported, not guessed")
        present = pm.native.present_of(names) if names else []
        absent = [n for n in names if n not in present]
        if absent:
            plan.notes.append(f"not installed (nothing to do): {' '.join(absent)}")
        if not present:
            return plan
        protected = protected_set(ctx)
        plan.notes += [f"protected: {line}" for line in protected.detected]
        add_removal(ctx, plan, "debloat.remove", "GNOME apps", plan_removal(ctx, present, protected))
        return plan

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        return verify_removed(ctx, plan.actions)
