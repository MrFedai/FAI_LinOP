"""GNOME debloat module ``debloat.gnome`` (DBL-001 ArCoN F18, DBL-003 protected set, DBL-004 pipeline).

The catalogue is the ``debloat`` group of ``data/packages.toml`` (gnome-tour, gnome-weather, gnome-maps,
gnome-contacts, gnome-music, epiphany — the v2.5 list), mapped per distro; a missing mapping is reported, never
guessed. ONE checklist (D38 d): only the entries installed here and not protected are listed, nothing is ticked by
default — nothing is removed because it looks unused, only what the user ticks. No such entry = the staged flow
passes the module over. The plan names every package that goes, incl. the dependency impact, and refuses protected
packages (``debloat/protected.py``).

Saved answer: ``["debloat.gnome"] remove = [ids]``. Older profiles hold one boolean per app (``<id> = true``); they
are read as the ticks until ``remove`` is saved, and are never deleted.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rich.markup import escape
from rich.prompt import Prompt

from fai_linop.apps.checklist import parse_numbers
from fai_linop.apps.install import PickerQuestion
from fai_linop.core.module import Check, Context, Plan, Problem, Question
from fai_linop.core.profile import Profile
from fai_linop.debloat.base import RemovalModule, add_removal, plan_removal, verify_removed
from fai_linop.debloat.protected import protected_set
from fai_linop.fonts.manager import package_manager, unsupported_family
from fai_linop.package.mapping import Catalog
from fai_linop.ui import keys
from fai_linop.ui.keys import question_text

MODULE_ID = "debloat.gnome"
GROUP = "debloat"
REMOVABLE = ("repo", "ppa", "copr", "aur")  # resolution methods removed through the native package manager
KEY = "remove"  # [debloat.gnome] remove = [logical ids]
TITLE = "Pick GNOME apps to remove"
NOTHING = "nothing to remove here"


def catalogue(catalog: Catalog | None = None) -> list[tuple[str, str]]:
    """(logical id, description) of the debloat catalogue, in table order."""
    catalog = catalog or Catalog.load()
    return [(pid, pkg.description) for pid, pkg in catalog.packages.items() if GROUP in pkg.groups]


def candidates(ctx: Context) -> list[tuple[str, str]]:
    """The catalogue entries that can be removed here: installed and not protected (read-only)."""
    if unsupported_family(ctx):
        return []
    entries = catalogue()
    pm = package_manager(ctx)
    names = {res.id: res.name for res in pm.resolve([pid for pid, _ in entries]) if res.method in REMOVABLE}
    present = set(pm.native.present_of(list(names.values()))) if names else set()
    if not present:
        return []
    protected = protected_set(ctx)
    return [(pid, desc) for pid, desc in entries if names.get(pid) in present and not protected.why(names[pid])]


def saved_selection(profile: Profile) -> list[str]:
    """The saved ticks: the ``remove`` list, else the per-app booleans of older profiles."""
    section = profile.section(MODULE_ID)
    value = section.get(KEY)
    if isinstance(value, list):
        return [str(v) for v in value]
    return [pid for pid, _ in catalogue() if section.get(pid) is True]


def app_picker(apps: list[tuple[str, str]]) -> Callable[[Any, Any, Any], list[str]]:
    """One checklist: ↑/↓ + Space on a terminal, else a numbered list (Enter keeps the shown selection). Saved
    ticks of apps that are not listed here (not installed / protected) stay in the answer."""

    def pick(console: Any, stream: Any, default: Any) -> list[str]:
        saved = [str(v) for v in default] if isinstance(default, list) else []
        ids = [pid for pid, _ in apps]
        hidden = [pid for pid in saved if pid not in ids]
        chosen = [pid for pid in ids if pid in saved]
        labels = [f"[bold]{escape(pid)}[/]: {escape(desc)}" for pid, desc in apps]
        if keys.interactive(console, stream):  # ↑/↓ + Space on a terminal (D37)
            marked = keys.pick_many(console, question_text(TITLE), labels,
                                    {i for i, pid in enumerate(ids) if pid in chosen})
            return [pid for i, pid in enumerate(ids) if i in marked] + hidden
        console.print(question_text(TITLE))
        for number, (pid, label) in enumerate(zip(ids, labels), start=1):
            mark = "[green]x[/]" if pid in chosen else " "
            console.print(f"  [{mark}] {number}) {label}", highlight=False)
        while True:
            text = Prompt.ask("Apps to remove (numbers such as 1 3-5, 'all', 'none'; Enter keeps the selection)",
                              default="", show_default=False, console=console, stream=stream).strip().lower()
            if not text:
                return chosen + hidden
            if text == "all":
                return ids + hidden
            if text == "none":
                return hidden
            numbers = parse_numbers(text, len(ids))
            if numbers:
                return [ids[n - 1] for n in numbers] + hidden
            console.print(f"Not understood: '{escape(text)}' (numbers 1-{len(ids)}, 'all' or 'none')", style="yellow")

    return pick


class GnomeDebloatModule(RemovalModule):
    id = MODULE_ID
    title = "GNOME debloat"
    ask = "Remove GNOME apps you do not use"
    summary = "pick from the installed GNOME extras; removals are not rolled back"
    order = 750
    menu = "debloat"
    reversible = False  # package removals are not rolled back (D6)
    features = ("DBL-001", "DBL-003", "DBL-004")

    def skip_reason(self, ctx: Context) -> str:
        if unsupported_family(ctx):  # validate() says why
            return ""
        return "" if candidates(ctx) else NOTHING

    def questions(self, ctx: Context) -> list[Question]:
        apps = candidates(ctx)
        if not apps:
            return []
        return [PickerQuestion(KEY, TITLE, kind="checklist", default=saved_selection(ctx.profile),
                               picker=app_picker(apps))]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        chosen = answers.get(KEY)
        if not isinstance(chosen, list):  # no question was asked (nothing listed here): the saved ticks
            chosen = saved_selection(ctx.profile)
        selected = [pid for pid, _ in catalogue() if pid in chosen]
        if not selected:
            reason = "nothing ticked — nothing is removed" if candidates(ctx) else NOTHING
            plan.notes.append(f"GNOME debloat: {reason}")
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
