"""`linop rollback [run-id]` (REC-013, REC-015, D6 hybrid rollback).

Walks the run's journal backwards, module by module (the module applied last is undone first), and calls each
module's own ``rollback(ctx, entries)`` with that module's journal entries. Files come back from the run's
verified per-file backups (bytes, mode, owner). Before anything is touched:

* every backup copy the run recorded is verified (sha256); one missing or corrupt copy refuses the whole
  rollback with the reasons — never a half restore;
* a run that was already rolled back, a rollback run, a run that changed nothing, and a run whose modules were
  changed again by a newer run (roll that one back first) are refused.

Honest report (D6, D16): package installs are listed as NOT rolled back (removing packages could take
dependencies the system needs; FAI_LinOP never claims it); ONE-WAY steps and irreversible modules are listed as
not undone. When a filesystem snapshot was taken before the run, the exact command that restores the whole
system from it is printed — FAI_LinOP does not run it (it needs a reboot and discards everything after it).
Each current file is backed up into the rollback run's own backup folder before it is replaced.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from fai_linop.core.backup import BackupRecord, BackupStore, sha256_file
from fai_linop.core.errors import LinopError
from fai_linop.core.module import Context, ModuleResult
from fai_linop.core.registry import Registry
from fai_linop.core.runner import CommandRunner
from fai_linop.core.state import COMPLETED, FAILED, MODULE, RUN, SKIPPED, STARTED
from fai_linop.recovery.runs import ROLLBACK, RunInfo
from fai_linop.recovery.snapshot import restore_hint


class RollbackStore(BackupStore):
    """The rolled-back run's backups; each restore first saves the current file into ``safety`` (this run)."""

    def __init__(self, root: Path, runner: CommandRunner, *, safety: BackupStore, dry_run: bool = False) -> None:
        super().__init__(root, runner, dry_run=dry_run)
        self.safety = safety

    def restore(self, record: BackupRecord) -> None:
        reason = self.problem(record)
        if reason is None and not self.dry_run and Path(record.original).is_file():
            self.safety.backup(Path(record.original))
        super().restore(record)


@dataclass
class RollbackReport:
    run_id: str
    results: list[ModuleResult] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)  # why nothing was done
    not_undone: list[str] = field(default_factory=list)  # ONE-WAY steps / irreversible modules (D16)
    packages: list[str] = field(default_factory=list)  # installed by the run, NOT rolled back (D6)
    snapshot: str = ""  # how to restore the pre-run snapshot, when one was taken
    dry_run: bool = False

    @property
    def ok(self) -> bool:
        return not self.refused and all(r.status != FAILED and r.status != "partial" for r in self.results)


# ===================================================================== analysis (read-only)
def applied_modules(entries: list[dict[str, Any]]) -> list[str]:
    """Modules in the order they started changing something (module-level apply, else their first applied step)."""
    order: list[str] = []
    for e in entries:
        module = str(e.get("module") or "")
        if not module or module in order or e.get("dry_run"):
            continue
        if e.get("phase") == "apply" and e.get("status") in (STARTED, COMPLETED):
            order.append(module)
    return order


def backup_records(store: BackupStore, entries: list[dict[str, Any]]) -> list[BackupRecord]:
    """Every backup the run made: the run's manifest plus records embedded in journal entries."""
    records = {r.original: r for r in store.records()}
    for e in entries:
        embedded = e.get("backup")
        if isinstance(embedded, dict):
            try:
                rec = BackupRecord(**embedded)
            except TypeError:
                continue
            if not rec.dry_run:
                records.setdefault(rec.original, rec)
    return list(records.values())


def newer_conflicts(run: RunInfo, runs: list[RunInfo]) -> list[str]:
    """Newer runs (not rolled back) that changed one of this run's modules again."""
    mine = set(applied_modules(run.entries))
    out = []
    for other in runs:
        if other.id <= run.id or other.flow == ROLLBACK or other.rolled_back_by:
            continue
        overlap = mine & set(applied_modules(other.entries))
        if overlap:
            out.append(f"{other.id} ({', '.join(sorted(overlap))})")
    return out


def install_entries(entries: list[dict[str, Any]]) -> list[tuple[dict[str, Any], list[str]]]:
    """Every completed, real package install step (phase apply / retry) with the names it installed.

    The names come from the completed entry, else from its STARTED entry (apps/install.py records the batch's names
    only when it starts). Removal steps (debloat ``removed`` / ``reinstall``) are not installs."""
    started: dict[tuple[Any, Any], list[str]] = {}
    out: list[tuple[dict[str, Any], list[str]]] = []
    for e in entries:
        if e.get("kind") != "package" or e.get("dry_run") or e.get("phase") not in ("apply", "retry") \
                or "removed" in e or "reinstall" in e:
            continue
        raw = e.get("packages") or e.get("package")
        names = [str(n) for n in raw] if isinstance(raw, list) else [str(raw)] if raw else []
        key = (e.get("module"), e.get("action"))
        if e.get("status") == STARTED:
            started[key] = names
        elif e.get("status") == COMPLETED:
            out.append((e, names or started.pop(key, [])))
    return out


