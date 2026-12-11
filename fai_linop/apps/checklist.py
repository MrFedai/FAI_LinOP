"""Interactive application checklist (APP-016, APP-017; brief phase 7; D21 / D34b / D37: ↑/↓ + Space on a terminal,
numbered rich prompts otherwise; works over SSH).

Main screen: the D28 presets and the 12 categories with "selected / total". A category screen lists its apps with
selection, install method on THIS distro (repo / AUR / Flatpak / PPA / COPR / unavailable + reason), installed
status and description; numbers toggle single apps, ``i <n>`` shows details (packages, sizes and dependencies the
package manager reports). Nothing forces a whole category; base apps are shown locked (D28).
Three-state boxes (all / some / none, V411 403): "preset all" on top ticks every preset except base; each category
row ticks the whole category with Space (Enter opens it); numbered: ``p all``, ``t <category number>``.
When the selection is done, every third-party source it needs (AUR, multilib, PPA, COPR, Flathub, …) is asked one
by one (repos.py: never enabled silently); a yes to Flathub is not asked again (D38 g).
Every status query is read-only (``mutating=False``) and runs once per screen.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from rich.console import Console, Group
from rich.markup import escape
from rich.prompt import Confirm, Prompt
from rich.table import Table
from rich.text import Text

from fai_linop.apps.catalog import BASE, PRESETS, App, AppCatalog, Selection
from fai_linop.core.log import plain
from fai_linop.package import PackageManager
from fai_linop.package.base import human_size
from fai_linop.package.mapping import Resolution
from fai_linop.package.repos import repo_for
from fai_linop.ui import keys

NATIVE = ("repo", "ppa", "copr")


@dataclass(frozen=True)
class AppState:
    method: str  # repo | AUR | Flatpak | Flatpak (fallback) | PPA … | COPR … | unavailable
    installed: bool = False
    reason: str = ""
    repos: tuple[str, ...] = ()  # sources that need the user's approval
    resolutions: tuple[Resolution, ...] = ()

    @property
    def available(self) -> bool:
        return self.method != "unavailable"

    @property
    def not_packaged(self) -> bool:
        """Known not to exist on this distro (mapping says unavailable): not offered at all (owner 2026-11-29).
        A missing mapping (``unknown``) is a catalog gap and stays visible / reported."""
        return not self.available and not any(r.method == "unknown" for r in self.resolutions)

    @property
    def status(self) -> str:
        if not self.available:
            return f"unavailable: {self.reason}"
        return "installed" if self.installed else "not installed"


def inventory(catalog: AppCatalog, pm: PackageManager) -> dict[str, AppState]:
    """Method + installed status of every app on this distro (a few batch queries, all read-only)."""
    res = {a.id: pm.resolve(a.packages) for a in catalog.apps.values()}
    natives = sorted({r.name for rs in res.values() for r in rs if r.method in NATIVE + ("aur",)})
    checkable = sorted({r.name for rs in res.values() for r in rs
                        if r.method in NATIVE and (not r.repo or pm.repos.enabled(r.repo))})
    flats = sorted({r.name for rs in res.values() for r in rs if r.method == "flatpak"} |
                   {r.fallback for rs in res.values() for r in rs if r.fallback})
    installed = pm.native.installed(natives) if natives else set()
    offered = pm.native.available(checkable) if checkable else set()
    flat_installed = pm.flatpak.installed(flats) if flats else set()
    out: dict[str, AppState] = {}
    for app_id, rs in res.items():
        out[app_id] = _state(rs, pm, installed, offered, set(checkable), flat_installed)
    return out


def _state(rs: list[Resolution], pm: PackageManager, installed: Collection[str], offered: Collection[str],
           checkable: Collection[str], flat_installed: Collection[str]) -> AppState:
    first = rs[0]
    repos: set[str] = set()
    fallback = pm.flatpak_fallback  # D22: a package missing from the repositories comes from Flathub
    for r in rs:
        missing = r.method in NATIVE and r.name in checkable and r.name not in offered
        if r.method in ("unknown", "unavailable") or missing:
            # reported by the planner, or installed through the D22 fallback, which needs the Flathub yes too
            if r.fallback and fallback and not pm.repos.enabled("flathub"):
                repos.add("flathub")
        elif r.repo and not pm.repos.enabled(r.repo):
            repos.add(r.repo)
    tuple_rs = tuple(rs)
    if first.method == "unknown":
        return AppState("unavailable", reason=first.reason, resolutions=tuple_rs)
    missing = first.method in NATIVE and first.name in checkable and first.name not in offered
    if first.method == "unavailable" or missing:
        reason = first.reason or f"{first.name} is not in the {pm.column} repositories"
        if first.fallback and fallback:
            return AppState("Flatpak (fallback)", first.fallback in flat_installed, reason, tuple(sorted(repos)),
                            tuple_rs)
        return AppState("unavailable", reason=reason, resolutions=tuple_rs)
    if first.method == "flatpak":
        return AppState("Flatpak", first.name in flat_installed, repos=tuple(sorted(repos)), resolutions=tuple_rs)
    label = first.label or "repo"
    return AppState(label, first.name in installed, repos=tuple(sorted(repos)), resolutions=tuple_rs)


def parse_numbers(text: str, count: int) -> list[int] | None:
    """``"1 3,5-7"`` → [1, 3, 5, 6, 7] (1-based); None when a token is not a number / range inside 1..count."""
    out: list[int] = []
    for token in text.replace(",", " ").split():
        lo, sep, hi = token.partition("-")
        if not lo.isdigit() or (sep and not hi.isdigit()):
            return None
        start, end = int(lo), int(hi) if sep else int(lo)
        if start < 1 or end > count or start > end:
            return None
        out += range(start, end + 1)
    return list(dict.fromkeys(out))


def recommended(app: App) -> bool:
    """★: the app is in a preset other than base (D37: presets hold the recommended apps only)."""
    return any(g != BASE for g in app.groups)


@dataclass
class Checklist:
    """The interactive selection. ``run()`` mutates ``selection``; ``approve()`` returns the approved sources."""

    catalog: AppCatalog
    selection: Selection
    pm: PackageManager
    console: Console
    stream: Any = None
    states: dict[str, AppState] = field(default_factory=dict)

    # ---------------------------------------------------------- prompts
    def ask(self, prompt: str) -> str:
        return Prompt.ask(prompt, console=self.console, stream=self.stream, default="", show_default=False).strip()

    def say(self, text: str, style: str = "") -> None:
        # the checklist prints outside RunLog: the same rule, no internal codes / repository folders (v4.1.1 406)
        self.console.print(escape(plain(text)), style=style or None, highlight=False)

    def state(self, app_id: str) -> AppState:
        if not self.states:
            self.states = inventory(self.catalog, self.pm)
        return self.states[app_id]

    def shown(self, key: str) -> list[App]:
        """A category's apps without the ones this distro does not package (owner 2026-11-29: an app that cannot
        be installed here is not offered; the log file records them)."""
        apps = [a for a in self.catalog.in_category(key) if a.locked or not self.state(a.id).not_packaged]
        # ★ recommended (in a preset) first, then the locked base apps, then the rest — each in catalog order (D37)
        return sorted(apps, key=lambda a: 0 if recommended(a) else 1 if a.locked else 2)

    # ---------------------------------------------------------- screens
    def run(self) -> Selection:
        if keys.interactive(self.console, self.stream):
            return self.run_keys()
        categories = list(self.catalog.categories)
        while True:
            self.main_screen()
            cmd = self.ask("Category number to open, t <number> = whole category, p <preset> or p all, "
                           "s = show selection, Enter = done")
            low = cmd.lower()
            if not low:
                return self.selection
            if low == "s":
                self.selection_screen()
            elif low.startswith("p"):
                self.toggle_presets(low[1:].split())
            elif low.startswith("t"):
                numbers = parse_numbers(low[1:], len(categories))
                if not numbers:
                    self.say("Usage: t <category number>", "yellow")
                for n in numbers or []:
                    on = self.toggle_category(categories[n - 1])
                    self.say(f"{self.catalog.categories[categories[n - 1]]}: "
                             f"{'all selected' if on else 'deselected (base stays)'}")
            elif low.isdigit() and 1 <= int(low) <= len(categories):
                self.category_screen(categories[int(low) - 1])
            else:
                self.say(f"Unknown choice '{cmd}'", "yellow")

    # ---------------------------------------------------------- three-state boxes (preset all, categories)
    def tickable(self, key: str) -> list[App]:
        """A category's apps its box selects: the shown ones that can install here (base apps stay locked)."""
        return [a for a in self.shown(key) if a.locked or self.state(a.id).available]

    def category_state(self, key: str) -> str:
        return self.selection.state_of(a.id for a in self.tickable(key))

    def toggle_category(self, key: str) -> bool:
        return self.selection.toggle_apps(self.tickable(key))

    def toggle_all_presets(self) -> bool:
        return self.selection.toggle_apps(Selection.all_presets(self.catalog))

    # ---------------------------------------------------------- arrow keys (D37)
    def run_keys(self, key_source: keys.KeySource | None = None) -> Selection:
        """Main screen with ↑/↓: Space / Enter ticks "preset all" or a preset; on a category Space ticks the whole
        category and Enter opens it; s shows the selection; Enter on "Done" (or Esc) finishes.
        ``key_source`` replaces the terminal in tests."""
        cat = self.catalog
        presets = [g for g in PRESETS if g != BASE]
        categories = list(cat.categories)
        first = 1 + len(presets)  # row 0 = preset all
        count = first + len(categories) + 1
        cursor = first
        marks = {"all": "x", "some": "~", "none": " "}

        def render(pos: int) -> Any:
            rows: list[Any] = [Text.from_markup(f"[bold]Applications ({escape(self.pm.column)} mapping): "
                                                f"{len(self.selection.apps)} selected[/]  [dim]base is always installed[/]")]
            every = Selection.all_presets(cat)
            mark = marks[self.selection.state_of(a.id for a in every)]
            rows.append(keys.line(f"[{mark}] preset [bold]all[/] ({len(every)} apps)", pos == 0))
            for i, g in enumerate(presets, start=1):
                mark = marks[self.selection.preset_state(cat, g)]
                rows.append(keys.line(f"[{mark}] preset [bold]{escape(g)}[/] ({len(cat.preset(g))} apps)", pos == i))
            for j, key in enumerate(categories):
                apps = self.shown(key)
                picked = sum(1 for a in apps if self.selection.is_selected(a.id))
                mark = marks[self.category_state(key)]
                rows.append(keys.line(f"[{mark}] {escape(cat.categories[key]):<24} {picked}/{len(apps)}  ›",
                                      pos == first + j))
            rows.append(keys.line("[bold green]✔ Done — continue[/]", pos == count - 1))
            rows.append(Text("↑/↓ move · Space tick preset / whole category · Enter open category · "
                             "s show selection · Esc done", style=keys.HELP_STYLE))
            return Group(*rows)

        def handle(key: str, pos: int) -> Any:
            if key in (keys.SPACE, keys.ENTER):
                if pos == 0:
                    self.toggle_all_presets()
                    return None
                if pos < first:
                    g = presets[pos - 1]
                    self.selection.set_preset(cat, g, self.selection.preset_state(cat, g) != "all")
                    return None
                if pos == count - 1:
                    return ("done",)
                category = categories[pos - first]
                if key == keys.SPACE:
                    self.toggle_category(category)
                    return None
                return ("open", category)
            if key == "s":
                return ("show",)
            if key in (keys.ESC, "q"):
                return ("done",)
            return None

        while True:
            action = keys.key_loop(self.console, render, count, handle, start=cursor, keys=key_source, digit="")
            if action[0] == "done":
                self.console.print(Text.from_markup(
                    f"{keys.question_text('Applications')} [green]{len(self.selection.apps)} selected, "
                    f"{len(self.selection.queue(cat))} package(s) in the queue[/]"))
                return self.selection
            if action[0] == "show":
                self.selection_screen()
            else:
                cursor = first + categories.index(action[1])
                self.category_keys(action[1], key_source)

    def category_keys(self, key: str, key_source: keys.KeySource | None = None) -> None:
        """Category screen with ↑/↓: Space toggles, a all available, n none, i details, Enter / Esc back."""
        apps = self.shown(key)
        title = self.catalog.categories[key]
        if not apps:
            self.say(f"{title}: nothing to install on {self.pm.column}", "yellow")
            return

        def render(pos: int) -> Any:
            table = self.category_table(title, apps, cursor=pos)
            return Group(table, Text("★ recommended (the presets) · ↑/↓ move · Space select · a all · n none · "
                                     "i details · Enter back",
                                     style=keys.HELP_STYLE))

        def handle(k: str, pos: int) -> Any:
            app = apps[pos]
            if k == keys.SPACE:
                if not app.locked:
                    self.selection.toggle(app)
            elif k == "a":
                for a in apps:
                    if self.state(a.id).available:
                        self.selection.select(a, True)
            elif k == "n":
                for a in apps:
                    self.selection.select(a, False)
            elif k == "i":
                return ("details", pos)
            elif k in (keys.ENTER, keys.ESC, "q"):
                return ("back",)
            return None

        cursor = 0
        while True:
            action = keys.key_loop(self.console, render, len(apps), handle, start=cursor, keys=key_source, digit="")
            if action[0] == "back":
                return
            cursor = action[1]
            self.details(apps[cursor])

    def main_screen(self) -> None:
        cat, sel = self.catalog, self.selection
        marks = {"all": "[x]", "some": "[~]", "none": "[ ]"}
        every = Selection.all_presets(cat)
        presets = [f"{BASE} (always)", f"{marks[sel.state_of(a.id for a in every)]} all ({len(every)})"] + [
            f"{marks[sel.preset_state(cat, g)]} {g} ({len(cat.preset(g))})" for g in PRESETS if g != BASE]
        self.console.print()
        self.say(f"Applications ({self.pm.column} mapping): {len(sel.apps)} selected", "bold")
        self.say("Presets: " + " · ".join(presets))
        for number, (key, title) in enumerate(cat.categories.items(), start=1):
            apps = self.shown(key)
            picked = sum(1 for a in apps if sel.is_selected(a.id))
            self.say(f"{number:>3}. {marks[self.category_state(key)]} {title:<24} {picked}/{len(apps)}")

    def toggle_presets(self, names: list[str]) -> None:
        if not names:
            self.say("Name a preset: all, " + ", ".join(g for g in PRESETS if g != BASE), "yellow")
        for name in names:
            if name == "all":
                on = self.toggle_all_presets()
                self.say(f"every preset: {'selected' if on else 'deselected'} (every app stays changeable)")
            elif name == BASE:
                self.say("base is always installed", "yellow")
            elif name not in PRESETS:
                self.say(f"Unknown preset '{name}' (presets: {', '.join(PRESETS)})", "yellow")
            else:
                on = self.selection.preset_state(self.catalog, name) != "all"
                self.selection.set_preset(self.catalog, name, on)
                self.say(f"preset {name}: {'selected' if on else 'deselected'} (every app stays changeable)")

    def category_screen(self, key: str) -> None:
        apps = self.shown(key)
        title = self.catalog.categories[key]
        while True:
            self.render_category(title, apps)
            cmd = self.ask("Numbers to select / deselect (1 3 5-7), a = all available, n = none, i <n> = details, "
                           "Enter = back")
            low = cmd.lower()
            if not low:
                return
            if low == "a":
                for app in apps:
                    if self.state(app.id).available:
                        self.selection.select(app, True)
            elif low == "n":
                for app in apps:
                    self.selection.select(app, False)
            elif low.startswith("i"):
                numbers = parse_numbers(low[1:], len(apps))
                if not numbers:
                    self.say("Usage: i <number>", "yellow")
                for n in numbers or []:
                    self.details(apps[n - 1])
            else:
                numbers = parse_numbers(low, len(apps))
                if numbers is None:
                    self.say(f"Unknown choice '{cmd}'", "yellow")
                    continue
                for n in numbers:
                    app = apps[n - 1]
                    if not self.state(app.id).available and not self.selection.is_selected(app.id):
                        self.say(f"{app.name}: {self.state(app.id).status} (selected anyway; the plan reports it, "
                                 "nothing unavailable is installed)", "yellow")
                    self.say(self.selection.toggle(app))

    def render_category(self, title: str, apps: list[App]) -> None:
        self.console.print(self.category_table(title, apps))

    def category_table(self, title: str, apps: list[App], cursor: int | None = None) -> Table:
        table = Table(title=title, show_lines=False)
        for column in ("#", "Sel", "App", "Method", "Status", "Description"):
            table.add_column(column)
        for number, app in enumerate(apps, start=1):
            st = self.state(app.id)
            mark = "[*]" if app.locked else "[x]" if self.selection.is_selected(app.id) else "[ ]"
            method = st.method + (f" (needs {', '.join(st.repos)})" if st.repos else "")
            star = "★ " if recommended(app) else ""
            table.add_row(str(number), escape(mark), escape(star + app.name), escape(method), escape(st.status),
                          escape(app.description + (" (optional)" if app.optional else "")),
                          style=keys.CURSOR_STYLE if cursor == number - 1 else None)
        return table

    def details(self, app: App) -> None:
        """Description, every package with its method here, sizes and dependencies when the provider reports them."""
        st = self.state(app.id)
        self.say(f"{app.name} — {app.description}", "bold")
        self.say(f"  category: {self.catalog.categories[app.category]}; presets: {', '.join(app.groups) or 'none'}; "
                 f"status: {st.status}")
        for r in st.resolutions:
            where = r.label or ("unavailable" if r.method == "unavailable" else "repo")
            line = f"  package {r.id}: {where} {r.name}".rstrip()
            if r.method == "unavailable":
                line += f" ({r.reason})" + (f"; Flathub fallback {r.fallback}" if r.fallback else "")
            if r.note:
                line += f" — {r.note}"
            self.say(line)
            info = None
            if r.method in NATIVE:
                info = self.pm.native.info(r.name)
            elif r.method == "flatpak":
                info = self.pm.flatpak.info(r.name)
            if info is not None:
                self.say(f"    {info.version or '?'}: {human_size(info.download_size)} download, "
                         f"{human_size(info.installed_size)} installed")
                if info.depends:
                    self.say(f"    depends on: {' '.join(info.depends)}")
        for unit in app.services:
            self.say(f"  service after a native install: {unit}")
        for repo in st.repos:
            self.say(f"  needs {repo_for(repo).title} — asked before anything is enabled")

    def selection_screen(self) -> None:
        for key, title in self.catalog.categories.items():
            picked = [a for a in self.catalog.in_category(key) if self.selection.is_selected(a.id)]
            if picked:
                self.say(f"{title}: " + ", ".join(f"{a.name} [{self.state(a.id).method}]" for a in picked))
        if self.selection.loose:
            self.say("Other packages (profile packages.extra): " + ", ".join(self.selection.loose))
        self.say(f"Queue: {len(self.selection.queue(self.catalog))} package(s), duplicates removed")

    # ---------------------------------------------------------- approvals
    def approve(self, previous: Collection[str]) -> list[str]:
        """Ask once per third-party source the selection needs; returns the approved set (sorted)."""
        need: dict[str, list[str]] = {}
        for app in self.catalog.apps.values():
            if self.selection.is_selected(app.id):
                for repo in self.state(app.id).repos:
                    need.setdefault(repo, []).append(app.name)
        approved = {r for r in previous if r not in need}
        for repo, names in sorted(need.items()):
            info = repo_for(repo)
            if repo.startswith("debian-"):  # repos.py never edits apt sources: nothing to approve
                self.say(f"{info.title} is needed for {', '.join(names)}: enable it in your apt sources yourself; "
                         "until then they are reported and skipped", "yellow")
                continue
            if repo == "flathub" and repo in previous:  # asked once (D38 g)
                approved.add(repo)
                continue
            note = f" ({info.note})" if info.note else ""
            question = f"{info.title}{note} is needed for: {', '.join(names)}. Allow it?"
            if Confirm.ask(escape(plain(question)),default=repo in previous, console=self.console, stream=self.stream):
                approved.add(repo)
            else:
                self.say(f"{repo} not allowed: {', '.join(names)} will be reported and skipped", "yellow")
        return sorted(approved)
