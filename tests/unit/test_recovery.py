"""M10 recovery (D6): verified restore, pre-run snapshot, journal-driven rollback and resume, `linop runs`.

FakeRunner + tmp_path only: nothing is restored, snapshotted or rolled back on the real system.
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from fai_linop.cli import main
from fai_linop.core.backup import BackupStore, sha256_file
from fai_linop.core.errors import BackupError, ExitCode, PreflightFailed
from fai_linop.core.flow import RUN_PLANS_FACT, BatchFlow, StagedFlow
from fai_linop.core.journal import Journal, read_journal
from fai_linop.core.module import Action, Check, Module, ModuleResult, Plan
from fai_linop.core.preflight import CheckResult, Preflight
from fai_linop.core.registry import DEFERRED, Registry, default_registry
from fai_linop.core.runner import FakeRunner, Result
from fai_linop.core.state import COMPLETED, STARTED, Paths
from fai_linop.desktop.shortcuts import rollback_settings
from fai_linop.recovery import runs as runs_module
from fai_linop.recovery import snapshot as snap
from fai_linop.recovery.commands import interrupted_point, run_resume
from fai_linop.recovery.resume import find_interrupted, resume_point
from fai_linop.recovery.rollback import (
    one_way_steps,
    packages_installed,
    remaining,
    rollback_files,
    rollback_run,
)
from fai_linop.recovery.runs import INTERRUPTED, RunInfo, list_runs, load_run, run_info
from fai_linop.security.base import SecurityModule
from fai_linop.terminal import GnomeTerminalModule
from fai_linop.ui.menu import MENU, ConsoleUI, entry_modules
from helpers import DemoModule, output
from test_flow import ok_preflight


# ===================================================================== test modules
class Commands(Module):
    """Three commands it cannot check afterwards (like `echo`): only the journal knows what already ran."""

    id = "demo.commands"
    title = "Commands"
    order = 20

    def plan(self, ctx, answers):
        return Plan(self.id, [Action(step, f"run {step}", argv=("echo", step)) for step in ("one", "two", "three")])


class Files(Module):
    """Writes files under a folder; plans only what still differs (idempotent), rolls back from the backups."""

    title = "Files"

    def __init__(self, folder: Path, contents: dict[str, str], module_id: str = "demo.files", order: int = 10):
        self.folder, self.contents = folder, contents
        self.id, self.order = module_id, order  # type: ignore[misc]

    def plan(self, ctx, answers):
        actions = []
        for name, text in self.contents.items():
            path = self.folder / name
            if not path.is_file() or path.read_text() != text:
                actions.append(Action(f"write:{name}", f"write {path}", kind="file"))
        return Plan(self.id, actions)

    def apply(self, ctx, plan):
        result = ModuleResult(self.id)
        for action in plan.actions:
            name = action.id.split(":", 1)[1]
            path, text = self.folder / name, self.contents[name]
            existed = path.is_file()
            if existed:
                ctx.backup.backup(path)
            after = hashlib.sha256(text.encode()).hexdigest()
            ctx.journal.record(self.id, action.id, STARTED, kind="file", phase="apply", path=str(path),
                               created=not existed, after=after)
            if not ctx.dry_run:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            ctx.journal.record(self.id, action.id, COMPLETED, kind="file", phase="apply", path=str(path))
            result.done.append(action.id)
        return result

    def rollback(self, ctx, entries):
        return rollback_files(ctx, self.id, entries)


class Packages(Module):
    id = "demo.packages"
    title = "Packages"
    order = 30

    def plan(self, ctx, answers):
        return Plan(self.id, [Action("install:foo", "install foo", kind="package", argv=("pacman", "-S", "foo"),
                                     sudo=True)])


def registry_of(*modules: Module) -> Registry:
    reg = Registry()
    for module in modules:
        reg._modules[module.id] = module  # instances with constructor arguments (test only)
    return reg


def new_run(ctx, run_id: str):
    """The same machine, a new run: its own journal and backup folder (what `linop` builds per run)."""
    return replace(ctx, journal=Journal(ctx.paths.journal_file(run_id), run_id=run_id, dry_run=ctx.dry_run),
                   backup=BackupStore(ctx.paths.backup_dir(run_id), ctx.runner, dry_run=ctx.dry_run))


def batch(ctx, modules, *, resume=None, snapshot=None, yes=True):
    ui = ConsoleUI(ctx.log, stream=io.StringIO(""))
    outcome = BatchFlow(ctx, ui, ok_preflight(ctx), snapshot=snapshot, resume=resume).run(modules, yes=yes)
    ctx.journal.close()
    return outcome


def enable(ctx, *ids):
    for module_id in ids:
        ctx.profile.set("modules", module_id, True)


# ===================================================================== backup: verify + restore
def test_restore_puts_back_bytes_mode_and_owner(make_ctx, tmp_path):
    ctx = make_ctx()
    target = tmp_path / "etc" / "demo.conf"
    target.parent.mkdir()
    target.write_bytes(b"original\n")
    target.chmod(0o640)
    record = ctx.backup.backup(target)
    target.write_bytes(b"changed by a module\n")
    target.chmod(0o777)
    ctx.backup.restore(record)
    st = target.stat()
    assert target.read_bytes() == b"original\n"
    assert st.st_mode & 0o7777 == 0o640
    assert (st.st_uid, st.st_gid) == (record.uid, record.gid)
    assert not list(target.parent.glob(".*linop-restore"))  # the temporary copy is gone


def test_restore_hands_a_foreign_owner_back_through_sudo(make_ctx, tmp_path, monkeypatch):
    ctx = make_ctx()
    target = tmp_path / "f.conf"
    target.write_text("x")
    record = replace(ctx.backup.backup(target), uid=0, gid=0)

    def refuse(*_args):
        raise PermissionError("not root")

    monkeypatch.setattr(os, "chown", refuse)
    ctx.backup.restore(record)
    chown = [c.argv for c in ctx.runner.calls if "chown" in c.argv]
    assert chown and chown[0][-2] == "0:0" and chown[0][:2] == ("sudo", "--")


def test_manifest_with_a_broken_line_still_loads_the_rest(make_ctx, tmp_path):
    """v4.1.2 #8: a half-written manifest line is skipped with a warning; `linop rollback` does not crash."""
    ctx = make_ctx()
    target = tmp_path / "a.conf"
    target.write_text("one")
    record = ctx.backup.backup(target)
    manifest = ctx.backup.root / "manifest.jsonl"
    manifest.write_text(manifest.read_text() + '{"original": "/etc/x", "co\n{"unknown": 1}\n', encoding="utf-8")
    again = BackupStore(ctx.backup.root, ctx.runner)
    assert [r.original for r in again.records()] == [record.original]


