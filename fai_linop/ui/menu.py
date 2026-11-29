"""Numbered main menu (brief §8, SYS-013) and rich prompts (D21, D34b — no curses / TUI, works over SSH).

A menu entry runs the staged flow (D30) for the modules registered under its key. An entry whose
modules have not been built yet says "not available yet" — never a fake success.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, TextIO

from rich.prompt import Confirm, Prompt

from fai_linop.core.log import RunLog
from fai_linop.core.module import Module, ModuleResult, Plan, Question
from fai_linop.core.registry import Registry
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
FULL_RUN = "f"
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
    def confirm(self, prompt: str, default: bool) -> bool:
        answer = Confirm.ask(prompt, default=default, console=self.console, stream=self.stream)
        self.log.record("info", f"{prompt} -> {'yes' if answer else 'no'}")
        return answer

    def ask(self, question: Question, default: Any) -> Any:
        picker = getattr(question, "picker", None)
        if picker is not None:  # a module's own rich checklist (M7 apps: apps/install.py PickerQuestion)
            answer = picker(self.console, self.stream, default)
            self.log.record("info", f"{question.prompt} -> {answer}", key=question.key)
            return answer
        if question.kind == "bool":
            return self.confirm(question.prompt, bool(default))
        choices = list(question.choices) or None
        default_s = None if default is None else str(default)
        answer = Prompt.ask(question.prompt, choices=choices, default=default_s, console=self.console,
                            stream=self.stream)
        self.log.record("info", f"{question.prompt} -> {answer}", key=question.key)
        return answer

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


def entry_modules(entry: MenuEntry, registry: Registry) -> list[Module]:
    """The modules a menu entry runs: its own key plus ``includes``, in execution order, each once."""
    keys = (entry.key, *entry.includes)
    return [m for m in registry.modules() if m.menu in keys]


def render_menu(ui: ConsoleUI, registry: Registry, commands: Sequence[str] = ("check",)) -> None:
    """``commands``: menu keys served by a command instead of modules (check; recovery from M10)."""
    ui.console.print()
    for entry in MENU:
        available = bool(entry_modules(entry, registry)) or entry.key in commands
        suffix = "" if available else f"  [dim](not available yet — {entry.milestone})[/]"
        ui.console.print(f"{entry.number:>3}. {entry.title}{suffix}")
    full = "" if len(registry) else "  [dim](not available yet)[/]"
    ui.console.print(f"{FULL_RUN.upper():>3}. Full staged run (every module in order){full}")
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
    choices = [e.number for e in MENU] + [FULL_RUN, FULL_RUN.upper(), EXIT]
    commands = ("check", "recovery") if run_recovery is not None else ("check",)
    code = 0
    while True:
        render_menu(ui, registry, commands)
        picked = ui.choose("Choose", choices).lower()
        if picked == EXIT:
            return code
        if picked == FULL_RUN:
            modules, title = registry.modules(), "Full staged run"
        else:
            entry = next(e for e in MENU if e.number == picked)
            if entry.key == "check":
                code = run_check()
                continue
            if entry.key == "recovery" and run_recovery is not None:
                code = run_recovery()
                continue
            modules, title = entry_modules(entry, registry), entry.title
        if not modules:
            ui.log.warning(f"{title}: not available yet (no module is registered for it in this build).")
            continue
        code = run_modules(modules)
