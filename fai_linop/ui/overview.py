"""The overview screen (D39, v4.3.0): ONE screen that picks what interactive ``linop`` applies.

It only produces the selection: module ticks + each module's answers. Planning, the summary, the confirmation and
applying are the caller's job (core/flow.py); nothing here is written to disk.

Rows: ``✔ Start — N selected`` (the cursor starts there) · ``[x]/[~] ★ recommended settings`` · one row per module of
the flow (``registry.flow()``, execution order); a choice group (terminal, shell) is one row, the desktop row is the
running desktop's module only, Deferred (D38 e) and not-asked modules are left out, a module that cannot apply here
is a dim row with its reason (at the bottom, never tickable). Keys: Space ticks, Enter opens a ``›`` row (the
module's own ``Question`` objects through the caller's ``ui.ask``, so the apps checklist and the single picks are
the existing ones) or starts, ``i`` shows what a row does, ``q`` / Ctrl+C quits without saving; Esc never quits
(owner 2026-12-12: a sub-screen's Esc goes back here, here it does nothing). Without a terminal (pipes, tests,
``LINOP_NUMBERED=1``) the numbered form: numbers toggle rows, ``o <n>`` opens, ``i <n>`` details, ``r`` = recommended,
empty Enter = Start, ``q`` = quit.

Every opening starts from the recommended set (K-2, K-8, owner, v4.4.0): the ticks AND each shown module's own
answers (the apps, the optimize steps, the Zsh theme, the terminal / shell pick, the debloat list, …) come from the
set (core/recommended.py, the one definition) or the catalogue's defaults, never from the saved profile. The saved
profile is not deleted: its other settings (wallpaper, theme, approved repositories, a section's keys that are not
questions) stay in the copy, and Start saves the copy (ticks + answers) as before; q / Ctrl+C saves nothing.
``linop apply`` / ``linop plan`` read the saved profile, ``linop -m`` / ``linop menu`` take their defaults from it.
While the screen checks the system it shows one line, ``Checking this system…``; the counter and the module name
only with ``-v``.

How the caller (V430 item 4) uses it::

    result = Overview(ctx, ui, registry.flow()).run()
    if not result.started:            # q / Ctrl+C: nothing saved, nothing planned
        return
    ctx.profile = result.profile      # the edited copy (ticks + answers); save it, then plan result.selected
    for module_id in result.selected: # flow order, a choice group contributes its chosen member
        answers = result.answers[module_id]
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Any, Protocol

from rich.console import Console, Group, RenderableType
from rich.markup import escape
from rich.prompt import Prompt
from rich.text import Text

from fai_linop import DISPLAY_NAME, __version__
from fai_linop.apps.catalog import BASE, AppCatalog, Selection
from fai_linop.apps.checklist import parse_numbers
from fai_linop.apps.install import PickerQuestion, default_extra
from fai_linop.core.errors import LinopError
from fai_linop.core.log import brief
from fai_linop.core.module import Context, Module, Question
from fai_linop.core.profile import DECLINED_FACT, MODULES, Profile
from fai_linop.core.recommended import (
    NOT_ASKED,
    apply_recommended,
    fresh_profile,
    recommended_selection,
    recommended_state,
)
from fai_linop.core.registry import DEFERRED
from fai_linop.core.runner import os_reason
from fai_linop.debloat.gnome import candidates, current_selection
from fai_linop.desktop.base import running_desktop
from fai_linop.optimize.catalog import Item, items_for
from fai_linop.optimize.snapshot import NOT_INSTALLED
from fai_linop.ui import keys
from fai_linop.ui.pick import pick_numbers

SKIP_CHOICE = "Skip"  # the same last option as the staged flow's group pick
GENERIC_DESKTOP = "desktop.generic"
# Short row names (D39 screen); a module not listed here shows its title.
NAMES = {
    "system.base": "System update",
    "hardware.drivers": "Missing drivers",
    "security.blackarch": "BlackArch",
    "apps.install": "Applications",
    "terminal.starship": "Starship",
    "desktop.gnome": "GNOME settings",
    "desktop.kde": "KDE settings",
    "desktop.xfce": "Xfce settings",
    "desktop.generic": "Desktop",
    "debloat.gnome": "Remove apps",
    "optimize.steps": "Optimize",
    "optimize.cleanup": "Clean up",
    "optimize.snapshot": "Snapshot",
}
GROUP_NAMES = {"terminal": "Terminal", "shell": "Shell"}
# Modules whose skip_reason reads a group pick (``choice:<group>`` facts): checked again after a pick.
CHOICE_DEPENDENT = frozenset({"terminal.starship"})
# Modules whose skip reason the same run removes: the Applications row installs what they need (the staged flow saw
# that by order, the screen checks everything up front). module id -> (the reason it lifts, the app it needs).
APPS_DEPENDENT = {"optimize.snapshot": (NOT_INSTALLED, "timeshift")}
APPS = "apps.install"
REASON_MAX = 50  # the dim reason on a row: one short line; ``i`` shows it in full
HELP = "↑/↓ move · Space tick · Enter open / start · i details · q / Ctrl+C quit"
NUMBERED_HELP = ("Numbers to tick / untick (1 3 5-7), o <n> = open, i <n> = details, r = recommended, "
                 "Enter = start, q = quit")
MARKS = {True: "\\[x]", False: "\\[ ]"}
STAR_MARKS = {"match": "\\[x]", "differs": "\\[~]"}


class Asker(Protocol):
    """What the screen needs from the caller's UI (ui/menu.py ConsoleUI): its console, answer stream and prompts."""

    console: Console
    stream: Any

    def ask(self, question: Question, default: Any) -> Any: ...

    def detail(self, text: str) -> None: ...