@pytest.mark.parametrize("damage", ["corrupt", "missing"])
def test_corrupt_or_missing_backup_is_refused_and_target_untouched(make_ctx, tmp_path, damage):
    ctx = make_ctx()
    target = tmp_path / "a.conf"
    target.write_text("original")
    record = ctx.backup.backup(target)
    target.write_text("current")
    copy = Path(record.copy)
    if damage == "corrupt":
        copy.write_text("tampered")
    else:
        copy.unlink()
    assert ctx.backup.verify_all() and damage in ctx.backup.verify_all()[0]
    with pytest.raises(BackupError, match="restore refused"):
        ctx.backup.restore(record)
    assert target.read_text() == "current"  # never a half restore


def test_sudo_restore_verifies_before_replacing(make_ctx, tmp_path):
    ctx = make_ctx()
    target = tmp_path / "root.conf"
    target.write_text("root file")
    record = replace(ctx.backup.backup(target), sudo=True)
    runner: FakeRunner = ctx.runner
    runner.on(["sha256sum"], prefix=True, stdout=f"{record.sha256}  x\n")
    ctx.backup.restore(record)
    order = [c.argv[2] for c in runner.calls]
    assert order == ["install", "sha256sum", "mv"]
    assert runner.calls[0].argv[3:5] == ("-m", format(record.mode, "o"))
    runner.calls.clear()
    runner.on(["sha256sum"], prefix=True, stdout="0000  x\n")
    with pytest.raises(BackupError, match="left untouched"):
        ctx.backup.restore(record)
    assert [c.argv[2] for c in runner.calls][-1] == "rm" and "mv" not in [c.argv[2] for c in runner.calls]


# ===================================================================== snapshot
def snap_runner(fstype="ext4", programs=(), *, subvolume=True, fail=False, stdout=""):
    runner = FakeRunner(programs={p: f"/usr/bin/{p}" for p in ("sudo", *programs)})
    runner.on(["findmnt", "-n", "-o", "FSTYPE", "/"], stdout=f"{fstype}\n")
    runner.on(["btrfs", "subvolume", "show", "/"], returncode=0 if subvolume else 1)
    for tool in ("snapper", "timeshift"):
        runner.on([tool], prefix=True, stdout=stdout, returncode=1 if fail else 0, stderr="no space" if fail else "")
    runner.on(["btrfs", "subvolume", "snapshot"], prefix=True, returncode=1 if fail else 0)
    return runner


def snap_ctx(make_ctx, runner, *, dry_run=False):
    ctx = make_ctx(runner=runner, dry_run=dry_run)
    ctx.journal.run_id = "20261129-120000-abcd"
    return ctx


def test_snapper_snapshot_taken_with_its_number(make_ctx, tmp_path):
    (tmp_path / "etc/snapper/configs").mkdir(parents=True)
    (tmp_path / "etc/snapper/configs/root").write_text("")
    runner = snap_runner("btrfs", ["snapper"], stdout="42\n")
    result = snap.take_snapshot(snap_ctx(make_ctx, runner), root=tmp_path)
    assert result and (result.tool, result.ref) == ("snapper", "42")
    created = [c.argv for c in runner.calls if "create" in c.argv][0]
    assert created[:2] == ("sudo", "--") and "FAI_LinOP 20261129-120000-abcd" in created
    assert snap.restore_hint("snapper", "42").startswith("sudo snapper -c root rollback 42")


def timeshift_config(root: Path, text: str) -> None:
    (root / "etc/timeshift").mkdir(parents=True, exist_ok=True)
    (root / "etc/timeshift/timeshift.json").write_text(text)


def test_timeshift_snapshot_name_read_from_output(make_ctx, tmp_path):
    timeshift_config(tmp_path, '{"btrfs_mode" : "true"}')  # K-1 v4.4.0: only Btrfs mode at the start
    runner = snap_runner("ext4", ["timeshift"], stdout="Tagged snapshot '2026-11-29_12-00-00': ondemand\n")
    result = snap.take_snapshot(snap_ctx(make_ctx, runner), root=tmp_path)
    assert result and (result.tool, result.ref) == ("timeshift", "2026-11-29_12-00-00")


def test_plain_btrfs_only_where_safe(make_ctx, tmp_path):
    runner = snap_runner("btrfs", ["btrfs"])
    assert snap.detect_tool(runner, tmp_path).name == ""  # no /.snapshots: FAI_LinOP never creates one
    (tmp_path / ".snapshots").mkdir()
    assert snap.detect_tool(runner, tmp_path).name == "btrfs"
    assert snap.detect_tool(snap_runner("btrfs", ["btrfs"], subvolume=False), tmp_path).name == ""
    result = snap.take_snapshot(snap_ctx(make_ctx, runner), root=tmp_path)
    assert result.ref == "/.snapshots/linop-20261129-120000-abcd"
    assert ("sudo", "--", "btrfs", "subvolume", "snapshot", "-r", "/", result.ref) in [c.argv for c in runner.calls]


def test_no_snapshot_tool_reports_per_file_backups_only(make_ctx, tmp_path, console):
    runner = snap_runner("ext4")
    result = snap.take_snapshot(snap_ctx(make_ctx, runner), root=tmp_path)
    assert not result and "per-file backups only (D6)" in result.message
    assert runner.executed_mutating == []
    # v4.3.2: not on the default screen (owner 2026-12-13); the log file keeps the reason and the hint
    assert output(console) == ""


def test_failed_snapshot_never_stops_the_run(make_ctx, tmp_path):
    (tmp_path / "etc/snapper/configs").mkdir(parents=True)
    (tmp_path / "etc/snapper/configs/root").write_text("")
    result = snap.take_snapshot(snap_ctx(make_ctx, snap_runner("btrfs", ["snapper"], fail=True)), root=tmp_path)
    assert not result and "no space" in result.message


# K-1 v4.4.0 (owner 2026-12-13): at the start only an instant snapshot; a Timeshift in rsync mode never runs there
def timeshift_calls(runner):
    return [c.argv for c in runner.calls if "timeshift" in c.argv]


def test_rsync_timeshift_is_not_run_at_the_start_one_line(make_ctx, tmp_path, console):
    timeshift_config(tmp_path, '{"backup_device_uuid" : "abcd", "btrfs_mode" : "false"}')
    runner = snap_runner("ext4", ["timeshift"])
    result = snap.take_snapshot(snap_ctx(make_ctx, runner), root=tmp_path)
    assert not result and timeshift_calls(runner) == [] and runner.executed_mutating == []
    assert "Timeshift (rsync) is slow" in result.message and "Applications" not in result.message
    lines = output(console).splitlines()
    assert lines == ["! no start snapshot (Timeshift rsync is slow) · file backups"]  # fits 60 columns
    # the end-of-run snapshot keeps it: detect_tool without at_start still finds Timeshift
    assert snap.detect_tool(runner, tmp_path).name == "timeshift"


