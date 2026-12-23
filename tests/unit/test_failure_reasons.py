"""v4.1.1 203 / 204 / 303: a failure says why, an OSError fails one module (not the run), nothing fails silently.

FakeRunner + tmp_path only: no real command, no real system change.
"""

from __future__ import annotations

import errno
import io
import os
from pathlib import Path

import pytest
from rich.console import Console

from fai_linop.core import flow as flow_module
from fai_linop.core.flow import SNAPSHOT_FAILED, SNAPSHOT_NONE, BatchFlow
from fai_linop.core.journal import read_journal
from fai_linop.core.log import RunLog, read_log
from fai_linop.core.module import Action, Module, Plan
from fai_linop.core.preflight import CheckResult, Preflight, check_sudo
from fai_linop.core.runner import FakeRunner, Result, failure_reason, os_reason
from fai_linop.desktop import wallpaper
from fai_linop.detect.drivers import detect_driver_state
from fai_linop.dotfiles.deploy import DeployPlan, write_changes
from fai_linop.dotfiles.diff import FileChange
from fai_linop.fonts.manager import apply_actions, file_action
from fai_linop.package.base import PathAction, run_actions
from fai_linop.recovery.snapshot import SnapshotResult, take_snapshot
from fai_linop.terminal import Source, clone_action, clone_handler
from fai_linop.ui.menu import ConsoleUI
from helpers import DemoModule, output


# ------------------------------------------------------------------ helpers
def ok_preflight(ctx):
    return Preflight(ctx.runner, ctx.log, disk=lambda: CheckResult("disk", True, "ok"),
                     network=lambda required: CheckResult("network", True, "ok", fatal=required),
                     sudo=lambda runner: CheckResult("sudo", True, "ok"), speed=None)


def batch(ctx, modules, snapshot=None):
    ui = ConsoleUI(ctx.log, stream=io.StringIO(""))
    return BatchFlow(ctx, ui, ok_preflight(ctx), snapshot=snapshot).run(modules, yes=True)


def open_started(entries) -> list[tuple[str, str]]:
    """(module, action) pairs whose last journal status is still "started" (an unfinished step)."""
    last: dict[tuple[str, str], str] = {}
    for e in entries:
        if "module" in e and "action" in e:
            last[(e["module"], e["action"])] = e["status"]
    return [k for k, v in last.items() if v == "started"]


def change(target: Path, new: bytes = b"new\n") -> FileChange:
    return FileChange(target.name, target, new, None, "/dev/null", "repo:x")


class FileModule(Module):
    """Writes one managed file through apply_actions (as terminal / shell modules do)."""

    id = "demo.file"
    title = "File"
    menu = "terminal"
    order = 5

    def __init__(self, target: Path) -> None:
        self.target = target

    def plan(self, ctx, answers):
        return Plan(self.id, [file_action(change(self.target), "write the file")])

    def apply(self, ctx, plan):
        return apply_actions(ctx, self.id, plan.actions)


class RaisingModule(Module):
    """apply() raises an OSError the module did not catch."""

    id = "demo.raise"
    title = "Raise"
    menu = "terminal"
    order = 6

    def plan(self, ctx, answers):
        return Plan(self.id, [Action("x", "do x", argv=("true",))])

    def apply(self, ctx, plan):
        raise PermissionError(errno.EACCES, "Permission denied", "/ro/target")


def profile_for(*ids: str) -> str:
    return "[modules]\n" + "".join(f'"{i}" = true\n' for i in ids)


# ------------------------------------------------------------------ failure_reason (204)
def test_failure_reason_names_the_cause():
    assert failure_reason(Result(("pacman", "-S"), 124, timed_out=True), timeout=3600) == "timed out after 3600 s"
    assert failure_reason(Result(("sudo", "--", "git", "clone"), 127, stderr="No such file")) == "git not found"
    assert failure_reason(Result(("apt-get",), 100, stderr="Reading…\nE: Unable to locate package x\n")) == \
        "exit code 100: E: Unable to locate package x"
    assert failure_reason(Result(("x",), 2)) == "exit code 2"
    assert os_reason(PermissionError(errno.EACCES, "Permission denied", "/ro/f")) == "/ro/f: Permission denied"