@dataclass
class OverviewResult:
    """``started``: Start was chosen (False = q / Ctrl+C: save nothing). ``selected``: module ids to plan, flow order.
    ``answers``: module id -> its answers (saved values, else each question's default; a group member adds its
    ``chosen_answers``). ``profile``: an in-memory copy with the new ticks and answers, never saved here."""

    started: bool
    selected: list[str] = field(default_factory=list)
    answers: dict[str, dict[str, Any]] = field(default_factory=dict)
    profile: Profile | None = None


@dataclass
class Row:
    """One module row (``members`` holds one module) or one choice-group row (``group`` set, every member)."""

    name: str
    members: list[Module]
    group: str = ""
    reason: str = ""  # non-empty = cannot apply here: dim, not tickable
    openable: bool = False

    @property
    def tickable(self) -> bool:
        return not self.reason

    @property
    def module(self) -> Module:
        return self.members[0]


# ------------------------------------------------------------------ row status texts (cheap, no commands)
def _apps_selection(profile: Profile) -> tuple[AppCatalog, Selection]:
    catalog = AppCatalog.load()
    return catalog, Selection.from_profile(catalog, profile.setting("packages", "groups"),
                                           default_extra(profile, catalog))


def _apps_status(profile: Profile) -> str:
    catalog, selection = _apps_selection(profile)
    base = set(catalog.preset(BASE))
    total = [a for a in catalog.apps if a not in base]
    return f"{sum(1 for a in total if selection.is_selected(a))}/{len(total)}"


def short_reason(reason: str) -> str:
    """The row form of a skip reason: one line, the part before the first " — " (else before ": " when long),
    no brackets, at most ``REASON_MAX`` characters (``nothing to install — no package known, reported: …`` ->
    ``nothing to install``). The full text stays in ``i``."""
    text = " ".join(reason.split())
    text = text.split(" — ", 1)[0].strip() or text
    if len(text) > REASON_MAX and ": " in text:
        text = text.split(": ", 1)[0].strip() or text
    return brief(text, REASON_MAX)


def step_items(module: Module) -> list[Item]:
    """The catalogue steps of an optimisation module (data/optimizations.toml); empty for every other module."""
    return items_for(module.id) if module.id.startswith("optimize.") else []


def debloat_status(profile: Profile, listed: Sequence[str]) -> str:
    """``ticked/listed``: only the apps the list shows here (installed, not protected); never the catalogue size
    (owner 2026-12-12: the number on the screen = the rows of the list). Ticked = what the list opens with: the
    saved ticks, else the recommended entries listed here (K-4)."""
    return f"{sum(1 for pid in current_selection(profile, listed) if pid in listed)}/{len(listed)}"


STATUS = {"apps.install": _apps_status}
DEBLOAT = "debloat.gnome"