def test_rsync_timeshift_line_gives_way_to_the_end_of_run_snapshot(make_ctx, tmp_path, console):
    timeshift_config(tmp_path, '{"btrfs_mode" : "false"}')
    ctx = snap_ctx(make_ctx, snap_runner("ext4", ["timeshift"]))
    ctx.facts[RUN_PLANS_FACT] = [("optimize.snapshot", Plan("optimize.snapshot"))]
    snap.take_snapshot(ctx, root=tmp_path)
    assert output(console).splitlines() == ["! no snapshot now: snapshot at the end of this run"]


def test_broken_or_keyless_timeshift_config_counts_as_rsync(make_ctx, tmp_path):
    for i, text in enumerate(("{}", "not json", "[]", '{"btrfs_mode" : ""}')):
        root = tmp_path / str(i)
        timeshift_config(root, text)
        runner = snap_runner("ext4", ["timeshift"])
        assert not snap.take_snapshot(snap_ctx(make_ctx, runner), root=root) and timeshift_calls(runner) == []
    timeshift_config(tmp_path / "bool", '{"btrfs_mode": true}')  # a JSON true counts too
    assert snap.timeshift_btrfs_mode(FakeRunner(), tmp_path / "bool")


def test_btrfs_timeshift_is_taken_at_the_start(make_ctx, tmp_path):
    timeshift_config(tmp_path, '{"btrfs_mode" : "true"}')
    runner = snap_runner("btrfs", ["timeshift"], stdout="Tagged snapshot '2026-12-13_09-00-00': ondemand\n")
    result = snap.take_snapshot(snap_ctx(make_ctx, runner), root=tmp_path)
    assert result and (result.tool, result.ref) == ("timeshift", "2026-12-13_09-00-00")
    assert [a[2:4] for a in timeshift_calls(runner)] == [("timeshift", "--create")]


def test_rsync_timeshift_on_btrfs_goes_on_to_plain_btrfs_or_snapper(make_ctx, tmp_path):
    timeshift_config(tmp_path, '{"btrfs_mode" : "false"}')
    runner = snap_runner("btrfs", ["timeshift", "btrfs"])
    assert snap.detect_tool(runner, tmp_path, at_start=True).reason == "Timeshift (rsync) is slow"  # no /.snapshots
    (tmp_path / ".snapshots").mkdir()
    result = snap.take_snapshot(snap_ctx(make_ctx, runner), root=tmp_path)
    assert result and result.tool == "btrfs" and timeshift_calls(runner) == []
    (tmp_path / "etc/snapper/configs").mkdir(parents=True)  # Snapper comes before Timeshift anyway
    (tmp_path / "etc/snapper/configs/root").write_text("")
    assert snap.detect_tool(snap_runner("btrfs", ["timeshift", "snapper"]), tmp_path, at_start=True).name == "snapper"


def test_rsync_timeshift_skip_is_journaled_with_the_reason(make_ctx, tmp_path):
    timeshift_config(tmp_path, '{"btrfs_mode" : "false"}')
    ctx = make_ctx(runner=snap_runner("ext4", ["timeshift"]),
                   profile_text='[modules]\n"demo.files" = true\n')
    batch(ctx, [Files(tmp_path / "out", {"a": "1"})], snapshot=lambda c: snap.take_snapshot(c, root=tmp_path))
    entry = next(e for e in read_journal(ctx.journal.path) if e["action"] == "snapshot")
    assert entry["status"] == "skipped" and "Timeshift (rsync) is slow" in entry["message"]
    assert (tmp_path / "out" / "a").read_text() == "1"  # the run goes on with per-file backups (D6)


def test_snapshot_once_before_first_changing_module_and_journaled(make_ctx, tmp_path):
    ctx = make_ctx(profile_text='[modules]\n"demo.files" = true\n"demo.commands" = true\n')
    taken = []

    def fake_snapshot(c):
        taken.append(c.journal.run_id)
        return snap.SnapshotResult(True, "snapper", "7", "snapper snapshot taken: 7")

    batch(ctx, [Files(tmp_path / "out", {"a": "1"}), Commands()], snapshot=fake_snapshot)
    assert taken == ["test-run"]  # once, not per module
    entry = next(e for e in read_journal(ctx.journal.path) if e["action"] == "snapshot")
    assert (entry["status"], entry["tool"], entry["ref"]) == ("completed", "snapper", "7")


def test_dry_run_takes_no_snapshot_and_changes_nothing(make_ctx, tmp_path):
    ctx = make_ctx(dry_run=True, profile_text='[modules]\n"demo.files" = true\n')
    called = []
    batch(ctx, [Files(tmp_path / "out", {"a": "1"})], snapshot=lambda c: called.append(1))
    assert called == [] and not (tmp_path / "out").exists() and ctx.runner.executed_mutating == []


# ===================================================================== resume
def killed_on(step: str):
    def respond(argv):
        if argv[-1] == step:
            raise KeyboardInterrupt  # the process is killed while this step runs
        return Result(argv, 0)
    return respond


def test_killed_mid_step_resumes_at_that_step_and_skips_completed(make_ctx, tmp_path):
    ctx = make_ctx()
    enable(ctx, "demo.files", "demo.commands")
    files = Files(tmp_path / "out", {"a": "1", "b": "2"})
    first = new_run(ctx, "20261129-100000-0001")
    first.runner.on(["echo"], prefix=True, respond=killed_on("two"))
    with pytest.raises(KeyboardInterrupt):
        batch(first, [files, Commands()])
    first.journal.close()

    run = find_interrupted(ctx.paths)
    assert run is not None and run.status == INTERRUPTED
    point = resume_point(run)
    assert point.completed == {"demo.files"} and (point.current, point.step) == ("demo.commands", "two")
    assert "stopped at demo.commands / two" in point.describe()

    second = new_run(ctx, "20261129-100500-0002")
    second.runner.calls.clear()
    second.runner.on(["echo"], prefix=True, stdout="")
    outcome = batch(second, [files, Commands()], resume=point)
    assert outcome.exit_code == 0
    assert [c.argv[-1] for c in second.runner.executed_mutating] == ["two", "three"]  # "one" ran already
    entries = read_journal(second.journal.path)
    assert entries[0]["resumes"] == "20261129-100000-0001"
    assert any(e["module"] == "demo.files" and e["phase"] == "resume" for e in entries)
    assert find_interrupted(ctx.paths) is None  # the newest run finished: nothing stale to resume
    assert load_run(ctx.paths, "20261129-100500-0002").target == "20261129-100000-0001"


def test_interrupted_between_modules_resumes_with_the_next_module(make_ctx, tmp_path):
    entries = [
        {"module": "", "action": "run", "status": "started", "phase": "start", "flow": "batch",
         "modules": ["demo.files", "demo.commands"]},
        {"module": "demo.files", "action": "module", "status": "started", "phase": "apply"},
        {"module": "demo.files", "action": "write:a", "status": "started", "phase": "apply"},
        {"module": "demo.files", "action": "write:a", "status": "completed", "phase": "apply"},
        {"module": "demo.files", "action": "module", "status": "completed", "phase": "verify"},
    ]
    point = resume_point(run_info("r1", entries))
    assert point.remaining == ["demo.commands"] and point.current == "" and point.step == ""