# ------------------------------------------------------------------ write_atomic / write_changes (203)
def test_unwritable_target_fails_the_file_and_leaves_no_tmp(make_ctx, tmp_path):
    ctx = make_ctx()
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")  # the target's parent is a file: mkdir fails (OSError) even when run as root
    target = blocker / "conf"
    plan = DeployPlan("demo", [change(target)], shown=True)
    res = write_changes(plan, journal=ctx.journal, backup=ctx.backup, dry_run=False)
    assert res.failed == ["conf"] and res.written == []
    assert res.messages[0].startswith("conf: not written — ")
    assert open_started(read_journal(ctx.journal.path)) == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only folder")
def test_read_only_folder_fails_the_file_and_leaves_no_tmp(make_ctx, tmp_path):
    ctx = make_ctx()
    folder = tmp_path / "ro"
    folder.mkdir()
    folder.chmod(0o555)
    try:
        res = write_changes(DeployPlan("demo", [change(folder / "conf")], shown=True), journal=ctx.journal,
                            backup=ctx.backup, dry_run=False)
        assert res.failed == ["conf"] and res.messages == ["conf: not written — Permission denied"]
        assert list(folder.iterdir()) == []  # no .conf.linop-tmp
    finally:
        folder.chmod(0o755)
    assert open_started(read_journal(ctx.journal.path)) == []


def test_failed_replace_removes_the_temporary_file(make_ctx, tmp_path, monkeypatch):
    ctx = make_ctx()
    target = tmp_path / "dir" / "conf"

    def full_disk(src, dst):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("fai_linop.dotfiles.deploy.os.replace", full_disk)
    res = write_changes(DeployPlan("demo", [change(target)], shown=True), journal=ctx.journal, backup=ctx.backup,
                        dry_run=False)
    assert res.messages == ["conf: not written — No space left on device"]
    assert list(target.parent.iterdir()) == []  # no .conf.linop-tmp left behind
    assert open_started(read_journal(ctx.journal.path)) == []


def test_unwritable_file_fails_its_module_and_the_next_module_runs(make_ctx, tmp_path):
    ctx = make_ctx(profile_text=profile_for("demo.file", "demo.echo"))
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    outcome = batch(ctx, [FileModule(blocker / "conf"), DemoModule()])
    status = {r.module_id: r.status for r in outcome.results}
    assert status == {"demo.file": "failed", "demo.echo": "completed"}
    file_result = next(r for r in outcome.results if r.module_id == "demo.file")
    assert any("conf: not written — " in m for m in file_result.messages)
    assert open_started(read_journal(ctx.journal.path)) == []


# ------------------------------------------------------------------ flow OSError net (303)
def test_oserror_in_apply_fails_one_module_and_the_run_goes_on(make_ctx, console):
    ctx = make_ctx(profile_text=profile_for("demo.raise", "demo.echo"))
    outcome = batch(ctx, [RaisingModule(), DemoModule()])
    raised = next(r for r in outcome.results if r.module_id == "demo.raise")
    assert raised.status == "failed" and "/ro/target: Permission denied" in raised.messages
    assert next(r for r in outcome.results if r.module_id == "demo.echo").status == "completed"
    assert open_started(read_journal(ctx.journal.path)) == []
    assert "✗ Raise — /ro/target: Permission denied" in output(console)  # its row (v4.3.2 K-3)


# ------------------------------------------------------------------ run_actions / apply_actions (204, 303)
def test_run_actions_failed_step_names_the_step_and_the_cause(make_ctx, console):
    ctx = make_ctx(runner=FakeRunner().on(["pkg", "install", "x"], returncode=1, stderr="E: boom\n"))
    actions = [Action("a", "a", argv=("true",)), Action("pkg.install", "install x", kind="package",
                                                       argv=("pkg", "install", "x"))]
    result = run_actions(ctx, "demo", actions)
    assert result.status == "partial" and result.failed == ["pkg.install"]
    assert "pkg.install: exit code 1: E: boom" in result.messages
    assert "pkg.install: exit code 1: E: boom" in output(console)  # ctx.log.error, not only the journal


def test_run_actions_timeout_says_timed_out(make_ctx):
    ctx = make_ctx(runner=FakeRunner().on(["pkg", "install"], prefix=True, returncode=124, timed_out=True))
    result = run_actions(ctx, "demo", [Action("pkg.install", "install", kind="package", argv=("pkg", "install"))])
    assert result.messages == ["pkg.install: timed out after 3600 s"]


