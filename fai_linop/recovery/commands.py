"""The recovery commands of `linop` (REC-009, REC-013, REC-015, D19, D21): runs, rollback, resume, reset and menu 9.

cli.py parses the arguments and builds the Context; these functions print (rich) and return an exit code. Every
change goes through the module / rollback code and the CommandRunner; a dry run shows the same preview and
changes nothing.
"""

from __future__ import annotations

from collections.abc import Sequence

from rich.table import Table

from fai_linop.core.backup import BackupStore
from fai_linop.core.errors import ExitCode
from fai_linop.core.flow import BatchFlow, Interaction
from fai_linop.core.journal import Journal
from fai_linop.core.module import Context, Question
from fai_linop.core.preflight import Preflight
from fai_linop.core.registry import Registry
from fai_linop.core.state import COMPLETED, FAILED, RunLock
from fai_linop.recovery.reset import WORD, ResetModule, ResetPlan
from fai_linop.recovery.resume import ResumePoint, find_interrupted, resume_point
from fai_linop.recovery.rollback import (
    RollbackReport,
    applied_modules,
    backup_records,
    one_way_steps,
    packages_installed,
    refusals,
    remaining,
    rollback_run,
    snapshot_hint,
)
from fai_linop.recovery.runs import ROLLBACK, RunInfo, list_runs
from fai_linop.recovery.snapshot import end_of_run_hint, take_snapshot
from fai_linop.ui.menu import ConsoleUI


# ===================================================================== linop runs
def show_runs(ctx: Context, limit: int = 20) -> int:
    """`linop runs`: id, date, flow, modules, status (newest first); -v shows every run and every module."""
    runs = [r for r in list_runs(ctx.paths) if r.id != ctx.journal.run_id]
    log = ctx.log
    if not runs:
        log.info(f"No runs journaled yet ({ctx.paths.runs_dir}).")
        return int(ExitCode.OK)
    shown = runs if ctx.verbose else runs[:limit]
    table = Table(title=f"Runs ({len(shown)} of {len(runs)}, newest first)")
    for column in ("Run id", "Date (UTC)", "Flow", "Modules", "Status"):
        table.add_column(column)
    for run in shown:
        table.add_row(run.id, run.date, run.flow or "-", modules_cell(run.modules, ctx.verbose), status_cell(run))
    log.console.print(table)
    log.record("info", "runs", runs=[{"id": r.id, "status": shown_status(r)} for r in shown])
    if any(r.status == "interrupted" for r in runs[:1]):
        command = "linop rollback" if runs[0].flow == ROLLBACK else "linop resume"
        log.warning(f"The newest run {runs[0].id} was interrupted: `{command}` continues it.")
    return int(ExitCode.OK)


def modules_cell(modules: Sequence[str], verbose: bool) -> str:
    if verbose or len(modules) <= 3:
        return ", ".join(modules) or "-"
    return f"{', '.join(modules[:3])} … (+{len(modules) - 3})"


def shown_status(run: RunInfo) -> str:
    return "partial" if run.partial else run.status


def status_cell(run: RunInfo) -> str:
    extra = []
    if run.flow == ROLLBACK and run.target:
        extra.append(f"undid {run.target}")
    elif run.target:
        extra.append(f"resumed {run.target}")
    if run.rolled_back_by:
        extra.append(f"rolled back by {run.rolled_back_by}")
    elif run.partly_rolled_back_by:
        extra.append(f"partly rolled back by {run.partly_rolled_back_by}")
    return shown_status(run) + (f" ({'; '.join(extra)})" if extra else "")


# ===================================================================== linop rollback
def pick_target(runs: list[RunInfo], run_id: str | None) -> RunInfo | None:
    """``run_id`` when given; otherwise the newest run that changed something and was not rolled back."""
    if run_id:
        return next((r for r in runs if r.id == run_id), None)
    return next((r for r in runs if r.flow != ROLLBACK and r.changed and not r.rolled_back_by), None)