def test_resume_warns_about_a_deferred_module_and_does_not_run_it(make_ctx, tmp_path, console):
    ctx = make_ctx()
    enable(ctx, "demo.files", "demo.commands")
    first = new_run(ctx, "20261129-100000-0001")
    first.journal.record("", "run", STARTED, phase="start", flow="batch", modules=["demo.commands", "demo.files"])
    first.journal.close()
    out = tmp_path / "out"
    registry = registry_of(Files(out, {"a": "1"}), Commands())
    registry._deferred["demo.commands"] = "test"  # deferred after the run was interrupted

    second = new_run(ctx, "20261129-100500-0002")
    ui = ConsoleUI(second.log, stream=io.StringIO(""))
    code = run_resume(second, registry, ui, ok_preflight(second), None, yes=True)
    second.journal.close()

    assert code == 0 and (out / "a").read_text() == "1"
    text = output(console)
    assert "demo.commands: deferred, not resumed" in text  # no decision code on the console (v4.1.1 406)
    assert "demo.files: deferred" not in text
    assert second.runner.executed_mutating == []  # Commands would have run `echo`
    assert not any(e["module"] == "demo.commands" for e in read_journal(second.journal.path))


def test_menu_entries_list_no_deferred_module():
    registry = default_registry()
    listed = {m.id for entry in MENU for m in entry_modules(entry, registry)}
    assert listed and not listed & set(DEFERRED)


def test_failed_step_is_tried_again_on_resume():
    entries = [
        {"module": "", "action": "run", "status": "started", "phase": "start", "flow": "batch", "modules": ["m"]},
        {"module": "m", "action": "module", "status": "started", "phase": "apply"},
        {"module": "m", "action": "s1", "status": "started", "phase": "apply"},
        {"module": "m", "action": "s1", "status": "completed", "phase": "apply"},
        {"module": "m", "action": "s2", "status": "started", "phase": "apply"},
        {"module": "m", "action": "s2", "status": "failed", "phase": "apply"},
    ]
    point = resume_point(run_info("r1", entries))
    plan = point.trim(Plan("m", [Action("s1", "1"), Action("s2", "2"), Action("s3", "3")]))
    assert [a.id for a in plan.actions] == ["s2", "s3"] and "1 completed step(s) skipped" in plan.notes[-1]


# --------------------------------------------------------------- resume of a resume (v4.5.0, V4)
def resumed(ctx, run_id: str, kill: str, resume=None):
    """One run of ``Commands`` killed while step ``kill`` runs ("" = it finishes); returns the steps that ran."""
    run = new_run(ctx, run_id)
    run.runner.calls.clear()
    run.runner.on(["echo"], prefix=True, respond=killed_on(kill))
    try:
        batch(run, [Commands()], resume=resume)
    except KeyboardInterrupt:
        run.journal.close()
    return [c.argv[-1] for c in run.runner.executed_mutating]


def test_resume_of_a_resume_keeps_the_steps_of_every_run(make_ctx):
    ctx = make_ctx()
    enable(ctx, "demo.commands")
    assert resumed(ctx, "20261129-100000-0001", "two") == ["one", "two"]
    assert resumed(ctx, "20261129-101000-0002", "three", interrupted_point(ctx)) == ["two", "three"]
    point = interrupted_point(ctx)  # the second journal does not name "one": only the first run knows it
    assert point.run_id == "20261129-101000-0002" and point.done_actions == {"demo.commands": {"one", "two"}}
    assert (point.current, point.step) == ("demo.commands", "three")
    assert resumed(ctx, "20261129-102000-0003", "three", point) == ["three"]
    assert resumed(ctx, "20261129-103000-0004", "", interrupted_point(ctx)) == ["three"]
    assert find_interrupted(ctx.paths) is None


def test_linop_resume_reads_the_whole_chain(make_ctx):
    ctx = make_ctx()
    enable(ctx, "demo.commands")
    resumed(ctx, "20261129-100000-0001", "two")
    resumed(ctx, "20261129-101000-0002", "three", interrupted_point(ctx))
    third = new_run(ctx, "20261129-102000-0003")
    third.runner.calls.clear()
    third.runner.on(["echo"], prefix=True, stdout="")
    ui = ConsoleUI(third.log, stream=io.StringIO(""))
    assert run_resume(third, registry_of(Commands()), ui, ok_preflight(third), None, yes=True) == 0
    third.journal.close()
    assert [c.argv[-1] for c in third.runner.executed_mutating] == ["three"]


def link(run_id: str, *steps: tuple[str, str], resumes: str = "", done=()):
    """A run's journal: ``steps`` of module m (action, status), then the modules it completed."""
    start = {"module": "", "action": "run", "status": "started", "phase": "start", "flow": "batch",
             "modules": ["m", "n"]}
    if resumes:
        start["resumes"] = resumes
    entries = [start]
    entries += [{"module": "m", "action": a, "status": s, "phase": "apply"} for a, s in steps]
    entries += [{"module": m, "action": "module", "status": "completed", "phase": "verify"} for m in done]
    return run_info(run_id, entries)


def test_chain_stops_at_a_deleted_run():
    newest = link("r3", ("s3", "completed"), resumes="r2")
    oldest = link("r1", ("s1", "completed"))
    assert resume_point(newest, [newest, oldest]).done_actions == {"m": {"s3"}}  # r2 is gone: r1 is not reached
    middle = link("r2", ("s2", "completed"), resumes="r1", done=["n"])
    point = resume_point(newest, [newest, middle, oldest])
    assert point.done_actions == {"m": {"s1", "s2", "s3"}} and point.completed == {"n"}


def test_chain_stops_at_an_unreadable_run():
    newest = link("r3", ("s3", "completed"), resumes="r2")
    assert resume_point(newest, [newest, RunInfo("r2", status="unreadable")]).done_actions == {"m": {"s3"}}


def test_chain_with_a_loop_ends():
    one = link("r1", ("s1", "completed"), resumes="r2")
    two = link("r2", ("s2", "completed"), resumes="r1")
    assert resume_point(two, [two, one]).done_actions == {"m": {"s1", "s2"}}
    itself = link("r9", ("s9", "completed"), resumes="r9")
    assert resume_point(itself, [itself]).done_actions == {"m": {"s9"}}


def test_a_step_that_failed_or_started_again_later_is_not_done():
    one = link("r1", ("s1", "completed"), ("s2", "completed"), ("s3", "completed"), done=["m"])
    two = link("r2", ("s1", "started"), ("s1", "failed"), ("s2", "started"), resumes="r1")
    two.entries.append({"module": "m", "action": "module", "status": "failed", "phase": "verify"})
    point = resume_point(two, [two, one])
    assert point.done_actions == {"m": {"s3"}} and point.completed == set()