def test_run_actions_raising_file_step_closes_its_journal_entry(make_ctx, monkeypatch):
    ctx = make_ctx()

    def refuse(*a, **k):
        raise OSError(errno.EROFS, "Read-only file system", "/etc/x.conf")

    monkeypatch.setattr("fai_linop.package.base.write_root_file", refuse)
    result = run_actions(ctx, "demo", [PathAction("w", "write", kind="file", path="/etc/x.conf", content="x")])
    assert result.status == "failed" and result.messages == ["w: /etc/x.conf: Read-only file system"]
    assert open_started(read_journal(ctx.journal.path)) == []


def test_apply_actions_timeout_says_timed_out(make_ctx):
    ctx = make_ctx(runner=FakeRunner().on(["fc-cache"], prefix=True, returncode=124, timed_out=True))
    result = apply_actions(ctx, "fonts.manager", [Action("fc", "refresh", argv=("fc-cache", "-f"))])
    assert result.status == "failed" and result.messages[0].startswith("fc: timed out after ")


# ------------------------------------------------------------------ check_sudo (204)
def test_check_sudo_timeout_says_no_password():
    runner = FakeRunner(programs={"sudo": "/usr/bin/sudo"})
    runner.on(["sudo", "-n", "true"], returncode=1).on(["sudo", "-v"], returncode=124, timed_out=True)
    res = check_sudo(runner)
    assert not res.ok and "no password entered within 120 s" in res.detail


# ------------------------------------------------------------------ wallpaper (204)
def wall_action() -> Action:
    return Action("wallpaper:repo", "clone", kind="wallpaper",
                  argv=("git", "-c", "protocol.ext.allow=never", "clone", "--depth", "1", "--", "https://x/w", "/d"))


def test_wallpaper_git_missing_is_not_a_credentials_problem(make_ctx):
    ctx = make_ctx(runner=FakeRunner().on(["git"], prefix=True, returncode=127, stderr="No such file"))
    out = wallpaper.handler(ctx, "desktop.gnome", wall_action())
    assert not out.ok and "git not found" in out.message and "credentials" not in out.message


def test_wallpaper_auth_error_names_the_credentials(make_ctx):
    stderr = "fatal: could not read Username for 'https://github.com': terminal prompts disabled\n"
    ctx = make_ctx(runner=FakeRunner().on(["git"], prefix=True, returncode=128, stderr=stderr))
    out = wallpaper.handler(ctx, "desktop.gnome", wall_action())
    assert not out.ok and "your git credentials" in out.message


def test_wallpaper_other_git_error_shows_its_cause(make_ctx):
    ctx = make_ctx(runner=FakeRunner().on(["git"], prefix=True, returncode=128,
                                          stderr="fatal: unable to access: Could not resolve host: x\n"))
    out = wallpaper.handler(ctx, "desktop.gnome", wall_action())
    assert "Could not resolve host" in out.message and "credentials" not in out.message


# ------------------------------------------------------------------ drivers probe (204)
def test_lspci_failure_is_not_reported_as_missing(tmp_path):
    runner = FakeRunner(programs={"lspci": "/usr/bin/lspci"})
    runner.on(["lspci", "-k", "-nn", "-D"], returncode=1, stderr="pcilib: Cannot open /sys/bus/pci/devices\n")
    state = detect_driver_state(runner, root=tmp_path)
    lspci = [p for p in state.problems if p.startswith("lspci")]
    assert lspci and "failed" in lspci[0] and "Cannot open" in lspci[0]
    assert not any("install pciutils" in p for p in state.problems)


def test_lspci_missing_suggests_pciutils(tmp_path):
    state = detect_driver_state(FakeRunner(), root=tmp_path)
    assert any("install pciutils" in p for p in state.problems)


# ------------------------------------------------------------------ snapshot line in the summary (303, D6)
def test_no_snapshot_tool_shows_a_summary_line(make_ctx, console):
    ctx = make_ctx(profile_text=profile_for("demo.echo"))
    outcome = batch(ctx, [DemoModule()], snapshot=take_snapshot)  # FakeRunner: no snapper / timeshift / btrfs
    assert outcome.results[0].messages[0] == SNAPSHOT_NONE
    assert SNAPSHOT_NONE not in output(console)  # owner 2026-12-13 (v4.3.2): a state — the result and -v keep it


