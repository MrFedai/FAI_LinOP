"""Shared pieces of the optimisation modules (M9).

- Paths: system files are read under ``ctx.facts["optimize.root"]`` (``/`` on a real system; tests point it into
  ``tmp_path``). Root-owned files are written by ``security/base.py`` ``write_file`` (verified backup first, then
  ``sudo install`` through the CommandRunner) and restored by its rollback.
- ``OptimizeModule``: the ordered step runner of ``security/base.py`` (journal, undo commands, first failure stops),
  no questions of its own (v4.1.1 405): the items of ``data/optimizations.toml`` that run are the saved profile
  answers (``["optimize.steps"] zram = false``), else the default; each item's first plan line says what it does
  and why (``<title>: <short> [Level]``).
- ``service_steps``: enable / start a unit only when it is not already, with the exact undo of what was changed.
"""

from __future__ import annotations

from functools import partial
from typing import Any

from fai_linop.core.module import Action, Context, Problem, Question
from fai_linop.core.paths import sys_path as _sys_path
from fai_linop.debloat.base import RemovalModule
from fai_linop.fonts.manager import unsupported_family
from fai_linop.optimize.catalog import Item, items_for
from fai_linop.security.base import Step, is_active, is_enabled

ROOT = "optimize.root"  # ctx.facts: system root ("/"; tests point it into tmp_path)
sys_path = partial(_sys_path, root_key=ROOT)  # sys_path(ctx, "/etc/…")


def hardware(ctx: Context) -> Any:
    return getattr(ctx.facts.get("system"), "hardware", None)


def unit_exists(ctx: Context, unit: str) -> bool:
    res = ctx.runner.run(["systemctl", "list-unit-files", unit, "--no-legend", "--no-pager"], mutating=False)
    return res.ok and unit in res.stdout


def service_steps(ctx: Context, step_id: str, unit: str, label: str, item: Item | None = None) -> list[Step]:
    """``enable --now`` when the unit is not enabled, ``start`` when enabled but inactive, nothing when both."""
    details = item.explain() if item else []
    if not is_enabled(ctx.runner, unit):
        return [Step(f"{step_id}.enable", f"Enable {label} ({unit})", kind="service",
                     argv=("systemctl", "enable", "--now", unit), sudo=True,
                     undo=(("systemctl", "disable", "--now", unit),), details=details)]
    if not is_active(ctx.runner, unit):
        return [Step(f"{step_id}.start", f"Start {label} ({unit})", kind="service", argv=("systemctl", "start", unit),
                     sudo=True, undo=(("systemctl", "stop", unit),), details=details)]
    return []


def describe(item: Item, actions: list[Action]) -> None:
    """The item's first plan line states its purpose; the technical line and the explanation stay in -v."""
    if not actions:
        return
    first = actions[0]
    explain = [line for line in item.explain() if line not in first.details]
    first.details = [first.description, *first.details, *explain]
    suffix = " (read-only)" if first.kind == "report" else ""
    first.description = f"{item.title}: {item.short} [{item.level.capitalize()}]{suffix}"
    for action in actions[1:]:  # restart / reload / start of the same item: one line per item (D30, v4.1.1 406)
        action.helper = True


class OptimizeModule(RemovalModule):
    menu = "optimize"

    def items(self) -> list[Item]:
        return items_for(self.id)

    def item_default(self, ctx: Context, item: Item) -> bool:
        return item.default

    def questions(self, ctx: Context) -> list[Question]:
        return []  # the module's yes/no is enough: its items are already approved (v4.1.1 405)

    def selected(self, ctx: Context, answers: dict[str, Any]) -> list[Item]:
        """The items to run: ``answers``, else the saved profile value, else the default."""
        saved = ctx.profile.section(self.profile_section)
        return [item for item in self.items()
                if answers.get(item.id, saved.get(item.id, self.item_default(ctx, item)))]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)