def test_a_rolled_back_run_of_the_chain_counts_for_nothing():
    one = link("r1", ("s1", "completed"), done=["n"])
    two = link("r2", ("s2", "completed"), resumes="r1")
    one.rolled_back_by = "r0"
    point = resume_point(two, [two, one])
    assert point.done_actions == {"m": {"s2"}} and point.completed == set() and point.modules == ["m", "n"]


# --------------------------------------------------------------- partial runs (v4.5.0, V5)
class Unverified(Commands):
    id = "demo.unverified"

    def verify(self, ctx, plan):
        return [Check("three", False, "not there")]


def test_linop_runs_says_partial_and_the_journal_status_stays_failed(make_ctx, console):
    ctx = make_ctx()
    enable(ctx, "demo.unverified", "demo.commands")
    run = new_run(ctx, "20261129-100000-0001")
    batch(run, [Commands(), Unverified()])
    closed = {e["module"]: e for e in read_journal(run.journal.path)
              if e["action"] == "module" and e["phase"] == "verify"}
    assert closed["demo.unverified"]["status"] == "failed" and closed["demo.unverified"]["partial"] is True
    assert "partial" not in closed["demo.commands"]  # written only when it is partial
    (listed,) = list_runs(ctx.paths)
    assert listed.status == "failed" and listed.partial
    assert cli(["runs"], console) == 0
    row = next(line for line in output(console).splitlines() if "20261129-100000-0001" in line)
    assert "partial" in row and "failed" not in row


def test_a_journal_without_the_partial_field_reads_failed():
    entries = [
        {"module": "", "action": "run", "status": "started", "flow": "batch", "modules": ["m", "n"]},
        {"module": "m", "action": "module", "status": "failed", "phase": "verify", "done": ["s1"], "failed": ["s2"]},
        {"module": "", "action": "run", "status": "failed", "phase": "report"},
    ]
    old = run_info("r1", entries)
    assert old.status == "failed" and not old.partial
    entries[1]["partial"] = True
    assert run_info("r1", entries).partial
    entries.insert(2, {"module": "n", "action": "module", "status": "failed", "phase": "plan"})
    assert not run_info("r1", entries).partial  # another module failed outright


def test_idempotent_second_run_changes_nothing(make_ctx, tmp_path):
    ctx = make_ctx()
    enable(ctx, "demo.files")
    files = Files(tmp_path / "out", {"a": "1", "b": "2"})
    batch(new_run(ctx, "20261129-110000-0001"), [files])
    before = {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()}
    second = new_run(ctx, "20261129-110500-0002")
    outcome = batch(second, [files])
    assert outcome.planned == [] and second.runner.executed_mutating == []
    assert {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()} == before
    assert not any(e.get("phase") == "apply" for e in read_journal(second.journal.path))
    assert not ctx.paths.backup_dir("20261129-110500-0002").exists()  # nothing overwritten, nothing backed up


# ===================================================================== rollback
def two_module_run(ctx, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "a").write_text("A-original")
    (out / "a").chmod(0o600)
    first = Files(out, {"a": "A-new", "new": "created"}, "demo.first", 10)
    second = Files(out, {"a": "A-newer"}, "demo.second", 20)
    enable(ctx, "demo.first", "demo.second")
    run = new_run(ctx, "20261129-120000-0001")
    batch(run, [first, second])
    return out, registry_of(first, second)


def test_rollback_walks_modules_backwards_and_restores_files(make_ctx, tmp_path):
    ctx = make_ctx()
    out, registry = two_module_run(ctx, tmp_path)
    assert (out / "a").read_text() == "A-newer"
    runs = list_runs(ctx.paths)
    rb = new_run(ctx, "20261129-130000-0002")
    report = rollback_run(rb, registry, runs[0], runs)
    rb.journal.close()
    assert report.ok and [r.module_id for r in report.results] == ["demo.second", "demo.first"]
    assert (out / "a").read_text() == "A-original" and (out / "a").stat().st_mode & 0o777 == 0o600
    assert not (out / "new").exists()  # created by the run, unchanged since: removed
    assert report.packages == [] and report.not_undone == []
    # the replaced files are kept in the rollback run's own backup folder
    assert ctx.paths.backup_dir("20261129-130000-0002").is_dir()
    runs = list_runs(ctx.paths)
    assert runs[1].rolled_back_by == "20261129-130000-0002"
    again = rollback_run(new_run(ctx, "20261129-140000-0003"), registry, runs[1], runs)
    assert again.refused and "already rolled back" in again.refused[0]


def test_corrupt_backup_refuses_the_whole_rollback(make_ctx, tmp_path):
    ctx = make_ctx()
    out, registry = two_module_run(ctx, tmp_path)
    store = BackupStore(ctx.paths.backup_dir("20261129-120000-0001"), ctx.runner)
    Path(store.records()[0].copy).write_text("bit rot")
    runs = list_runs(ctx.paths)
    report = rollback_run(new_run(ctx, "20261129-130000-0002"), registry, runs[0], runs)
    assert report.refused and "corrupt" in report.refused[0] and report.results == []
    assert (out / "a").read_text() == "A-newer" and (out / "new").exists()  # nothing touched


def test_newer_run_on_the_same_module_must_be_rolled_back_first(make_ctx, tmp_path):
    ctx = make_ctx()
    out, registry = two_module_run(ctx, tmp_path)
    later = Files(out, {"a": "A-latest"}, "demo.second", 20)
    batch(new_run(ctx, "20261129-125000-0009"), [later])
    runs = list_runs(ctx.paths)
    target = next(r for r in runs if r.id == "20261129-120000-0001")
    report = rollback_run(new_run(ctx, "20261129-130000-0002"), registry, target, runs)
    assert report.refused and "20261129-125000-0009" in report.refused[0]


def test_package_installs_are_never_claimed_rolled_back(make_ctx):
    ctx = make_ctx(profile_text='[modules]\n"demo.packages" = true\n')
    ctx.runner.programs["pacman"] = "/usr/bin/pacman"
    run = new_run(ctx, "20261129-120000-0001")
    batch(run, [Packages()])
    runs = list_runs(ctx.paths)
    rb = new_run(ctx, "20261129-130000-0002")
    rb.runner.calls.clear()
    report = rollback_run(rb, registry_of(Packages()), runs[0], runs)
    assert report.packages == ["demo.packages: install:foo"]
    assert report.results[0].status == "skipped" and report.results[0].done == []
    assert not any("-R" in " ".join(c.argv) for c in rb.runner.calls)  # nothing removed behind the owner's back


