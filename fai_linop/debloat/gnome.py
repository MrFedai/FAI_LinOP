"""GNOME debloat module ``debloat.gnome`` (DBL-001 ArCoN F18, DBL-003 protected set, DBL-004 pipeline).

The catalogue is the ``debloat`` group of ``data/packages.toml`` (gnome-tour, gnome-weather, gnome-maps,
gnome-contacts, gnome-music, epiphany — the v2.5 list — plus sysprof, gnome-characters, gnome-clocks,
gnome-font-viewer, gnome-logs, baobab, seahorse; K-7), mapped per distro; a missing mapping is reported, never
guessed. ONE checklist (D38 d): only the entries installed here and not protected are listed; the entries marked
``recommended = true`` (K-4, K-7: all but seahorse, gnome-font-viewer, gnome-clocks) carry the ``recommended`` tag
and are ticked when nothing is saved (``default_selection``); a saved answer (an empty list too) always wins. Only
what is ticked is removed, and only when the module itself is ticked — it stays off in the recommended set
(``data/recommended.toml``), so the recommended run removes nothing by itself. No listed entry = the staged flow
passes the module over. The plan names every package that goes, incl. the dependency impact, and refuses protected
packages (``debloat/protected.py``).

Saved answer: ``["debloat.gnome"] remove = [ids]``. Older profiles hold one boolean per app (``<id> = true``); they
are read as the ticks until ``remove`` is saved, and are never deleted.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fai_linop.apps.install import PickerQuestion
from fai_linop.core.module import Check, Context, Plan, Problem, Question
from fai_linop.core.profile import Profile
from fai_linop.debloat.base import RemovalModule, add_removal, dependency_impact, plan_removal, verify_removed
from fai_linop.debloat.protected import protected_set
from fai_linop.fonts.manager import package_manager, unsupported_family
from fai_linop.package.mapping import Catalog
from fai_linop.ui import keys
from fai_linop.ui.keys import question_text
from fai_linop.ui.pick import pick_numbers

MODULE_ID = "debloat.gnome"
GROUP = "debloat"
IMPACT_WORKERS = 4  # removal simulations at a time (read-only; apt-get -s takes no lock)
CANDIDATES_FACT = "debloat.candidates"  # ctx.facts: installed set -> listed candidates (read-only cache)
REMOVABLE = ("repo", "ppa", "copr", "aur")  # resolution methods removed through the native package manager
KEY = "remove"  # [debloat.gnome] remove = [logical ids]
TITLE = "Pick GNOME apps to remove"
NOTHING = "nothing to remove here"
RECOMMENDED = "recommended"  # the row tag of a ``recommended = true`` entry (a level in keys.LEVEL_STYLES)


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
    # One answer per run while the installed set is the same (v4.4.1): the overview asked this four times on
    # opening and each time simulated a removal per entry (``apt-get -s remove``, ~0.6 s each) — ~15 s of waiting.
    cache = ctx.facts.setdefault(CANDIDATES_FACT, {})
    key = tuple(sorted(present))
    if key not in cache:
        cache[key] = _listed(ctx, entries, names, present)
    return list(cache[key])


def _listed(ctx: Context, entries: list[tuple[str, str]], names: dict[str, str],
            present: set[str]) -> list[tuple[str, str]]:
    protected = protected_set(ctx)
    shown = [(pid, desc, names[pid]) for pid, desc in entries
             if names.get(pid) in present and not protected.why(names[pid])]
    # read-only simulations, independent of each other: run side by side (v4.4.1; ~0.5 s each one after another)
    with ThreadPoolExecutor(max_workers=IMPACT_WORKERS) as pool:
        impacts = list(pool.map(lambda item: dependency_impact(ctx, [item[2]]), shown))
    listed = []
    for (pid, desc, name), impact in zip(shown, impacts):
        # an unknown impact stays listed (the plan refuses it)
        hit = [n for n in impact.removed if n != name and protected.why(n)] if impact.ok else []
        if hit:  # only a candidate whose OWN removal is clean is listed
            ctx.log.info(f"debloat: {name} kept: {hit[0]} depends on it")
            continue
        listed.append((pid, desc))
    return listed


def recommended_ids(catalog: Catalog | None = None) -> list[str]:
    """The catalogue entries marked ``recommended = true`` (K-7), in table order."""
    catalog = catalog or Catalog.load()
    return [pid for pid, pkg in catalog.packages.items() if GROUP in pkg.groups and pkg.recommended]


def default_selection(listed: Iterable[str]) -> list[str]:
    """The ticks when nothing is saved (K-4): the recommended entries among ``listed`` (the ids the list shows
    here — ``candidates(ctx)``: installed and not protected), in catalogue order. Pure; reads only the table."""
    shown = set(listed)
    return [pid for pid in recommended_ids() if pid in shown]


def has_saved(profile: Profile) -> bool:
    """True when the profile holds an answer: the ``remove`` list (an empty one too) or older per-app booleans."""
    section = profile.section(MODULE_ID)
    return isinstance(section.get(KEY), list) or any(isinstance(section.get(pid), bool) for pid, _ in catalogue())


def saved_selection(profile: Profile) -> list[str]:
    """The saved ticks: the ``remove`` list, else the per-app booleans of older profiles."""
    section = profile.section(MODULE_ID)
    value = section.get(KEY)
    if isinstance(value, list):
        return [str(v) for v in value]
    return [pid for pid, _ in catalogue() if section.get(pid) is True]


def current_selection(profile: Profile, listed: Iterable[str]) -> list[str]:
    """What the list opens with: the saved ticks when there are any (``has_saved``), else ``default_selection``."""
    return saved_selection(profile) if has_saved(profile) else default_selection(listed)


def app_picker(apps: list[tuple[str, str]], verbose: bool = False) -> Callable[[Any, Any, Any], list[str]]:
    """One checklist: ↑/↓ + Space on a terminal, else a numbered list (Enter keeps the shown selection). Saved
    ticks of apps that are not listed here (not installed / protected) stay in the answer. A recommended entry
    carries the one-word ``recommended`` tag (its colour comes from ``keys.LEVEL_STYLES``)."""
    starred = set(recommended_ids())

    def pick(console: Any, stream: Any, default: Any) -> list[str]:
        saved = [str(v) for v in default] if isinstance(default, list) else []
        ids = [pid for pid, _ in apps]
        hidden = [pid for pid in saved if pid not in ids]
        chosen = [pid for pid in ids if pid in saved]
        choices = [keys.Choice(pid, desc, tag=RECOMMENDED if pid in starred else "") for pid, desc in apps]
        if keys.interactive(console, stream):  # ↑/↓ + Space on a terminal (D37)
            marked = keys.pick_many(console, question_text(TITLE), choices,
                                    {i for i, pid in enumerate(ids) if pid in chosen}, verbose=verbose)
            return [pid for i, pid in enumerate(ids) if i in marked] + hidden
        console.print(question_text(TITLE))
        widths = keys.columns(choices)
        for number, (pid, choice) in enumerate(zip(ids, choices), start=1):
            body, _ = keys.choice_text(choice, pid in chosen, widths, prefix=f"{number:>3}) ")
            keys.print_row(console, body)
        return pick_numbers(console, stream, "Apps to remove", ids, chosen) + hidden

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
        default = current_selection(ctx.profile, [pid for pid, _ in apps])
        return [PickerQuestion(KEY, TITLE, kind="checklist", default=default,
                               picker=app_picker(apps, ctx.verbose))]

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
