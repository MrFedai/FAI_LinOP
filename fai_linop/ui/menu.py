"""Numbered main menu (brief §8, SYS-013) and rich prompts (D21, D34b — no curses / TUI, works over SSH).

A menu entry runs the staged flow (D30) for the modules registered under its key. An entry whose
modules have not been built yet says "not available yet" — never a fake success.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TextIO

from rich.markup import escape
from rich.prompt import Confirm, Prompt

from fai_linop.core.log import RunLog
from fai_linop.core.module import Module, ModuleResult, Plan, Question
from fai_linop.core.registry import Registry
from fai_linop.ui import keys
from fai_linop.ui.keys import detail_text, question_text
from fai_linop.ui.progress import ApplyList
from fai_linop.ui.report import Reporter


@dataclass(frozen=True)
class MenuEntry:
    number: str
    key: str  # modules declare `menu = key`
    title: str
    milestone: str  # when its modules arrive (shown with "not available yet")
    includes: tuple[str, ...] = ()  # further menu keys whose modules this entry also walks (in execution order)


MENU: tuple[MenuEntry, ...] = (
    # the owner's personal configuration (D26): fonts + Terminator, then the terminal / shell choices (M5)
    MenuEntry("1", "personal", "Personal Configuration", "M4", includes=("terminal",)),
    MenuEntry("2", "apps", "Applications", "M7"),
    MenuEntry("3", "terminal", "Terminal & Shell", "M5"),
    MenuEntry("4", "desktop", "Desktop Customization", "M6a"),
    MenuEntry("5", "gaming", "Gaming", "M8b"),
    MenuEntry("6", "security", "Cybersecurity", "M8a"),
    MenuEntry("7", "optimize", "Optimization", "M9"),
    MenuEntry("8", "debloat", "Debloat", "M9"),
    MenuEntry("9", "recovery", "Backup & Restore", "M10"),
    MenuEntry("10", "check", "Compatibility Check", "M2"),
)
FULL_RUN = "11"
FULL_RUN_ALIAS = "f"  # the letter of earlier builds still works
EXIT = "0"


class _Answers:
    """Wraps an input stream so that end of input raises EOFError like ``input()`` (rich would re-ask forever)."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def readline(self) -> str:
        line = self._stream.readline()
        if line == "":
            raise EOFError("end of input")
        return line.rstrip("\r\n")  # a blank line means "take the default", as with input()


class ConsoleUI:
    """``Interaction`` for the flows: rich prompts + Reporter. ``stream`` feeds answers in tests."""

    def __init__(self, log: RunLog, stream: TextIO | None = None) -> None:
        self.log = log
        self.console = log.console
        self.stream: Any = _Answers(stream) if stream is not None else None
        self.reporter = Reporter(log)

    # prompts --------------------------------------------------------------
    def detail(self, text: str) -> None:
        """What the next question does, one dim line before it (D37); the same in the ↑/↓ and numbered modes."""
        if text:
            self.console.print(detail_text(self.log.text(text)))
            self.log.record("info", text)

    def confirm(self, prompt: str, default: bool) -> bool:
        answer = Confirm.ask(question_text(prompt), default=default, console=self.console, stream=self.stream)
        self.log.record("info", f"{prompt} -> {'yes' if answer else 'no'}")
        return answer

    def ask(self, question: Question, default: Any) -> Any:
        self.detail(question.detail)
        picker = getattr(question, "picker", None)
        if picker is not None:  # a module's own rich checklist (M7 apps: apps/install.py PickerQuestion)
            answer = picker(self.console, self.stream, default)
            self.log.record("info", f"{question.prompt} -> {answer}", key=question.key)
            return answer
        if question.kind == "bool":
            return self.confirm(question.prompt, bool(default))
        if question.choices:
            answer = self.pick(question.prompt, question.choices, default, question.hints)
        else:
            default_s = None if default is None else str(default)
            answer = Prompt.ask(question_text(question.prompt), default=default_s, console=self.console,
                                stream=self.stream)
        self.log.record("info", f"{question.prompt} -> {answer}", key=question.key)
        return answer

    def pick(self, prompt: str, options: Sequence[str], default: Any = None,
             hints: dict[str, str] | None = None) -> str:
        """Numbered choice, one option per line with its example in brackets (v2.5 "1) agnoster (Powerline)").
        The answer is the number; the option's name is accepted too. Enter keeps the default."""
        options = list(options)
        hints = hints or {}
        if keys.interactive(self.console, self.stream):  # ↑/↓ + Enter on a terminal (D37)
            start = options.index(default) if default in options else 0
            return keys.pick_one(self.console, question_text(prompt), options, hints, start)
        self.console.print(question_text(prompt))
        for number, option in enumerate(options, 1):
            hint = f"  [dim]({escape(hints[option])})[/]" if hints.get(option) else ""
            self.console.print(f"  {number:>2}) [bold]{escape(option)}[/]{hint}")
        default_n = str(options.index(default) + 1) if default in options else None
        while True:
            raw = Prompt.ask(f"Select [1-{len(options)}]", default=default_n, console=self.console,
                             stream=self.stream).strip()
            if raw.isdigit() and 1 <= int(raw) <= len(options):
                return options[int(raw) - 1]
            if raw in options:
                return raw
            self.console.print(f"[red]Please enter a number from 1 to {len(options)}.[/]")

    def choose(self, prompt: str, choices: Sequence[str]) -> str:
        answer = Prompt.ask(prompt, choices=list(choices), console=self.console, stream=self.stream,
                            show_choices=False)
        self.log.record("info", f"{prompt} -> {answer}")
        return answer

    # report ---------------------------------------------------------------
    def show_plan(self, module: Module, plan: Plan, verbose: bool) -> None:
        self.reporter.show_plan(module, plan, verbose)

    def show_plans(self, items: Sequence[tuple[Module, Plan]], verbose: bool) -> None:
        self.reporter.show_plans(items, verbose)

    def show_report(self, results: Sequence[ModuleResult], dry_run: bool) -> None:
        self.reporter.show_report(results, dry_run)

    def apply_list(self, rows: Sequence[tuple[str, str]], known: Mapping[str, ModuleResult]) -> ApplyList:
        """The ticked list while modules apply (v4.3.2 K-3): live on a terminal, one line per module otherwise
        (the same test as the arrow-key lists: ``keys.interactive``)."""
        self.reporter.titles.update(dict(rows))
        return ApplyList(self.log, rows, known, live=keys.interactive(self.console, self.stream))