def preview(ctx: Context, registry: Registry, run: RunInfo, runs: list[RunInfo]) -> list[str]:
    """Print what a rollback of ``run`` does and does not do; returns the refusals (read-only)."""
    log = ctx.log
    store = BackupStore(ctx.paths.backup_dir(run.id), ctx.runner, dry_run=True)
    modules = list(reversed(applied_modules(run.entries)))
    log.info(f"Rollback of run {run.id} ({run.date}, {run.flow or 'unknown flow'}): "
             f"{len(modules)} module(s), newest first: {', '.join(modules) or 'none'}")
    records = backup_records(store, run.entries)
    log.info(f"  {len(records)} backed-up file(s) are verified (sha256) before anything is restored")
    if ctx.verbose:
        for record in records:
            log.debug(f"    {record.original}")
    for line in packages_installed(run.entries):
        log.warning(f"  NOT rolled back (package install, D6): {line}")
    for line in one_way_steps(run.entries, registry):
        log.warning(f"  NOT undone: {line}")
    hint = snapshot_hint(run.entries)
    if hint:
        log.info(f"  Whole-system restore from the pre-run snapshot (run it yourself): {hint}")
    final = end_of_run_hint(run.entries)
    if final:  # K-1: kept, not undone — the restore point of the finished system
        log.info(f"  The snapshot of the finished system stays (restore it yourself): {final}")
    found = refusals(run, runs, store)
    for reason in found:
        log.error(f"  refused: {reason}")
    if run.partly_rolled_back_by and not found:  # V6: an unfinished rollback goes on with what it left
        log.info(f"partly rolled back by {run.partly_rolled_back_by}: "
                 f"{remaining(ctx, registry, run).steps} step(s) left")
    return found


def run_rollback(ctx: Context, registry: Registry, ui: Interaction, run_id: str | None, *, yes: bool) -> int:
    """`linop rollback [run-id]` (REC-013, REC-015)."""
    log = ctx.log
    runs = [r for r in list_runs(ctx.paths) if r.id != ctx.journal.run_id]
    run = pick_target(runs, run_id)
    if run is None:
        log.error(f"run {run_id} not found (see `linop runs`)" if run_id else "no run to roll back (see `linop runs`)")
        return int(ExitCode.FAILURE if run_id else ExitCode.OK)
    if preview(ctx, registry, run, runs):
        return int(ExitCode.FAILURE)
    if ctx.dry_run:
        report = rollback_run(ctx, registry, run, runs)
        show_rollback(ctx, report)
        log.info("Dry run: nothing was restored.")
        return int(ExitCode.OK)
    if not yes and not ui.confirm(f"Roll back run {run.id}?", False):
        log.warning("Nothing rolled back.")
        return int(ExitCode.OK)
    with RunLock(ctx.paths.lock_file):
        report = rollback_run(ctx, registry, run, runs)
    show_rollback(ctx, report)
    if report.refused:
        return int(ExitCode.FAILURE)
    return int(ExitCode.OK if report.ok else ExitCode.PARTIAL)


def show_rollback(ctx: Context, report: RollbackReport) -> None:
    log = ctx.log
    for reason in report.refused:
        log.error(f"rollback refused: {reason}")
    for result in report.results:
        text = f"{result.module_id}: {result.status} ({len(result.done)} restored, {len(result.failed)} failed)"
        if result.status == COMPLETED:
            log.success(text)
        elif result.status in (FAILED, "partial"):
            log.error(text)
        else:
            log.info(text)
        for message in result.messages:
            log.info(f"  {message}")
    for path in report.kept:
        log.warning(f"{path}: changed since the earlier rollback — kept")
    if report.packages:
        log.warning(f"{len(report.packages)} package install(s) were NOT rolled back (D6): remove them by hand "
                    "if wanted — see the list above")
    if report.not_undone:
        log.warning(f"{len(report.not_undone)} ONE-WAY step(s) were not undone (D16)")


# ===================================================================== linop resume / apply
def interrupted_point(ctx: Context, run_id: str | None = None) -> ResumePoint | None:
    runs = list_runs(ctx.paths)
    run = find_interrupted(ctx.paths, run_id, runs)
    return resume_point(run, runs) if run is not None else None


def run_resume(ctx: Context, registry: Registry, ui: Interaction, preflight: Preflight, run_id: str | None, *,
               yes: bool) -> int:
    """`linop resume [run-id]` (REC-009): continue an interrupted run from its journal."""
    log = ctx.log
    point = interrupted_point(ctx, run_id)
    if point is None:
        log.info(f"Run {run_id} is not an interrupted run; nothing to resume." if run_id
                 else "No interrupted run: nothing to resume.")
        return int(ExitCode.OK)
    log.warning(f"Resuming: {point.describe()}")
    modules = [m for m in registry.modules() if m.id in point.modules]
    in_flow = {m.id for m in modules}
    for module_id in point.modules:
        if module_id not in in_flow:
            log.warning(f"{module_id}: deferred (D38), not resumed")
    flow = BatchFlow(ctx, ui, preflight, snapshot=take_snapshot, resume=point)
    if ctx.dry_run:
        return int(flow.run(modules).exit_code)
    with RunLock(ctx.paths.lock_file):
        return int(flow.run(modules, yes=yes).exit_code)


