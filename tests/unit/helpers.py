"""Test-only modules and helpers (imported by the unit tests; never registered in the product)."""

from __future__ import annotations

from rich.console import Console

from fai_linop.core.module import Action, Check, Module, Plan, Problem, Question


def output(console: Console) -> str:
    return console.file.getvalue()  # type: ignore[attr-defined]


class DemoModule(Module):
    """Plans two commands (one with sudo that needs a reboot) from a question answer."""

    id = "demo.echo"
    title = "Demo"
    menu = "terminal"
    order = 10

    def questions(self, ctx):
        return [Question("word", "Which word?", kind="text", default="hello")]

    def plan(self, ctx, answers):
        return Plan(self.id, [
            Action("say", f"say {answers['word']}", argv=("echo", answers["word"])),
            Action("tune", "tune a setting", argv=("sysctl", "-w", "vm.demo=1"), sudo=True, needs_reboot=True,
                   details=["vm.demo 0 -> 1"], diff="-vm.demo=0\n+vm.demo=1"),
        ])

    def verify(self, ctx, plan):
        return [Check("echo", True)]


class EmptyModule(Module):
    """Already configured: empty plan (idempotent re-run)."""

    id = "demo.empty"
    title = "Empty"
    menu = "terminal"
    order = 20

    def plan(self, ctx, answers):
        return Plan(self.id)


class BlockedModule(Module):
    """Unsupported here: validate() returns a blocking problem, never raises."""

    id = "demo.blocked"
    title = "Blocked"
    menu = "desktop"
    order = 30

    def validate(self, ctx, answers):
        return [Problem("needs a desktop that is not running")]

    def plan(self, ctx, answers):  # pragma: no cover - never reached
        raise AssertionError("plan() must not run for a blocked module")