class Overview:
    """The screen. ``modules``: the flow (``registry.flow()``); ``keys``: a key source that replaces the terminal in
    tests (arrow-key mode without a terminal)."""

    def __init__(self, ctx: Context, ui: Asker, modules: Sequence[Module],
                 *, key_source: keys.KeySource | None = None) -> None:
        self.ui = ui
        self.console = ui.console
        self.key_source = key_source
        self.profile = Profile(ctx.profile.path, ctx.profile.dumps())  # the caller's profile stays untouched
        self.profile.dirty = ctx.profile.dirty
        ctx.facts.setdefault(DECLINED_FACT, set())  # shared with the caller's facts: a "no" here counts in the flow
        self.ctx = dataclasses.replace(ctx, profile=self.profile, facts=dict(ctx.facts))
        self.modules = [m for m in modules if m.id not in DEFERRED and m.id not in NOT_ASKED]
        self.desktop = self._desktop_module()
        self._reasons: dict[str, str] = {}  # the reason the row shows ("" = tickable)
        self._raw: dict[str, str] = {}  # the module's own skip_reason (before APPS_DEPENDENT lifts it)
        self._openable: dict[str, bool] = {}
        self._last: dict[str, str] = {}  # choice group -> last chosen member id (Space turns it back on)
        self._debloat: list[str] | None = None  # the debloat apps listed here (read once; the row redraws often)
        self.rows: list[Row] = []

    # ------------------------------------------------------------ setup
    def _desktop_module(self) -> str | None:
        """The running desktop's module id; else the generic one when it applies; else None (console / SSH)."""
        ids = {m.id for m in self.modules}
        running = running_desktop(self.ctx)
        if running and f"desktop.{running}" in ids:
            return f"desktop.{running}"
        generic = next((m for m in self.modules if m.id == GENERIC_DESKTOP), None)
        if generic is not None and not self._reason(generic):
            return GENERIC_DESKTOP
        return None

    def _shown(self, module: Module) -> bool:
        return not module.id.startswith("desktop.") or module.id == self.desktop

    def _reason(self, module: Module) -> str:
        try:
            return module.skip_reason(self.ctx)
        except (LinopError, OSError) as exc:  # cannot tell here: not offered, the reason says why
            return f"check failed: {os_reason(exc)}"

    def prepare(self) -> None:
        """Read-only: skip reasons, ``detect()`` and the questions of every shown module, then the ticks."""
        shown = [m for m in self.modules if self._shown(m)]
        status: Any = self.console.status("Checking this system…") if self.console.is_terminal else nullcontext()
        with status as spinner:
            self._set_choice_facts()
            for i, module in enumerate(shown, start=1):
                if spinner is not None and self.ctx.verbose:  # K-5: the counter + name only with -v
                    spinner.update(f"Checking this system… {i}/{len(shown)} {self._name(module)}")
                reason = self._raw[module.id] = self._reason(module)
                if not reason or self._liftable(module.id, reason):
                    try:
                        self._detect(module, ask=False)  # _fresh_answers asks for the questions, once
                    except (LinopError, OSError) as exc:
                        reason = self._raw[module.id] = f"check failed: {os_reason(exc)}"
                self._reasons[module.id] = reason
        self._ticks()
        self._build_rows()

    def _detect(self, module: Module, *, ask: bool = True) -> None:
        self.ctx.facts[module.id] = module.detect(self.ctx)
        self._openable[module.id] = (bool(module.choice_group) or bool(step_items(module))
                                     or (ask and bool(module.questions(self.ctx))))

    def _liftable(self, module_id: str, reason: str) -> bool:
        return module_id in APPS_DEPENDENT and reason == APPS_DEPENDENT[module_id][0]

    def _apps_install(self, app_id: str) -> bool:
        """The Applications row is ticked (and applies here) and its selection holds ``app_id``."""
        if self._reasons.get(APPS, "-") or not self.profile.module_enabled(APPS):
            return False
        return _apps_selection(self.profile)[1].is_selected(app_id)

    def _apply_recommended(self) -> None:
        """The recommended set: ticks + every shown module's own answers (K-8); once more when it made a row
        applicable (Applications + Timeshift -> Snapshot). A module the set does not name gets its own default."""
        rounds = 2
        while rounds:
            before = self.applicable()
            if not self._fresh_answers(before):
                continue  # a module failed its check and left the screen: again without it (each fails once)
            rounds -= 1
            apply_recommended(self.profile, self.desktop, before)
            named = recommended_selection(self.desktop, before)
            for module_id in before:
                if module_id not in named:
                    module = self._by_id(module_id)
                    self.profile.set(MODULES, module_id, False if module.choice_group else module.default_on)
            self._set_choice_facts()
            self._recheck()
            if self.applicable() == before:
                break

    def _fresh_answers(self, applicable: Sequence[str]) -> bool:
        """K-8: the answers of every module checked here (choice-group members included) are read from a scratch
        profile without their sections + the set (``fresh_profile``): question defaults, catalogue step defaults,
        the debloat list's recommended entries. Only those keys are written into the copy; the rest stays.
        False = a module's questions failed: its row says why and nothing was written."""
        modules = [m for m in self.modules if m.id in self._openable]
        sections = {m.profile_section for m in modules}
        scratch = fresh_profile(self.profile, sections, self.desktop, applicable)
        ctx = dataclasses.replace(self.ctx, profile=scratch)
        for module in modules:
            values = {item.id: self._step_default(ctx, module, item) for item in step_items(module)}
            try:
                questions = module.questions(ctx)
            except (LinopError, OSError) as exc:
                self._reasons[module.id] = self._raw[module.id] = f"check failed: {os_reason(exc)}"
                del self._openable[module.id]
                return False
            self._openable[module.id] = self._openable[module.id] or bool(questions)
            values.update({q.key: q.default for q in questions if q.default is not None})  # TOML has no None
            scratch.update(module.profile_section, values)
        for name in sections:
            self.profile.update(name, scratch.section(name))
        return True

    @staticmethod
    def _step_default(ctx: Context, module: Module, item: Item) -> bool:
        item_default = getattr(module, "item_default", None)
        return bool(item_default(ctx, item) if item_default else item.default)

    def _ticks(self) -> None:
        self._apply_recommended()  # every opening, saved profile or not (K-2, K-8)

    def _by_id(self, module_id: str) -> Module:
        return next(m for m in self.modules if m.id == module_id)

    def _name(self, module: Module) -> str:
        return GROUP_NAMES.get(module.choice_group) or NAMES.get(module.id) or module.title

    def _build_rows(self) -> None:
        rows: list[Row] = []
        groups: dict[str, Row] = {}
        for module in self.modules:
            if not self._shown(module) or module.id not in self._reasons:
                continue
            reason = self._reasons[module.id]
            if module.choice_group:
                if reason:  # a member that cannot apply here is not offered in the pick
                    continue
                row = groups.get(module.choice_group)
                if row is None:
                    row = groups[module.choice_group] = Row(self._name(module), [], module.choice_group,
                                                            openable=True)
                    rows.append(row)
                row.members.append(module)
                continue
            rows.append(Row(self._name(module), [module], reason=reason,
                            openable=self._openable.get(module.id, False)))
        self.rows = [r for r in rows if r.tickable] + [r for r in rows if not r.tickable]

    # ------------------------------------------------------------ state
    def applicable(self) -> list[str]:
        return [m.id for m in self.modules if self._shown(m) and m.id in self._reasons and not self._reasons[m.id]]

    def chosen(self, row: Row) -> Module | None:
        """A group row's ticked member (the first enabled one); a module row's module when ticked."""
        return next((m for m in row.members if self.profile.module_enabled(m.id)), None)

    def ticked(self, row: Row) -> bool:
        return row.tickable and self.chosen(row) is not None

    def selected(self) -> list[str]:
        out: list[str] = []
        for row in self.rows:
            module = self.chosen(row) if row.tickable else None
            if module is not None:
                out.append(module.id)
        order = {m.id: i for i, m in enumerate(self.modules)}
        return sorted(out, key=order.__getitem__)

    def star(self) -> str:
        return recommended_state(self.profile, self.desktop, self.applicable())

    def status(self, row: Row) -> str:
        if row.group:
            module = self.chosen(row)
            return (module.choice_label or module.title) if module else SKIP_CHOICE.lower()
        if row.module.id == DEBLOAT:
            return debloat_status(self.profile, self._debloat_listed())
        fn = STATUS.get(row.module.id)
        if fn:
            return fn(self.profile)
        items = step_items(row.module)
        return f"{len(self.steps_on(row.module, items))}/{len(items)}" if items else ""

    def _debloat_listed(self) -> list[str]:
        if self._debloat is None:
            try:
                self._debloat = [pid for pid, _ in candidates(self.ctx)]
            except (LinopError, OSError):
                self._debloat = []
        return self._debloat

    def steps_on(self, module: Module, items: list[Item]) -> list[str]:
        """The step ids that run: the saved answer, else the module's default (as ``OptimizeModule.selected``)."""
        saved = self.profile.section(module.profile_section)
        return [item.id for item in items if saved.get(item.id, self._step_default(self.ctx, module, item))]

    def text(self, row: Row) -> str:
        """The row as rich markup (``[x]`` escaped: never swallowed as a markup tag, v4.2.0 #8)."""
        if not row.tickable:
            return f"    [dim]{escape(row.name)} — {escape(short_reason(row.reason))}[/]"
        status = self.status(row)
        tail = f"{escape(status)}  ›" if row.openable and status else ("›" if row.openable else escape(status))
        return f"{MARKS[self.ticked(row)]} {escape(row.name):<16} {tail}".rstrip()

    # ------------------------------------------------------------ changes
    def toggle(self, row: Row) -> None:
        if not row.tickable:
            return
        if not row.group:
            self.profile.set(MODULES, row.module.id, not self.ticked(row))
            self._refresh()  # e.g. Applications off: the Snapshot row turns dim again
            return
        chosen = self.chosen(row)
        if chosen is not None:
            self._pick_member(row, None)
        else:
            self._pick_member(row, self._default_member(row))

    def _default_member(self, row: Row) -> Module:
        """The last pick, else the member the saved answers name (``shell.name = "zsh"``), else the first one."""
        last = self._last.get(row.group)
        if last:
            return self._by_id(last)
        for module in row.members:
            answers = module.chosen_answers()
            section = self.profile.section(module.profile_section)
            if answers and all(section.get(k) == v for k, v in answers.items()):
                return module
        return row.members[0]

    def _pick_member(self, row: Row, member: Module | None) -> None:
        for module in row.members:
            self.profile.set(MODULES, module.id, module is member)
        if member is not None:
            self._last[row.group] = member.id
            self.profile.update(member.profile_section, member.chosen_answers())
        self._set_choice_facts()
        self._recheck()
        self._build_rows()

    def recommended(self) -> None:
        self._apply_recommended()
        self._build_rows()

    def _refresh(self) -> None:
        """After a tick or an answer changed: the rows whose reason depends on it are checked again."""
        self._recheck()
        self._build_rows()

    def _set_choice_facts(self) -> None:
        """``choice:<group>`` facts as the staged flow sets them (Starship asks only after Fish / Bash)."""
        for group in {m.choice_group for m in self.modules if m.choice_group}:
            members = [m for m in self.modules if m.choice_group == group and self._shown(m)]
            picked = next((m.id for m in members if self.profile.module_enabled(m.id)), "")
            self.ctx.facts[f"choice:{group}"] = picked

    def _recheck(self) -> None:
        for module in self.modules:
            dependent = module.id in CHOICE_DEPENDENT or module.id in APPS_DEPENDENT
            if not dependent or module.id not in self._reasons:
                continue
            if module.id in CHOICE_DEPENDENT:
                self._raw[module.id] = self._reason(module)
            reason = self._raw[module.id]
            if self._liftable(module.id, reason) and self._apps_install(APPS_DEPENDENT[module.id][1]):
                reason = ""  # e.g. Timeshift comes with Applications in this run; the snapshot runs after it
            if not reason and module.id not in self._openable:
                try:
                    self._detect(module)
                except (LinopError, OSError) as exc:
                    reason = self._raw[module.id] = f"check failed: {os_reason(exc)}"
            self._reasons[module.id] = reason

    def open(self, row: Row) -> None:
        """Enter on a ``›`` row: the group pick and / or the module's own questions; the row is ticked."""
        if not row.tickable:
            return
        if row.group:
            current = self.chosen(row)
            labels = [m.choice_label or m.title for m in row.members]
            first = row.members[0]
            question = Question(f"choice:{row.group}", first.choice_prompt or f"Choose {row.group}", kind="choice",
                                choices=(*labels, SKIP_CHOICE),
                                hints={label: m.choice_hint for label, m in zip(labels, row.members) if m.choice_hint})
            default = (current.choice_label or current.title) if current else SKIP_CHOICE
            answer = self.ui.ask(question, default)
            member = next((m for label, m in zip(labels, row.members) if label == answer), None)
            self._pick_member(row, member)
            if member is None:
                return
            module = member
        else:
            module = row.module
            self.profile.set(MODULES, module.id, True)
        items = step_items(module)
        if items:  # Optimize / Clean up: the catalogue steps (Safe + Recommended on by default), saved per step
            chosen = self.ui.ask(self._steps_question(module, items), self.steps_on(module, items))
            self.profile.update(module.profile_section, {item.id: item.id in chosen for item in items})
        try:
            questions = module.questions(self.ctx)
        except (LinopError, OSError) as exc:
            self.console.print(Text(f"{self._name(module)}: {os_reason(exc)}", style="yellow"))
            self._refresh()
            return
        saved = self.profile.section(module.profile_section)
        answers: dict[str, Any] = dict(module.chosen_answers()) if module.choice_group else {}
        for q in questions:
            if q.wanted(answers):
                answers[q.key] = self.ui.ask(q, saved.get(q.key, q.default))
        self.profile.update(module.profile_section, answers)
        self._refresh()  # e.g. Timeshift taken out of Applications: the Snapshot row turns dim again

    def _steps_question(self, module: Module, items: list[Item]) -> PickerQuestion:
        """The step list as a checklist question: ↑/↓ + Space on a terminal, numbers otherwise (ui/pick.py)."""
        prompt = f"{self._name(module)}: pick the steps"
        choices = [keys.Choice(item.title, item.short, item.level) for item in items]

        def pick(console: Any, stream: Any, default: Any) -> list[str]:
            chosen = [i for i in default if isinstance(i, str)] if isinstance(default, list) else []
            if self.key_source is not None or keys.interactive(console, stream):
                marked = keys.pick_many(console, keys.question_text(prompt), choices,
                                        {n for n, item in enumerate(items) if item.id in chosen},
                                        keys=self.key_source, verbose=self.ctx.verbose)
                return [item.id for n, item in enumerate(items) if n in marked]
            console.print(Text.from_markup(keys.question_text(prompt)))
            widths = keys.columns(choices)
            for number, (item, choice) in enumerate(zip(items, choices, strict=True), start=1):
                body, _ = keys.choice_text(choice, item.id in chosen, widths, prefix=f"{number:>3}) ")
                keys.print_row(console, body)
            return pick_numbers(console, stream, "Steps", [item.id for item in items], chosen)

        return PickerQuestion("steps", prompt, kind="checklist", picker=pick,
                              detail="Safe and Recommended steps are on by default")

    def details(self, row: Row) -> None:
        """``i``: what the row does — its question and the dim line(s)."""
        self.console.print(Text(row.name, style="bold"))
        if row.group:
            self.ui.detail(row.module.choice_prompt)
            for module in row.members:
                hint = f" — {module.choice_hint}" if module.choice_hint else ""
                self.ui.detail(f"{module.choice_label or module.title}{hint}")
        else:
            module = row.module
            self.ui.detail(module.ask_prompt(self.ctx))
            self.ui.detail(module.ask_detail(self.ctx))
        if row.reason:
            self.ui.detail(f"not here: {row.reason}")  # in full; the row shows its short form
        elif self._liftable(row.module.id, self._raw.get(row.module.id, "")):
            self.ui.detail("runs after Applications, which installs what it needs in this run")

    # ------------------------------------------------------------ result
    def answers_of(self, module: Module) -> dict[str, Any]:
        """The answers a module plans with: saved values, else each question's default (``default_answers``)."""
        answers: dict[str, Any] = dict(module.chosen_answers()) if module.choice_group else {}
        saved = self.profile.section(module.profile_section)
        try:
            questions = module.questions(self.ctx)
        except (LinopError, OSError):
            return {**saved, **answers}
        for q in questions:
            if q.wanted(answers):
                answers[q.key] = saved.get(q.key, q.default)
        return answers

    def result(self, started: bool) -> OverviewResult:
        if not started:
            return OverviewResult(False, profile=self.profile)
        selected = self.selected()
        return OverviewResult(True, selected, {m: self.answers_of(self._by_id(m)) for m in selected}, self.profile)

    # ------------------------------------------------------------ screens
    def title(self) -> str:
        return f"[bold]{escape(DISPLAY_NAME)} {escape(__version__)} — choose what to apply[/]"

    def start_text(self) -> str:
        return f"[bold green]✔ Start — {len(self.selected())} selected[/]"

    def star_text(self) -> str:
        return f"{STAR_MARKS[self.star()]} ★ [bold]recommended settings[/]"

    def render(self, cursor: int) -> RenderableType:
        lines: list[RenderableType] = [Text.from_markup(self.title()),
                                       keys.line(self.start_text(), cursor == 0),
                                       keys.line(self.star_text(), cursor == 1)]
        lines += [keys.line(self.text(row), cursor == i + 2) for i, row in enumerate(self.rows)]
        lines.append(Text(HELP, style=keys.HELP_STYLE))
        return Group(*lines)

    def run(self) -> OverviewResult:
        self.prepare()
        if self.key_source is not None or keys.interactive(self.console, self.ui.stream):
            return self.run_keys()
        return self.run_numbered()

    def run_keys(self) -> OverviewResult:
        """The arrow-key screen; Ctrl+C here or in a sub-screen it opened quits like ``q``: nothing saved."""
        try:
            return self._run_keys()
        except KeyboardInterrupt:
            self.console.print(Text("Quit — nothing saved", style="dim"))
            return self.result(False)

    def _run_keys(self) -> OverviewResult:
        def handle(key: str, pos: int) -> Any:
            if key == "q":  # Esc never quits (owner 2026-12-12); Ctrl+C does, below
                return ("quit",)
            if pos == 0:
                return ("start",) if key == keys.ENTER else None
            if pos == 1:
                if key in (keys.SPACE, keys.ENTER):
                    self.recommended()
                return ("info", pos) if key == "i" else None
            row = self.rows[pos - 2]
            if key == "i":
                return ("info", pos)
            if key == keys.SPACE:
                self.toggle(row)
            elif key == keys.ENTER:
                if row.openable and row.tickable:
                    return ("open", pos)
                self.toggle(row)
            return None

        cursor = 0
        while True:
            action = keys.key_loop(self.console, self.render, len(self.rows) + 2, handle, start=cursor,
                                   keys=self.key_source, digit="")
            if action[0] == "quit":
                return self.result(False)
            if action[0] == "start":
                self.console.print(Text.from_markup(f"{keys.question_text('Start')} "
                                                    f"[green]{len(self.selected())} selected[/]"))
                return self.result(True)
            cursor = action[1]
            if action[0] == "info":
                if cursor == 1:
                    self.console.print(Text("recommended settings", style="bold"))
                    self.ui.detail("the recommended modules and answers; every row stays changeable")
                else:
                    self.details(self.rows[cursor - 2])
            else:
                row = self.rows[cursor - 2]
                self.open(row)
                cursor = 2 + self.rows.index(next(r for r in self.rows if r.name == row.name))

    def numbered_screen(self) -> list[Row]:
        """Prints the numbered form; returns the numbered (tickable) rows."""
        say = self.console.print
        say()
        say(Text.from_markup(self.title()))
        say(Text.from_markup(f"  {self.start_text()}  [dim](Enter)[/]"))
        say(Text.from_markup(f"  {self.star_text()}  [dim](r)[/]"))
        numbered = [r for r in self.rows if r.tickable]
        for number, row in enumerate(numbered, start=1):
            say(Text.from_markup(f"{number:>3}. {self.text(row)}"))
        for row in self.rows:
            if not row.tickable:
                say(Text.from_markup(self.text(row)))
        return numbered

    def run_numbered(self) -> OverviewResult:
        while True:
            numbered = self.numbered_screen()
            cmd = Prompt.ask(NUMBERED_HELP, console=self.console, stream=self.ui.stream, default="",
                             show_default=False).strip().lower()
            if not cmd:
                return self.result(True)
            if cmd in ("q", "quit"):
                return self.result(False)
            if cmd == "r":
                self.recommended()
                continue
            verb = cmd[0] if cmd[0] in "oi" else ""
            numbers = parse_numbers(cmd[1:] if verb else cmd, len(numbered))
            if not numbers:
                self.console.print(f"Unknown choice '{escape(cmd)}'", style="yellow")
                continue
            rows = [numbered[n - 1] for n in numbers]
            for row in rows:
                if verb == "i":
                    self.details(row)
                elif verb == "o":
                    if row.openable:
                        self.open(row)
                    else:
                        self.toggle(row)
                else:
                    self.toggle(row)


def overview(ctx: Context, ui: Asker, modules: Sequence[Module],
             *, key_source: keys.KeySource | None = None) -> OverviewResult:
    """Open the screen and return the selection (see the module docstring); nothing is written to disk."""
    return Overview(ctx, ui, modules, key_source=key_source).run()