def test_one_way_steps_and_irreversible_modules_are_listed():
    class OneWay(Module):
        id = "demo.oneway"
        title = "One way"
        reversible = False

        def plan(self, ctx, answers):
            return Plan(self.id)

    entries = [
        {"module": "demo.oneway", "action": "module", "status": "started", "phase": "apply"},
        {"module": "demo.x", "action": "strap", "status": "completed", "phase": "apply", "one_way": True},
        {"module": "demo.x", "action": "pkg", "kind": "package", "status": "completed", "phase": "apply",
         "packages": ["a", "b"]},
    ]
    lines = one_way_steps(entries, registry_of(OneWay()))
    assert "demo.x: strap (ONE-WAY, D16)" in lines and "demo.oneway: the whole module is ONE-WAY (D16)" in lines
    assert packages_installed(entries) == ["demo.x: a", "demo.x: b"]


def test_dry_run_rollback_restores_nothing(make_ctx, tmp_path):
    ctx = make_ctx()
    out, registry = two_module_run(ctx, tmp_path)
    runs = list_runs(ctx.paths)
    rb = replace(new_run(ctx, "20261129-130000-0002"), dry_run=True)
    rb.backup.dry_run = True
    report = rollback_run(rb, registry, runs[0], runs)
    assert not report.refused
    assert (out / "a").read_text() == "A-newer" and (out / "new").exists()


# --------------------------------------------------------------- a half-done rollback goes on (v4.5.0, V6)
RUN_ID, TRY_1, TRY_2, TRY_3 = (f"20261129-1{n}0000-000{n}" for n in (2, 3, 4, 5))


class Settings(Module):
    """Three settings, each undone by its own journaled command (desktop/shortcuts.py)."""

    id = "demo.settings"
    title = "Settings"
    order = 40

    def plan(self, ctx, answers):
        return Plan(self.id, [Action(s, f"set {s}", argv=("set", s)) for s in ("one", "two", "three")])

    def apply(self, ctx, plan):
        for a in plan.actions:
            ctx.journal.record(self.id, f"{a.id}:previous", COMPLETED, kind="setting", phase="apply", target=a.id,
                               restore=["restore", a.id])
        return ModuleResult(self.id, done=[a.id for a in plan.actions])

    def rollback(self, ctx, entries):
        return rollback_settings(ctx, self.id, entries)


def three_files_run(ctx, tmp_path):
    """a, b and c overwritten by one module; a rollback takes them back in the order c, b, a."""
    out = tmp_path / "out"
    out.mkdir()
    for name in "abc":
        (out / name).write_text(f"{name}-original")
    files = Files(out, {name: f"{name}-new" for name in "abc"})
    enable(ctx, files.id)
    batch(new_run(ctx, RUN_ID), [files])
    return out, registry_of(files)


def attempt(ctx, registry, run_id: str):
    """One `linop rollback` of the run; its report, or None when it was killed."""
    runs = list_runs(ctx.paths)
    rb = new_run(ctx, run_id)
    try:
        return rollback_run(rb, registry, next(r for r in runs if r.id == RUN_ID), runs)
    except KeyboardInterrupt:
        return None
    finally:
        rb.journal.close()


def restores(monkeypatch, *, fail: str = "", error: type[BaseException] = BackupError) -> list[str]:
    """Record every file that is really put back; the one named ``fail`` raises ``error`` instead."""
    seen: list[str] = []
    real = BackupStore.restore

    def restore(self, record):
        name = Path(record.original).name
        if name == fail:
            raise error(f"{name}: no space left")
        seen.append(name)
        real(self, record)

    monkeypatch.setattr(BackupStore, "restore", restore)
    return seen


@pytest.mark.parametrize("error", [BackupError, KeyboardInterrupt])  # failed · interrupted
def test_second_rollback_does_only_what_is_left(make_ctx, tmp_path, monkeypatch, error):
    ctx = make_ctx()
    out, registry = three_files_run(ctx, tmp_path)
    with monkeypatch.context() as patch:
        assert restores(patch, fail="b", error=error) == []
        attempt(ctx, registry, TRY_1)
    assert [(out / n).read_text() for n in "abc"] == ["a-new", "b-new", "c-original"]
    run = load_run(ctx.paths, RUN_ID)
    assert run.partly_rolled_back_by == TRY_1 and run.rolled_back_by == ""
    assert remaining(ctx, registry, run).steps == 2
    seen = restores(monkeypatch)
    report = attempt(ctx, registry, TRY_2)
    assert report.ok and report.kept == [] and seen == ["b", "a"]  # c is not touched again
    assert [(out / n).read_text() for n in "abc"] == ["a-original", "b-original", "c-original"]
    run = load_run(ctx.paths, RUN_ID)
    assert run.rolled_back_by == TRY_2 and run.partly_rolled_back_by == ""
    assert "already rolled back" in attempt(ctx, registry, TRY_3).refused[0]


def test_an_os_error_in_one_module_does_not_stop_the_others(make_ctx, tmp_path, monkeypatch):
    """V35: the module with the unreadable file fails, the next ones are still undone; a second try does the rest."""
    ctx = make_ctx()
    out = tmp_path / "out"
    out.mkdir()
    modules = []
    for name in "abc":
        (out / name).write_text(f"{name}-original")
        modules.append(Files(out, {name: f"{name}-new"}, f"demo.{name}"))
    enable(ctx, *(m.id for m in modules))
    batch(new_run(ctx, RUN_ID), modules)
    registry = registry_of(*modules)
    with monkeypatch.context() as patch:
        assert restores(patch, fail="b", error=PermissionError) == []
        report = attempt(ctx, registry, TRY_1)
    assert [(r.module_id, r.status) for r in report.results] == [
        ("demo.c", "completed"), ("demo.b", "failed"), ("demo.a", "completed")]
    assert "no space left" in report.results[1].messages[0]
    assert [(out / n).read_text() for n in "abc"] == ["a-original", "b-new", "c-original"]
    assert load_run(ctx.paths, RUN_ID).partly_rolled_back_by == TRY_1
    seen = restores(monkeypatch)
    assert attempt(ctx, registry, TRY_2).ok and seen == ["b"]
    assert load_run(ctx.paths, RUN_ID).rolled_back_by == TRY_2


@pytest.mark.parametrize("error", [BackupError, KeyboardInterrupt])
@pytest.mark.parametrize("name", ["c", "a"])  # restored by the first attempt · not reached by it
def test_a_file_changed_between_two_attempts_is_kept_and_named(make_ctx, tmp_path, monkeypatch, console, error, name):
    ctx = make_ctx()
    out, registry = three_files_run(ctx, tmp_path)
    with monkeypatch.context() as patch:
        restores(patch, fail="b", error=error)
        attempt(ctx, registry, TRY_1)
    mine = b"my own edit \xff\n"
    (out / name).write_bytes(mine)
    with monkeypatch.context() as patch:  # a second unfinished attempt does not forget it either
        restores(patch, fail="b", error=error)
        attempt(ctx, registry, TRY_2)
    assert (out / name).read_bytes() == mine
    assert cli(["rollback", RUN_ID, "-y"], console, registry=registry) == 0
    assert (out / name).read_bytes() == mine and (out / "b").read_text() == "b-original"
    assert f"{out / name}: changed since the earlier rollback — kept" in output(console)
    assert load_run(ctx.paths, RUN_ID).rolled_back_by


