"""Coloured output (SYS-029): plan summaries and the final run summary (SYS-030).

Short by default (one line per action, D30); ``-v`` adds details (package names) and tables. File diffs are
always shown (D10). Everything printed also goes to the log file through ``RunLog``.
"""

from __future__ import annotations

from collections.abc import Sequence

from rich.markup import escape
from rich.table import Table

from fai_linop import DISPLAY_NAME, __version__
from fai_linop.core.log import RunLog
from fai_linop.core.module import Module, ModuleResult, Plan

STATUS_STYLE = {"completed": "green", "skipped": "yellow", "failed": "bold red", "partial": "yellow"}


class Reporter:
    def __init__(self, log: RunLog) -> None:
        self.log = log
        self.console = log.console

    def header(self) -> None:
        self.log.record("info", f"{DISPLAY_NAME} {__version__}")
        self.console.print(f"[bold cyan]{DISPLAY_NAME}[/] [dim]{__version__}[/]")

    def show_plan(self, module: Module, plan: Plan, verbose: bool) -> None:
        self.log.info(f"{module.title}: {len(plan.actions)} change(s)")
        for action in plan.actions:
            marks = []
            if action.one_way:
                marks.append("ONE-WAY, not covered by rollback")  # D16
            if action.needs_reboot:
                marks.append("reboot")
            if action.sudo:
                marks.append("sudo")
            suffix = f" ({', '.join(marks)})" if marks else ""
            self.log.info(f"  • {action.description}{suffix}", action=action.id, kind=action.kind)
            for detail in action.details:
                self.log.debug(f"      {detail}")
            if action.diff:  # always shown (D10)
                self.log.record("info", f"diff for {action.id}", diff=action.diff)
                for line in action.diff.splitlines():
                    style = "green" if line.startswith("+") else "red" if line.startswith("-") else "dim"
                    self.console.print(f"      {self.log.masker.mask(line)}", style=style, markup=False,
                                       highlight=False)
        for note in plan.notes:
            self.log.info(f"  note: {note}")

    def show_plans(self, items: Sequence[tuple[Module, Plan]], verbose: bool) -> None:
        if not items:
            self.log.info("No changes planned.")
            return
        for module, plan in items:
            self.show_plan(module, plan, verbose)
        if verbose:
            table = Table(title="Plan")
            table.add_column("Module")
            table.add_column("Changes", justify="right")
            table.add_column("Reversible")
            for module, plan in items:
                rev = "yes" if module.reversible and all(a.reversible for a in plan.actions) else "partial"
                table.add_row(escape(module.title), str(len(plan.actions)), rev)
            self.console.print(table)

    def show_report(self, results: Sequence[ModuleResult], dry_run: bool) -> None:
        if not results:
            return
        title = "Summary (dry run — nothing changed)" if dry_run else "Summary"
        table = Table(title=title)
        table.add_column("Module")
        table.add_column("Status")
        table.add_column("Done", justify="right")
        table.add_column("Failed", justify="right")
        table.add_column("Notes")
        for r in results:
            style = STATUS_STYLE.get(r.status, "")
            status = escape(r.status)
            table.add_row(escape(r.module_id), f"[{style}]{status}[/]" if style else status, str(len(r.done)),
                          str(len(r.failed)), escape(self.log.masker.mask("; ".join(r.messages))))
            self.log.record("info", "result", module=r.module_id, status=r.status, done=r.done, failed=r.failed,
                            messages=r.messages)
        self.console.print(table)