def entry_modules(entry: MenuEntry, registry: Registry) -> list[Module]:
    """The modules a menu entry runs: its own key plus ``includes``, in execution order, each once."""
    keys = (entry.key, *entry.includes)
    return [m for m in registry.modules() if m.menu in keys]


def render_menu(ui: ConsoleUI, registry: Registry, commands: Sequence[str] = ("check",)) -> None:
    """``commands``: menu keys served by a command instead of modules (check; recovery from M10)."""
    ui.console.print()
    for entry in MENU:
        available = bool(entry_modules(entry, registry)) or entry.key in commands
        suffix = "" if available else f"  [dim]({_unavailable(entry, registry)})[/]"
        ui.console.print(f"{entry.number:>3}. {entry.title}{suffix}")
    full = "" if len(registry) else "  [dim](not available yet)[/]"
    ui.console.print(f"{FULL_RUN:>3}. Full staged run (every module in order){full}")
    ui.console.print(f"{EXIT:>3}. Exit")


def run_menu(
    ui: ConsoleUI,
    registry: Registry,
    *,
    run_modules: Callable[[list[Module]], int],
    run_check: Callable[[], int],
    run_recovery: Callable[[], int] | None = None,
) -> int:
    """Loop until Exit. Returns the exit code of the last action that ran (0 when nothing ran).
    ``run_recovery`` serves menu 9 (Backup & Restore: runs, rollback, resume, Smart Factory Reset — M10)."""
    choices = [e.number for e in MENU] + [FULL_RUN, FULL_RUN_ALIAS, FULL_RUN_ALIAS.upper(), EXIT]
    commands = ("check", "recovery") if run_recovery is not None else ("check",)
    code = 0
    while True:
        render_menu(ui, registry, commands)
        picked = ui.choose(f"Select [0-{FULL_RUN}]", choices).lower()
        if picked == EXIT:
            return code
        if picked in (FULL_RUN, FULL_RUN_ALIAS):
            modules, title = registry.flow(), "Full staged run"
        else:
            entry = next(e for e in MENU if e.number == picked)
            if entry.key == "check":
                code = run_check()
                continue
            if entry.key == "recovery" and run_recovery is not None:
                code = run_recovery()
                continue
            code = _run_onward(ui, registry, entry, run_modules, code)
            continue
        if not modules:
            ui.log.warning(f"{title}: not available yet (no module is registered for it in this build).")
            continue
        code = run_modules(modules)


def _run_onward(ui: ConsoleUI, registry: Registry, entry: MenuEntry,
                run_modules: Callable[[list[Module]], int], code: int) -> int:
    """v2.5 ArCoN flow: when a section finishes, offer the next one in menu order (Enter = yes, n = back to the
    menu). Sections without modules, commands (check, recovery) and modules this chain already ran are passed over."""
    ran: set[str] = set()
    current: MenuEntry | None = entry
    while current is not None:
        modules = [m for m in entry_modules(current, registry) if m.id not in ran]
        if not modules:
            ui.log.warning(f"{current.title}: {_unavailable(current, registry, detail=True)}")
            return code
        code = run_modules(modules)
        ran.update(m.id for m in modules)
        current = _next_entry(current, registry, ran)
        if current is not None and not ui.confirm(f"Continue with {current.number}. {current.title}?", True):
            return code
    return code


def _unavailable(entry: MenuEntry, registry: Registry, *, detail: bool = False) -> str:
    """Why an entry has no module to run: every module deferred (D38 e) or none built yet."""
    deferred = [pair for key in (entry.key, *entry.includes) for pair in registry.deferred_for_menu(key)]
    if deferred:
        if not detail:
            return "deferred"
        return "deferred (D38): " + "; ".join(f"{m.title}: {reason}" for m, reason in deferred)
    if not detail:
        return "not available yet"
    return "not available yet (no module is registered for it in this build)."


def _next_entry(entry: MenuEntry, registry: Registry, ran: set[str]) -> MenuEntry | None:
    later = MENU[MENU.index(entry) + 1:]
    for candidate in later:
        if any(m.id not in ran for m in entry_modules(candidate, registry)):
            return candidate
    return None