def test_failed_snapshot_and_missing_hook_show_a_summary_line(make_ctx):
    ctx = make_ctx(profile_text=profile_for("demo.echo"))
    failed = batch(ctx, [DemoModule()], snapshot=lambda c: SnapshotResult(False, "snapper", message="x"))
    assert failed.results[0].messages[0] == SNAPSHOT_FAILED
    ctx2 = make_ctx(profile_text=profile_for("demo.echo"))
    assert batch(ctx2, [DemoModule()]).results[0].messages[0] == SNAPSHOT_NONE


def test_taken_snapshot_adds_no_line(make_ctx):
    ctx = make_ctx(profile_text=profile_for("demo.echo"))
    outcome = batch(ctx, [DemoModule()], snapshot=lambda c: SnapshotResult(True, "snapper", "42"))
    assert SNAPSHOT_NONE not in outcome.results[0].messages and SNAPSHOT_FAILED not in outcome.results[0].messages


# ------------------------------------------------------------------ clone rename (303)
SRC = Source("demo", "https://example.invalid/demo.git", "0" * 40)


class CloneModule(Module):
    id = "demo.clone"
    title = "Clone"
    menu = "terminal"
    order = 4

    def __init__(self, dest: Path) -> None:
        self.dest = dest

    def plan(self, ctx, answers):
        return Plan(self.id, [clone_action(SRC, self.dest)])

    def apply(self, ctx, plan):
        return apply_actions(ctx, self.id, plan.actions, {"git": clone_handler})


def clone_runner(dest: Path) -> FakeRunner:
    tmp = dest.parent / f".{dest.name}.linop-tmp"

    def checkout(argv):
        (tmp / "file").parent.mkdir(parents=True, exist_ok=True)
        (tmp / "file").write_text("x")
        return Result(argv, 0)

    return FakeRunner().on(["git", "-C", str(tmp), "checkout", "-q", "FETCH_HEAD"], respond=checkout)


def test_clone_rename_oserror_fails_the_module_and_the_next_runs(make_ctx, tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "foreign").write_text("y")  # appeared meanwhile: rename onto a non-empty folder fails
    ctx = make_ctx(runner=clone_runner(dest), profile_text=profile_for("demo.clone", "demo.echo"))
    outcome = batch(ctx, [CloneModule(dest), DemoModule()])
    status = {r.module_id: r.status for r in outcome.results}
    assert status == {"demo.clone": "failed", "demo.echo": "completed"}
    clone = next(r for r in outcome.results if r.module_id == "demo.clone")
    assert any("not created" in m for m in clone.messages)
    assert not (tmp_path / ".dest.linop-tmp").exists() and (dest / "foreign").read_text() == "y"
    assert open_started(read_journal(ctx.journal.path)) == []


# ------------------------------------------------------------------ V19: the reason everywhere, on one line
def test_no_module_prints_a_bare_exit_code():
    """Only ``core/runner.py`` (``failure_reason``) words an exit code; every other file says why through it."""
    package = Path(flow_module.__file__).parents[1]
    bare = [f"{p.relative_to(package)}:{n}" for p in sorted(package.rglob("*.py"))
            if p != package / "core" / "runner.py"
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1) if "exit code {" in line]
    assert bare == []


@pytest.mark.parametrize("verbose", [False, True])
def test_a_failed_step_is_one_terminal_line_with_its_reason(tmp_path, verbose):
    console = Console(file=io.StringIO(), width=60, record=True)
    log = RunLog(console, tmp_path / "run.jsonl", verbose=verbose)
    reason = failure_reason(Result(("apt-get", "install", "x"), 100, "", "Reading lists\nE: Unable to locate package "
                                   "a-package-with-a-rather-long-name\n"))
    log.error(f"apt.install: {reason}", one_line=True)
    log.close()
    lines = console.export_text().splitlines()
    assert lines[0].startswith("✗ apt.install: exit code 100: E: Unable to locate")
    assert (len(lines) == 1 and lines[0].endswith("…")) is not verbose
    assert "a-package-with-a-rather-long-name" in read_log(tmp_path / "run.jsonl")[-1]["msg"]  # the file keeps it all