def installed_names(entries: list[dict[str, Any]], *, skip_module: str = "") -> list[str]:
    """Package names FAI_LinOP installed according to ``entries`` (``skip_module``: a module whose package steps
    are not installs, e.g. the reset's own removals)."""
    names = [n for e, found in install_entries(entries) if e.get("module") != skip_module for n in found]
    return list(dict.fromkeys(names))


def packages_installed(entries: list[dict[str, Any]]) -> list[str]:
    found: list[str] = []
    for e, names in install_entries(entries):
        for name in names or [e.get("action")]:
            label = f"{e.get('module')}: {name}"
            if label not in found:
                found.append(label)
    return found


def one_way_steps(entries: list[dict[str, Any]], registry: Registry) -> list[str]:
    out: list[str] = []
    for e in entries:
        if e.get("one_way") and e.get("status") in (STARTED, COMPLETED) and not e.get("dry_run"):
            label = f"{e.get('module')}: {e.get('action')} (ONE-WAY, D16)"
            if label not in out:
                out.append(label)
    for module_id in applied_modules(entries):
        module = registry.get(module_id)
        if module is not None and not module.reversible:
            out.append(f"{module_id}: the whole module is ONE-WAY (D16)")
    return out


def snapshot_hint(entries: list[dict[str, Any]]) -> str:
    entry = next((e for e in entries if e.get("action") == "snapshot" and e.get("status") == COMPLETED), None)
    return restore_hint(str(entry.get("tool") or ""), str(entry.get("ref") or "")) if entry else ""


def refusals(run: RunInfo, runs: list[RunInfo], store: BackupStore) -> list[str]:
    if run.flow == ROLLBACK:
        return [f"run {run.id} is itself a rollback; its replaced files are in its own backup folder"]
    if run.rolled_back_by:
        return [f"run {run.id} was already rolled back by run {run.rolled_back_by}"]
    if not run.changed:
        return [f"run {run.id} changed nothing; there is nothing to roll back"]
    conflicts = newer_conflicts(run, runs)
    if conflicts:
        return [f"newer run(s) changed the same modules again — roll them back first: {'; '.join(conflicts)}"]
    return store.verify_all(backup_records(store, run.entries))


# ===================================================================== rollback
def rollback_run(ctx: Context, registry: Registry, run: RunInfo, runs: list[RunInfo]) -> RollbackReport:
    """Undo ``run`` (see module docstring). ``ctx`` is the rollback run's own context (its journal, its backups)."""
    report = RollbackReport(run.id, dry_run=ctx.dry_run)
    store = RollbackStore(ctx.paths.backup_dir(run.id), ctx.runner, safety=ctx.backup, dry_run=ctx.dry_run)
    report.packages = packages_installed(run.entries)
    report.not_undone = one_way_steps(run.entries, registry)
    report.snapshot = snapshot_hint(run.entries)
    journal = ctx.journal
    modules = list(reversed(applied_modules(run.entries)))
    journal.record("", RUN, STARTED, phase="start", flow=ROLLBACK, target=run.id, modules=modules)
    report.refused = refusals(run, runs, store)
    if report.refused:
        journal.record("", RUN, SKIPPED, phase="rollback", message="; ".join(report.refused))
        return report
    rb_ctx = replace(ctx, backup=store)
    for module_id in modules:
        entries = [e for e in run.entries if e.get("module") == module_id]
        module = registry.get(module_id)
        journal.record(module_id, MODULE, STARTED, phase="rollback")
        try:
            result = module.rollback(rb_ctx, entries) if module is not None else rollback_files(rb_ctx, module_id,
                                                                                                    entries)
        except LinopError as exc:
            result = ModuleResult(module_id, status=FAILED, messages=[str(exc)])
        status = {COMPLETED: COMPLETED, SKIPPED: SKIPPED}.get(result.status, FAILED)
        journal.record(module_id, MODULE, status, phase="rollback", done=result.done, failed=result.failed,
                       messages=result.messages)
        report.results.append(result)
    journal.record("", RUN, COMPLETED if report.ok else FAILED, phase="report", target=run.id)
    return report


def rollback_files(ctx: Context, module_id: str, entries: list[dict[str, Any]]) -> ModuleResult:
    """Undo journaled file writes of a step owner that is not a registered module (`linop dotfiles deploy`):
    restore the verified backup of an overwritten file; remove a created file unless it changed since."""
    result = ModuleResult(module_id)
    for entry in reversed(entries):
        if entry.get("kind") != "file" or entry.get("status") != STARTED or not entry.get("path"):
            continue
        path = Path(str(entry["path"]))
        step = f"restore:{path}"
        if entry.get("created"):
            if not path.is_file():
                continue
            if sha256_file(path) != entry.get("after"):
                result.messages.append(f"{path}: changed after FAI_LinOP wrote it — kept")
                continue
            if not ctx.dry_run:
                path.unlink()
            result.done.append(step)
            continue
        record = ctx.backup.get(path)
        if record is None:
            result.failed.append(step)
            result.messages.append(f"{path}: no backup recorded — not restored")
            continue
        ctx.backup.restore(record)
        result.done.append(step)
    if result.failed:
        result.status = FAILED if not result.done else "partial"
    elif not result.done:
        result.status = SKIPPED
    return result
