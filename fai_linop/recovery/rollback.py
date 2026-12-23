"""`linop rollback [run-id]` (REC-013, REC-015, D6 hybrid rollback).

Walks the run's journal backwards, module by module (the module applied last is undone first), and calls each
module's own ``rollback(ctx, entries)`` with that module's journal entries. Files come back from the run's
verified per-file backups (bytes, mode, owner). Before anything is touched:

* every backup copy the run recorded is verified (sha256); one missing or corrupt copy refuses the whole
  rollback with the reasons — never a half restore;
* a run that was already rolled back, a rollback run, a run that changed nothing, and a run whose modules were
  changed again by a newer run (roll that one back first) are refused.

A rollback that failed or was interrupted is continued, not refused (V6). While it works, a rollback journals every
command and file restore that succeeded (``op``) and the state of the run's files (``files``). The next attempt finds
the steps left in one common place (``remaining``), so the modules' own ``rollback()`` stay as they are: each journal
entry is asked, in a dry run, what undoing it would do; an entry whose work is already journaled as done is left out,
and so is a file that changed after the earlier attempt — it is kept and reported by name.

Honest report (D6, D16): package installs are listed as NOT rolled back (removing packages could take
dependencies the system needs; FAI_LinOP never claims it); ONE-WAY steps and irreversible modules are listed as
not undone. When a filesystem snapshot was taken before the run, the exact command that restores the whole
system from it is printed — FAI_LinOP does not run it (it needs a reboot and discards everything after it).
Each current file is backed up into the rollback run's own backup folder before it is replaced.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from fai_linop.core.backup import BackupRecord, BackupStore, sha256_file
from fai_linop.core.errors import LinopError
from fai_linop.core.journal import Journal
from fai_linop.core.module import Context, Module, ModuleResult
from fai_linop.core.registry import Registry
from fai_linop.core.runner import CommandRunner, Result
from fai_linop.core.state import COMPLETED, FAILED, MODULE, RUN, SKIPPED, STARTED
from fai_linop.recovery.runs import ROLLBACK, RunInfo
from fai_linop.recovery.snapshot import restore_hint

Entry = dict[str, Any]


# ===================================================================== what a rollback does, step by step (V6)
def command_op(argv: Sequence[str], options: dict[str, Any]) -> str:
    """Identity of one undo command (a hash: its input may be a whole settings dump)."""
    key = json.dumps([[str(a) for a in argv], bool(options.get("sudo")), options.get("input")])
    return "command:" + hashlib.sha256(key.encode("utf-8", "surrogateescape")).hexdigest()


def file_op(original: str) -> str:
    return f"file:{original}"


class RecordingRunner(CommandRunner):
    """The run's runner; every changing command that succeeded is handed to ``done`` (journaled at once, so an
    interrupted rollback knows it too)."""

    def __init__(self, inner: CommandRunner, done: Callable[[str], None]) -> None:
        super().__init__(dry_run=inner.dry_run, log=inner.log, default_timeout=inner.default_timeout)
        self.inner, self.done, self.calls = inner, done, inner.calls

    def run(self, argv: Sequence[str], **options: Any) -> Result:  # type: ignore[override]
        res = self.inner.run(argv, **options)
        if res.ok and options.get("mutating", True) and not res.dry_run:
            self.done(command_op(argv, options))
        return res

    def which(self, name: str) -> str | None:
        return self.inner.which(name)

    def _execute(self, argv: tuple[str, ...], **options: Any) -> Result:  # type: ignore[override]
        return self.inner._execute(argv, **options)


class ProbeRunner(RecordingRunner):
    """Runs nothing that changes the system: such a command only goes to ``done`` and counts as successful."""

    def run(self, argv: Sequence[str], **options: Any) -> Result:  # type: ignore[override]
        if not options.get("mutating", True):
            return self.inner.run(argv, **options)
        self.done(command_op(argv, options))
        return Result(tuple(argv), 0, dry_run=True)


class RollbackStore(BackupStore):
    """The rolled-back run's backups; each restore first saves the current file into ``safety`` (this run) and is
    handed to ``done`` when it succeeded. ``leave``: files an earlier attempt restored or the user changed since."""

    def __init__(self, root: Path, runner: CommandRunner, *, safety: BackupStore, dry_run: bool = False,
                 done: Callable[[str], None] | None = None, leave: Iterable[str] = ()) -> None:
        super().__init__(root, runner, dry_run=dry_run)
        self.safety, self.done, self.leave = safety, done, set(leave)

    def restore(self, record: BackupRecord) -> None:
        if record.original in self.leave:
            return
        reason = self.problem(record)
        if reason is None and not self.dry_run and Path(record.original).is_file():
            self.safety.backup(Path(record.original))
        super().restore(record)
        if self.done is not None and not self.dry_run:
            self.done(file_op(record.original))


class ProbeStore(RollbackStore):
    """Restores nothing: only says which file would come back."""

    def restore(self, record: BackupRecord) -> None:
        assert self.done is not None
        self.done(file_op(record.original))


@dataclass
class RollbackReport:
    run_id: str
    results: list[ModuleResult] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)  # why nothing was done
    not_undone: list[str] = field(default_factory=list)  # ONE-WAY steps / irreversible modules (D16)
    packages: list[str] = field(default_factory=list)  # installed by the run, NOT rolled back (D6)
    snapshot: str = ""  # how to restore the pre-run snapshot, when one was taken
    kept: list[str] = field(default_factory=list)  # files that changed after an earlier attempt: not touched (V6)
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


# ===================================================================== what is left of a half-done rollback (V6)
@dataclass
class Earlier:
    """What the unfinished rollbacks of a run journaled, folded oldest first."""

    ops: set[str] = field(default_factory=set)  # commands / file restores that succeeded
    closed: set[str] = field(default_factory=set)  # modules that were undone completely
    labels: dict[str, set[str]] = field(default_factory=dict)  # attempts before v4.5.0: module -> its ``done`` names
    files: dict[str, str] = field(default_factory=dict)  # path -> state the last attempt left it in
    kept: set[str] = field(default_factory=set)  # files the user changed between two attempts: never touched again
    until: str = ""  # time of the last attempt's last journal entry


def earlier_attempts(attempts: Iterable[RunInfo]) -> Earlier:
    found = Earlier()
    for attempt in attempts:
        start = next((e for e in attempt.entries if e.get("action") == RUN and e.get("status") == STARTED), {})
        found.files.update(start.get("files") or {})
        found.kept.update(start.get("kept") or ())
        for e in attempt.entries:
            found.until = str(e.get("ts") or found.until)
            if e.get("phase") != ROLLBACK or not e.get("module"):
                continue
            if e.get("op") and e.get("status") == COMPLETED:
                found.ops.add(str(e["op"]))
            if e.get("action") != MODULE or e.get("status") == STARTED:
                continue
            module = str(e["module"])
            found.files.update(e.get("files") or {})
            if e.get("status") in (COMPLETED, SKIPPED):
                found.closed.add(module)
            elif "files" not in start:
                found.labels.setdefault(module, set()).update(set(e.get("done") or ()) - set(e.get("failed") or ()))
    return found


def file_state(ctx: Context, path: str) -> str:
    """What is at ``path``: "" nothing, "dir", "link:…", the sha256 of a file, "?" = cannot be read even with sudo."""
    target = Path(path)
    try:
        link = f"link:{os.readlink(target)}:" if target.is_symlink() else ""
        if target.is_dir():
            return link or "dir"
        if not target.exists():
            return link
        if not target.is_file():
            return "other"
        if os.access(target, os.R_OK):
            return link + sha256_file(target)
    except OSError:  # a folder only root may enter
        pass
    res = ctx.runner.run(["sha256sum", path], sudo=True, mutating=False)
    digest = res.stdout.split()
    return digest[0] if res.ok and digest else "?"


def touched_after(path: str, moment: str) -> bool:
    """True when ``path`` (any file inside it, for a folder) was written, or created again, after ``moment``. Folders
    themselves are not looked at: a removal that was cut short changes them too."""
    try:
        limit = datetime.fromisoformat(moment).timestamp() + 0.001  # journal times are cut to milliseconds
        root = Path(path)
        files = (Path(d) / name for d, _, names in os.walk(root) for name in names) if root.is_dir() else (root,)
        return any(f.lstat().st_ctime > limit for f in files)
    except (OSError, ValueError):
        return False


def written_path(entry: Entry) -> str:
    """The file or checkout this apply step wrote ("" = none)."""
    if entry.get("phase") != "apply" or entry.get("dry_run") or not entry.get("path"):
        return ""
    return str(entry["path"]) if entry.get("kind") in ("file", "git") or "created" in entry else ""


def is_removal(entry: Entry) -> bool:
    """Undoing this step removes what it created (instead of restoring something)."""
    return bool(entry.get("created", entry.get("kind") == "git" and not entry.get("one_way")))


def file_states(ctx: Context, entries: Iterable[Entry], extra: Iterable[str] = ()) -> dict[str, str]:
    paths = dict.fromkeys([*(p for e in entries if (p := written_path(e))), *extra])
    return {p: file_state(ctx, p) for p in paths}


def changed_since(run: RunInfo, earlier: Earlier, now: dict[str, str], records: Sequence[BackupRecord]) -> list[str]:
    """Files that are neither as the last attempt left them nor as their backup: somebody changed them since."""
    originals = {r.original: r.sha256 for r in records}
    written = {written_path(e): e.get("after") for e in run.entries if written_path(e) and e.get("after")}
    removals = {written_path(e) for e in run.entries if written_path(e) and is_removal(e)}
    changed = []
    for path, state in now.items():
        if not state:  # nothing there to lose
            continue
        # an attempt before v4.5.0 did not journal the state: compare with what the run wrote, when it said so
        left_as = earlier.files.get(path, written.get(path))
        same = left_as is None or state in (left_as, originals.get(path))
        if path in earlier.kept or not same or (path in removals and touched_after(path, earlier.until)):
            changed.append(path)
    return changed


def split_entry(entry: Entry) -> list[Entry]:
    """A step that wrote a file AND has undo commands is two undo steps: one may be done, the other not."""
    if not entry.get("undo") or not entry.get("path") or not (entry.get("backup") or entry.get("created")):
        return [entry]
    return [{k: v for k, v in entry.items() if k != "undo"},
            {k: v for k, v in entry.items() if k not in ("path", "backup", "created")}]


def undo(ctx: Context, module: Module | None, module_id: str, entries: list[Entry]) -> ModuleResult:
    return module.rollback(ctx, entries) if module is not None else rollback_files(ctx, module_id, entries)


@dataclass
class Remaining:
    entries: dict[str, list[Entry]] = field(default_factory=dict)  # module -> what to undo, last applied module first
    steps: int = 0  # undo steps left (only counted when an earlier attempt exists)
    kept: list[str] = field(default_factory=list)
    done: set[str] = field(default_factory=set)  # ops of the earlier attempts


def remaining(ctx: Context, registry: Registry, run: RunInfo) -> Remaining:
    """What a rollback of ``run`` still has to undo: everything, or what its earlier attempts left (read-only)."""
    left = Remaining()
    modules = {m: [e for e in run.entries if e.get("module") == m] for m in reversed(applied_modules(run.entries))}
    if not run.attempts:
        left.entries = modules
        return left
    earlier = earlier_attempts(run.attempts)
    left.done = earlier.ops
    records = backup_records(BackupStore(ctx.paths.backup_dir(run.id), ctx.runner, dry_run=True), run.entries)
    now = file_states(ctx, run.entries, (r.original for r in records))
    left.kept = changed_since(run, earlier, now, records)

    def probe(module_id: str, entries: list[Entry]) -> tuple[set[str], ModuleResult]:
        ops: set[str] = set()
        runner = ProbeRunner(ctx.runner, ops.add)
        store = ProbeStore(ctx.paths.backup_dir(run.id), runner, safety=ctx.backup, dry_run=True, done=ops.add)
        probe_ctx = replace(ctx, runner=runner, backup=store, journal=Journal(None, dry_run=True),
                            facts=dict(ctx.facts), dry_run=True)
        try:
            return ops, undo(probe_ctx, registry.get(module_id), module_id, entries)
        except (LinopError, OSError) as exc:  # the real attempt meets it again and reports it
            return ops, ModuleResult(module_id, status=FAILED, failed=[str(exc)])

    for module_id, entries in modules.items():
        if module_id in earlier.closed:
            continue
        parts = [p for e in entries for p in split_entry(e) if written_path(p) not in left.kept]
        everything, whole = probe(module_id, parts)
        todo: list[Entry] = []
        steps: set[Any] = set()
        for part in parts:
            path = written_path(part)
            ops, result = probe(module_id, [part])
            if ops and ops <= earlier.ops:  # undone already
                continue
            if ops and not ops <= everything and not whole.failed:  # the module undoes only a later step of this kind
                continue
            if path and is_removal(part) and not now.get(path):  # already gone
                continue
            if result.done and set(result.done) <= earlier.labels.get(module_id, set()):
                continue
            todo.append(part)
            if ops:
                steps.add(frozenset(ops))
            elif path and part.get("kind") == "git":
                steps.update([path] if is_removal(part) else [])
            elif result.done or result.failed:
                steps.add((*result.done, *result.failed))
        left.entries[module_id] = todo
        left.steps += len(steps)
    return left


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
    report.refused = refusals(run, runs, store)
    if report.refused:
        journal.record("", RUN, STARTED, phase="start", flow=ROLLBACK, target=run.id, modules=modules)
        journal.record("", RUN, SKIPPED, phase="rollback", message="; ".join(report.refused))
        return report
    left = remaining(ctx, registry, run)
    report.kept = left.kept
    records = backup_records(store, run.entries)
    store.leave = {*left.kept, *(r.original for r in records if file_op(r.original) in left.done)}
    files = {} if ctx.dry_run else file_states(ctx, run.entries, (r.original for r in records))
    journal.record("", RUN, STARTED, phase="start", flow=ROLLBACK, target=run.id, modules=modules, files=files,
                   kept=left.kept or None)
    for module_id, entries in left.entries.items():
        def done(op: str, module_id: str = module_id) -> None:
            journal.record(module_id, "undo", COMPLETED, phase=ROLLBACK, op=op)

        store.done = done
        rb_ctx = replace(ctx, backup=store, runner=RecordingRunner(ctx.runner, done))
        journal.record(module_id, MODULE, STARTED, phase=ROLLBACK)
        try:
            result = undo(rb_ctx, registry.get(module_id), module_id, entries)
        except (LinopError, OSError) as exc:  # V35: one unreadable file must not stop the other modules
            result = ModuleResult(module_id, status=FAILED, messages=[str(exc)])
        status = {COMPLETED: COMPLETED, SKIPPED: SKIPPED}.get(result.status, FAILED)
        journal.record(module_id, MODULE, status, phase=ROLLBACK, done=result.done, failed=result.failed,
                       messages=result.messages, files={} if ctx.dry_run else file_states(ctx, entries))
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