# ===================================================================== linop reset
def run_reset(ctx: Context, ui: Interaction, *, confirm: str | None, interactive: bool,
              module: ResetModule | None = None) -> int:
    """`linop reset` and menu 9 (D19): questions → explicit plan → typed confirmation → backup → apply."""
    log = ctx.log
    module = module or ResetModule()
    if not interactive and confirm is None and not ctx.dry_run:
        log.error(f"Smart Factory Reset needs the typed confirmation: without a terminal pass --confirm {WORD}. "
                  "Nothing was changed.")
        return int(ExitCode.USAGE)
    if interactive and not ctx.dry_run and not ui.confirm("Start the Smart Factory Reset?", False):
        log.warning("Nothing was changed.")
        return int(ExitCode.OK)
    answers = {q.key: (ui.ask(q, q.default) if interactive else q.default) for q in module.questions(ctx)}
    plan = module.plan(ctx, answers)
    assert isinstance(plan, ResetPlan)
    ui.show_plan(module, plan, True)  # every path and package by name (D19), not only with -v
    if plan.empty:
        log.success("Smart Factory Reset: nothing to clean.")
        return int(ExitCode.OK)
    if ctx.dry_run:
        log.info("Dry run: nothing was deleted or removed.")
        return int(ExitCode.OK)
    if confirm is None:
        prompt = f"Type {WORD} to delete and remove everything listed above"
        confirm = str(ui.ask(Question("confirm", prompt, kind="text", default=""), "") or "")
    answers["confirm"] = confirm
    problems = module.validate(ctx, answers)
    if problems:
        for problem in problems:
            log.error(f"refused: {problem.message}")
        ctx.journal.record(module.id, "module", "skipped", phase="confirm", message=problems[0].message)
        return int(ExitCode.ABORTED)
    with RunLock(ctx.paths.lock_file):
        ctx.journal.record("", "run", "started", phase="start", flow="reset", modules=[module.id])
        ctx.journal.record(module.id, "module", "started", phase="apply")
        result = module.apply(ctx, plan)
        if result.status != FAILED:
            for check in module.verify(ctx, plan):
                if not check.ok:
                    result.status = "partial"
                    result.messages.append(f"verify failed: {check.name} {check.detail}".strip())
        status = result.status if result.status in (COMPLETED, FAILED) else FAILED
        ctx.journal.record(module.id, "module", status, phase="verify", done=result.done, failed=result.failed,
                           messages=result.messages, partial=True if result.status == "partial" else None)  # V5
        ctx.journal.record("", "run", status, phase="report")
    ui.show_report([result], ctx.dry_run)
    if result.status == COMPLETED:
        log.success(f"Smart Factory Reset done. Backups: {ctx.backup.root} — `linop rollback` restores the files.")
        return int(ExitCode.OK)
    return int(ExitCode.PARTIAL if result.done else ExitCode.FAILURE)


def mark_aborted(journal: Journal) -> None:
    """Ctrl+C at a question: close the run as "aborted" so the next start does not offer a resume (v4.1.2 103).

    Only when no step was started: a step that began and never ended stays "interrupted" (a real resume point).
    """
    entries = journal.entries
    started = any(e.get("action") == "run" and e.get("status") == "started" for e in entries)
    ended = any(e.get("action") == "run" and e.get("status") != "started" for e in entries)
    if not started or ended:
        return
    pending: dict[tuple[object, object], bool] = {}
    for e in entries:
        if e.get("action") != "run":
            pending[(e.get("module"), e.get("action"))] = e.get("status") == "started"
    if not any(pending.values()):
        journal.record("", "run", "skipped", phase="abort")


# ===================================================================== menu 9
RECOVERY_CHOICES = ("1", "2", "3", "4", "0")


def run_recovery_menu(ctx: Context, registry: Registry, ui: ConsoleUI, preflight: Preflight) -> int:
    """Menu 9 Backup & Restore: list runs, roll back the latest run, resume, Smart Factory Reset."""
    console = ctx.log.console
    console.print()
    for number, text in (("1", "List runs"), ("2", "Roll back the latest run"), ("3", "Resume an interrupted run"),
                         ("4", "Smart Factory Reset"), ("0", "Back")):
        console.print(f"{number:>3}. {text}")
    picked = ui.choose("Choose", list(RECOVERY_CHOICES))
    if picked == "1":
        return show_runs(ctx)
    if picked == "2":
        return run_rollback(ctx, registry, ui, None, yes=False)
    if picked == "3":
        return run_resume(ctx, registry, ui, preflight, None, yes=False)
    if picked == "4":
        return run_reset(ctx, ui, confirm=None, interactive=True)
    return int(ExitCode.OK)