def test_no_command_runs_twice_for_a_setting_that_is_back(make_ctx, console):
    ctx = make_ctx()
    enable(ctx, Settings.id)
    batch(new_run(ctx, RUN_ID), [Settings()])
    registry = registry_of(Settings())
    ctx.runner.on(["restore", "two"], returncode=1)
    ctx.runner.calls.clear()
    assert not attempt(ctx, registry, TRY_1).ok
    assert [c.argv[-1] for c in ctx.runner.executed_mutating] == ["three", "two", "one"]
    assert cli(["runs"], console) == 0 and f"partly rolled back by {TRY_1}" in output(console)
    runner = FakeRunner(programs={"sudo": "/usr/bin/sudo"})
    assert cli(["--dry-run", "rollback"], console, runner=runner, registry=registry) == 0
    assert f"partly rolled back by {TRY_1}: 1 step(s) left" in output(console).splitlines()
    assert runner.executed_mutating == []
    ctx.runner.on(["restore", "two"], returncode=0)
    ctx.runner.calls.clear()
    assert attempt(ctx, registry, TRY_2).ok
    assert [c.argv for c in ctx.runner.executed_mutating] == [("restore", "two")]


def test_interrupted_settings_rollback_goes_on_at_the_open_step(make_ctx):
    ctx = make_ctx()
    enable(ctx, Settings.id)
    batch(new_run(ctx, RUN_ID), [Settings()])
    ctx.runner.on(["restore"], prefix=True, respond=killed_on("two"))
    assert attempt(ctx, registry_of(Settings()), TRY_1) is None
    assert load_run(ctx.paths, TRY_1).status == INTERRUPTED
    ctx.runner.on(["restore"], prefix=True)
    ctx.runner.calls.clear()
    assert attempt(ctx, registry_of(Settings()), TRY_2).ok
    assert [c.argv[-1] for c in ctx.runner.executed_mutating] == ["two", "one"]


def test_a_module_undone_by_the_first_attempt_is_not_undone_again(make_ctx, tmp_path, monkeypatch):
    ctx = make_ctx()
    out = tmp_path / "out"
    out.mkdir()
    (out / "a").write_text("a-original")
    files = Files(out, {"a": "a-new", "made": "by linop"})
    enable(ctx, files.id, Settings.id)
    batch(new_run(ctx, RUN_ID), [files, Settings()])
    registry = registry_of(files, Settings())
    with monkeypatch.context() as patch:
        restores(patch, fail="a")
        report = attempt(ctx, registry, TRY_1)
    assert [r.status for r in report.results] == ["completed", "failed"] and not (out / "made").exists()
    (out / "made").write_text("by linop")  # the same bytes, but the user's file now
    ctx.runner.calls.clear()
    report = attempt(ctx, registry, TRY_2)
    assert [r.module_id for r in report.results] == [files.id] and ctx.runner.executed_mutating == []
    assert (out / "a").read_text() == "a-original"
    assert (out / "made").exists() and report.kept == [str(out / "made")]


def test_file_and_undo_command_of_one_step_are_two_undo_steps(make_ctx, tmp_path):
    class Hardened(SecurityModule):
        id = "demo.hardened"
        title = "Hardened"

        def plan(self, ctx, answers):
            return Plan(self.id)

    ctx = make_ctx()
    made = tmp_path / "10-linop.conf"
    made.write_text("x")
    run = new_run(ctx, RUN_ID)
    run.journal.record("", "run", STARTED, phase="start", flow="batch", modules=[Hardened.id])
    run.journal.record(Hardened.id, "write", COMPLETED, kind="file", phase="apply", path=str(made), created=True,
                       undo=[["systemctl", "restart", "demo"]])
    run.journal.record("", "run", COMPLETED, phase="report")
    run.journal.close()

    def remove(argv):
        made.unlink()
        return Result(argv, 0)

    ctx.runner.on(["rm", "-f", str(made)], respond=remove)
    ctx.runner.on(["systemctl", "restart", "demo"], returncode=1)
    assert not attempt(ctx, registry_of(Hardened()), TRY_1).ok and not made.exists()
    made.write_text("written by the user")
    ctx.runner.on(["systemctl", "restart", "demo"], returncode=0)
    ctx.runner.calls.clear()
    report = attempt(ctx, registry_of(Hardened()), TRY_2)
    assert report.ok and [c.argv[2:] for c in ctx.runner.executed_mutating] == [("systemctl", "restart", "demo")]
    assert made.read_text() == "written by the user" and report.kept == [str(made)]


@pytest.mark.parametrize("recreated", [True, False])
def test_a_checkout_the_user_made_again_is_not_removed(make_ctx, tmp_path, monkeypatch, recreated):
    ctx = make_ctx()
    module = GnomeTerminalModule()
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / "file").write_text("linop")
    run = new_run(ctx, RUN_ID)
    run.journal.record("", "run", STARTED, phase="start", flow="batch", modules=[module.id])
    run.journal.record(module.id, "clone:checkout", COMPLETED, kind="git", phase="apply", path=str(checkout))
    run.journal.record("", "run", COMPLETED, phase="report")
    run.journal.close()
    time.sleep(0.05)  # older than the first attempt

    def killed(path):  # the process dies during / right after the removal, before anything is journaled
        if recreated:
            shutil.rmtree(path)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr("fai_linop.terminal.shutil", SimpleNamespace(rmtree=killed))
        assert attempt(ctx, registry_of(module), TRY_1) is None
    time.sleep(0.05)
    if recreated:
        checkout.mkdir()
        (checkout / "file").write_text("the user's own")
    report = attempt(ctx, registry_of(module), TRY_2)
    assert checkout.exists() is recreated and report.kept == ([str(checkout)] if recreated else [])


def test_an_attempt_of_an_older_version_is_continued(make_ctx, tmp_path):
    """Its journal has neither ``op`` nor ``files``: the closed module's ``done`` names still tell what is back."""
    ctx = make_ctx()
    enable(ctx, Settings.id)
    batch(new_run(ctx, RUN_ID), [Settings()])
    old = new_run(ctx, TRY_1).journal
    old.record("", "run", STARTED, phase="start", flow="rollback", target=RUN_ID, modules=[Settings.id])
    old.record(Settings.id, "module", STARTED, phase="rollback")
    old.record(Settings.id, "module", "failed", phase="rollback", done=["restore:three", "restore:one"],
               failed=["restore:two"])
    old.record("", "run", "failed", phase="report", target=RUN_ID)
    old.close()
    ctx.runner.calls.clear()
    assert attempt(ctx, registry_of(Settings()), TRY_2).ok
    assert [c.argv[-1] for c in ctx.runner.executed_mutating] == ["two"]


def test_a_refused_rollback_is_not_a_half_done_one(make_ctx, tmp_path):
    ctx = make_ctx()
    out, registry = three_files_run(ctx, tmp_path)
    copy = Path(BackupStore(ctx.paths.backup_dir(RUN_ID), ctx.runner).records()[0].copy)
    data = copy.read_bytes()
    copy.write_bytes(b"bit rot")
    assert attempt(ctx, registry, TRY_1).refused
    assert load_run(ctx.paths, RUN_ID).partly_rolled_back_by == ""
    copy.write_bytes(data)
    assert attempt(ctx, registry, TRY_2).ok and (out / "a").read_text() == "a-original"


# ===================================================================== CLI: runs / rollback / resume
def cli(argv, console, runner=None, registry=None, stdin=""):
    return main(argv, console=console, runner=runner or FakeRunner(programs={"sudo": "/usr/bin/sudo"}),
                registry=registry if registry is not None else Registry(), system="Linux", euid=1000,
                stdin=io.StringIO(stdin))


def test_linop_runs_lists_id_date_modules_status(make_ctx, tmp_path, console):
    ctx = make_ctx()
    two_module_run(ctx, tmp_path)
    assert cli(["runs"], console) == 0
    text = output(console)
    assert "20261129-120000-0001" in text and "demo.first, demo.second" in text and "completed" in text


def test_linop_runs_without_runs(console):
    assert cli(["runs"], console) == 0 and "No runs journaled yet" in output(console)


def test_linop_rollback_previews_then_restores(make_ctx, tmp_path, console):
    ctx = make_ctx()
    out, registry = two_module_run(ctx, tmp_path)
    assert cli(["--dry-run", "rollback"], console, registry=registry) == 0
    assert (out / "a").read_text() == "A-newer"
    assert cli(["rollback", "20261129-120000-0001", "-y"], console, registry=registry) == 0
    assert (out / "a").read_text() == "A-original"
    text = output(console)
    assert "newest first: demo.second, demo.first" in text
    assert cli(["rollback", "no-such-run", "-y"], console, registry=registry) == ExitCode.FAILURE


def test_linop_resume_without_interrupted_run(console):
    assert cli(["resume"], console) == 0 and "No interrupted run" in output(console)


# ===================================================================== damaged journals, refused preflight
STARTED_RUN = b'{"action": "run", "status": "started", "flow": "batch"}\n'


def write_journal(run_id: str, data: bytes) -> Path:
    path = Paths.from_env().journal_file(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("bad", [b"GARBAGE", b"\xff\xfe"])
def test_linop_runs_survives_a_damaged_journal(console, bad):
    write_journal("20261201-000000", b'{"a":1}\n' + bad + b'\n{"b":2}')
    assert [r.id for r in list_runs(Paths.from_env())] == ["20261201-000000"]
    assert cli(["runs"], console) == 0 and "20261201-000000" in output(console)


def test_unreadable_run_is_listed_and_nothing_older_is_resumed(monkeypatch):
    write_journal("20261201-000000", STARTED_RUN)
    broken = write_journal("20261202-000000", STARTED_RUN)

    def read(path):
        if path == broken:
            raise PermissionError("denied")
        return read_journal(path)

    monkeypatch.setattr(runs_module, "read_journal", read)
    paths = Paths.from_env()
    assert [r.status for r in list_runs(paths)] == ["unreadable", INTERRUPTED]
    assert find_interrupted(paths) is None and find_interrupted(paths, "20261202-000000") is None


def test_preflight_refusal_is_failed_and_not_resumed(make_ctx):
    ctx = make_ctx()
    refused = Preflight(ctx.runner, ctx.log, disk=lambda: CheckResult("disk", False, "2 GB free"),
                        network=lambda required: CheckResult("network", True, "ok"),
                        sudo=lambda r: CheckResult("sudo", True, "ok"), speed=None)
    enable(ctx, "demo.echo")
    with pytest.raises(PreflightFailed):
        BatchFlow(ctx, ConsoleUI(ctx.log, stream=io.StringIO("")), refused).run([DemoModule()], yes=True)
    assert list_runs(ctx.paths)[0].status == "failed"
    assert find_interrupted(ctx.paths) is None


def test_refused_resume_attempt_keeps_the_interrupted_run_resumable():
    write_journal("20261201-000000", STARTED_RUN)
    write_journal("20261202-000000",
                  b'{"action": "run", "status": "started", "flow": "batch", "resumes": "20261201-000000"}\n'
                  b'{"action": "preflight", "status": "failed"}\n'
                  b'{"action": "run", "status": "failed"}\n')
    assert find_interrupted(Paths.from_env()).id == "20261201-000000"


# ===================================================================== v1.0.0: every run of `linop` is journaled
def run_linop(console, argv, stdin, module, preflight):
    return main(argv, console=console, runner=FakeRunner(), registry=registry_of(module), stdin=io.StringIO(stdin),
                system="Linux", euid=1000, preflight=preflight)


@pytest.mark.parametrize(("argv", "stdin", "flow"), [
    ([], "1\n\ny\n", "overview"),
    (["install"], "1\n\ny\n", "overview"),
    (["-m", "demo.files"], "y\ny\n", "staged"),
])
def test_a_plain_linop_run_is_listed_and_rolled_back(make_ctx, console, paths, tmp_path, argv, stdin, flow):
    """Native test 2026-12-24 (N9 - N12): `linop` and `linop -m` left backups but no journal.jsonl, so `linop runs` did
    not list the run and `linop rollback` undid an OLDER one. D6: the journal is always written."""
    ctx = make_ctx()
    target = tmp_path / "etc" / "demo.conf"
    target.parent.mkdir(parents=True)
    target.write_text("mine\n")
    module, pf = Files(target.parent, {"demo.conf": "linop\n"}), ok_preflight(ctx)

    older = Files(tmp_path / "older", {"old.conf": "old\n"}, "demo.older")  # a journaled run from before
    enable(ctx, "demo.older")
    batch(new_run(ctx, "20200101-000000-aaaa"), [older])

    assert run_linop(console, argv, stdin, module, pf) == 0
    assert target.read_text() == "linop\n"
    newest = list_runs(paths)[0]
    assert (newest.flow, newest.modules, newest.status) == (flow, ["demo.files"], COMPLETED)

    assert run_linop(console, ["rollback", "--yes"], "", module, pf) == 0
    assert target.read_text() == "mine\n"
    assert (tmp_path / "older" / "old.conf").read_text() == "old\n"  # the older run is left alone


@pytest.mark.parametrize("argv", [[], ["--dry-run"], ["-m", "list"], ["check"], ["plan"], ["runs"]])
def test_a_command_that_changes_nothing_leaves_no_run(make_ctx, console, paths, tmp_path, argv):
    ctx = make_ctx()
    run_linop(console, argv, "q\n", Files(tmp_path / "x", {"a": "b"}), ok_preflight(ctx))
    assert not paths.runs_dir.exists() or not list(paths.runs_dir.iterdir())
