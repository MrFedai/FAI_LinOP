"""v4.3.2 K-3 / #6 (owner 2026-12-13): the apply stage is a ticked list — pending "[ ]", the running module (with the
progress hook under it), done "✓" + note, failed "✗" + reason, skipped "–" + reason; ONE "✓ preflight" line; the
package count is the module row's note; the end is one count line + the failed modules; the "no snapshot" warning is
one line worded from this run. FakeRunner + tmp_path only: the real system is never touched."""

from __future__ import annotations

import io
import re
from contextlib import contextmanager

import pytest
from rich.console import Console

from fai_linop.core.errors import LinopError, PreflightFailed
from fai_linop.core.flow import RUN_PLANS_FACT, BatchFlow, StagedFlow
from fai_linop.core.log import RunLog, read_log
from fai_linop.core.module import Action, Module, ModuleResult, Plan
from fai_linop.core.preflight import CheckResult, Preflight
from fai_linop.core.runner import Result
from fai_linop.core.state import FAILED, SKIPPED
from fai_linop.recovery import snapshot as snap
from fai_linop.ui import progress
from fai_linop.ui.menu import ConsoleUI
from fai_linop.ui.progress import ApplyList, track
from helpers import output


# ------------------------------------------------------------------ kit
class Good(Module):
    id = "t.good"
    title = "Applications"
    menu = "apps"
    order = 10

    def plan(self, ctx, answers):
        return Plan(self.id, [Action("t.good.run", "install vim", argv=("install", "vim"), sudo=True,
                                     needs_network=True)])

    def apply(self, ctx, plan):
        result = super().apply(ctx, plan)
        result.note = "1 installed"
        return result


class Bad(Module):
    id = "t.bad"
    title = "Broken"
    menu = "apps"
    order = 20

    def plan(self, ctx, answers):
        return Plan(self.id, [Action("t.bad.run", "break", argv=("break",))])

    def apply(self, ctx, plan):
        raise LinopError("mirror unreachable")


class Later(Module):
    id = "t.later"
    title = "Later"
    menu = "apps"
    order = 30

    def skip_reason(self, ctx):
        return "needs KDE"

    def plan(self, ctx, answers):  # pragma: no cover - never reached
        raise AssertionError("a skipped module is not planned")


PROFILE = '[modules]\n"t.good" = true\n"t.bad" = true\n"t.later" = true\n'


def preflight(ctx, *, speed="900 KiB/s", disk_ok=True):
    return Preflight(ctx.runner, ctx.log,
                     disk=lambda: CheckResult("disk", disk_ok, "50.0 GB free on / (need 10 GB)"),
                     network=lambda required: CheckResult("network", True, "reached archlinux.org:443", fatal=required),
                     sudo=lambda runner: CheckResult("sudo", True, "sudo available"),
                     speed=lambda: CheckResult("speed", "slow" not in speed, speed, fatal=False))


def run_batch(ctx, ui=None, **kw):
    ui = ui or ConsoleUI(ctx.log, stream=io.StringIO(""))
    return BatchFlow(ctx, ui, preflight(ctx, **kw), snapshot=snap.take_snapshot).run([Good(), Bad(), Later()],
                                                                                     yes=True)


def from_preflight(text: str) -> list[str]:
    lines = text.splitlines()
    return lines[lines.index("✓ preflight"):]


# ------------------------------------------------------------------ 1) the ticked rows without a terminal
def test_three_modules_one_failed_one_skipped_without_a_terminal(make_ctx, console):
    ctx = make_ctx(profile_text=PROFILE)
    outcome = run_batch(ctx)
    assert [r.status for r in outcome.results] == [SKIPPED, "completed", FAILED]
    assert from_preflight(output(console)) == [
        "✓ preflight",
        "✓ Applications — 1 installed",
        "✗ Broken — mirror unreachable",
        "– Later — needs KDE",
        "1 done · 1 failed · 1 skipped",
        "✗ Broken — mirror unreachable",
    ]
    text = output(console)
    assert "preflight disk" not in text and "KiB/s" not in text and ": done" not in text and "Summary" not in text
    logged = "\n".join(e["msg"] for e in read_log(ctx.log.path))  # the log file keeps every detail
    assert "preflight disk: 50.0 GB free" in logged and "preflight speed: 900 KiB/s" in logged
    assert "✓ Applications — 1 installed" in logged and "Broken: mirror unreachable" in logged
    assert "no filesystem snapshot" in logged  # the full warning, with its reason and hint


def test_verbose_shows_the_preflight_checks(make_ctx, console):
    ctx = make_ctx(profile_text=PROFILE)
    ctx.log.verbose = ctx.verbose = True
    run_batch(ctx)
    text = output(console)
    assert "preflight disk: 50.0 GB free" in text and "preflight speed: 900 KiB/s" in text and "✓ preflight" in text
    assert "no filesystem snapshot:" in text  # -v: the whole snapshot warning


def test_preflight_warning_and_error_are_always_shown(make_ctx, console):
    ctx = make_ctx(profile_text=PROFILE)
    run_batch(ctx, speed="slow connection: 120 KiB/s (< 500)")
    text = output(console)
    assert "! preflight speed: slow connection: 120 KiB/s (< 500)" in text and "✓ preflight" in text
    console.file.seek(0)
    console.file.truncate()
    ctx2 = make_ctx(profile_text=PROFILE)
    with pytest.raises(PreflightFailed):
        run_batch(ctx2, disk_ok=False)
    text = output(console)
    assert "✗ preflight disk: 50.0 GB free on / (need 10 GB)" in text and "✓ preflight" not in text
    assert "✓ Applications" not in text  # nothing applied: the list never opened


def test_staged_single_module_is_one_row(make_ctx, console):
    ctx = make_ctx()
    StagedFlow(ctx, ConsoleUI(ctx.log, stream=io.StringIO("y\n")), preflight(ctx)).run([Good()])
    text = output(console)
    assert text.count("✓ Applications — 1 installed") == 1 and ": done" not in text
    assert text.splitlines()[-1] == "1 done"


def test_dry_run_has_no_misleading_table(make_ctx, console):
    ctx = make_ctx(dry_run=True, profile_text=PROFILE)
    run_batch(ctx)
    text = output(console)
    assert "Dry run: nothing was changed." in text
    assert "Summary" not in text and "completed" not in text and " done" not in text
    assert text.splitlines()[-1] == "1 skipped"  # the one module decided before applying; no table


# ------------------------------------------------------------------ 2) the live list on a terminal
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def live_list():
    console = Console(file=io.StringIO(), force_terminal=True, width=65)
    rows = ApplyList(RunLog(console), [("a", "Alpha"), ("b", "Beta"), ("c", "Gamma")],
                     {"c": ModuleResult("c", status=SKIPPED, messages=["needs KDE"])}, live=True)
    return rows, console


def shown(rows: ApplyList) -> list[str]:
    out = Console(file=io.StringIO(), width=65, color_system=None)
    out.print(rows.renderable())
    return [ln.rstrip() for ln in output(out).splitlines()]


def test_live_list_shows_pending_running_and_finished_rows():
    rows, console = live_list()
    try:
        assert shown(rows) == ["[ ] Alpha", "[ ] Beta", "– Gamma — needs KDE"]
        rows.start("a")
        first = shown(rows)
        assert "Alpha  0:00" in first[0] and not first[0].startswith("[ ]") and first[1] == "[ ] Beta"
        rows.finish("a", ModuleResult("a", note="2 installed"))
        rows.start("b")
        rows.finish("b", ModuleResult("b", status=FAILED, messages=["boom"]))
        assert shown(rows) == ["✓ Alpha — 2 installed", "✗ Beta — boom", "– Gamma — needs KDE"]
    finally:
        rows.close()
    final = [ANSI.sub("", ln).strip() for ln in output(console).replace("\r", "\n").splitlines()]
    tail = [ln for ln in final if ln][-3:]  # the moving list is gone, the final list printed once
    assert tail == ["✓ Alpha — 2 installed", "✗ Beta — boom", "– Gamma — needs KDE"]


def test_progress_hook_draws_the_bar_under_the_running_row():
    """The hook for #5 (package-manager progress): ``track`` while a list is open puts its bar under the running
    row of that list — never a second live display."""
    rows, console = live_list()
    try:
        rows.start("a")
        with track(console, "Installing applications", total=4) as bar:
            bar.advance(2, where="vim")
            lines = shown(rows)
            assert "Alpha" in lines[0]
            assert lines[1].startswith("    Installing applications") and "50%" in lines[1] and "vim" in lines[1]
            assert lines[2] == "[ ] Beta" and bar.completed == 2
        assert len(shown(rows)) == 3  # the bar leaves with its step
    finally:
        rows.close()
    assert progress._active is None


def test_without_a_terminal_the_hook_draws_nothing(make_ctx):
    rows = ApplyList(make_ctx().log, [("a", "Alpha")], live=False)
    try:
        rows.start("a")
        with track(rows.console, "Installing", total=3) as bar:
            bar.advance(1, where="vim")
            assert bar.progress is None and bar.completed == 1
    finally:
        rows.close()


def test_paused_takes_the_live_list_off_the_terminal():
    rows, _ = live_list()
    try:
        assert rows._live is not None and rows._live.is_started
        with rows.paused():
            assert not rows._live.is_started
        assert rows._live.is_started
    finally:
        rows.close()


# ------------------------------------------------------------------ 7) sudo never prompts under the live list
class LiveUI(ConsoleUI):
    """A ConsoleUI whose list says "live" (as on a terminal) and records each pause."""

    def __init__(self, log, events):
        super().__init__(log, stream=io.StringIO(""))
        self.events = events

    def apply_list(self, rows, known):
        lst = super().apply_list(rows, known)
        lst.live = True
        plain = lst.paused

        @contextmanager
        def paused():
            self.events.append("pause")
            with plain():
                yield
            self.events.append("resume")

        lst.paused = paused  # type: ignore[method-assign]
        return lst


def test_expired_sudo_is_renewed_with_the_list_paused(make_ctx):
    ctx, events = make_ctx(profile_text=PROFILE), []
    ctx.runner.on(["sudo", "-n", "true"], returncode=1)
    ctx.runner.on(["sudo", "-v"], respond=lambda argv: events.append("sudo -v") or Result(argv, 0))
    run_batch(ctx, LiveUI(ctx.log, events))
    assert events == ["pause", "sudo -v", "resume"]  # only before the module that uses sudo (Applications)


def test_cached_sudo_needs_no_pause_and_a_plain_list_never_checks(make_ctx):
    ctx, events = make_ctx(profile_text=PROFILE), []
    run_batch(ctx, LiveUI(ctx.log, events))
    assert events == [] and ("sudo", "-n", "true") in [c.argv for c in ctx.runner.calls]
    ctx2 = make_ctx(profile_text=PROFILE)
    run_batch(ctx2)
    assert ("sudo", "-n", "true") not in [c.argv for c in ctx2.runner.calls]


# ------------------------------------------------------------------ 6) the "no snapshot" line
def test_no_snapshot_line_follows_this_run(make_ctx):
    ctx = make_ctx()
    assert snap.no_snapshot_line(ctx) == "no snapshot: per-file backups only (Timeshift in Applications adds snapshots)"
    ctx.facts[RUN_PLANS_FACT] = [("apps.install", Plan("apps.install", [
        Action("apt.install", "install 2 packages", argv=("apt-get", "install", "-y", "vim", "timeshift"))]))]
    assert snap.no_snapshot_line(ctx) == "no snapshot: per-file backups only; Timeshift is installed in this run"
    ctx.facts[RUN_PLANS_FACT].append(("optimize.snapshot", Plan("optimize.snapshot")))
    assert snap.no_snapshot_line(ctx) == "no snapshot now: snapshot at the end of this run"


def test_no_snapshot_line_only_with_verbose(make_ctx, tmp_path):
    console = Console(file=io.StringIO(), width=65, highlight=False)
    ctx = make_ctx()
    ctx.log.console = console
    ctx.facts[RUN_PLANS_FACT] = [("optimize.snapshot", Plan("optimize.snapshot"))]
    snap.take_snapshot(ctx, root=tmp_path)
    assert output(console) == ""  # owner 2026-12-13 (v4.3.2): no snapshot tool is a state — log file and -v only
    ctx.log.verbose = True
    snap.take_snapshot(ctx, root=tmp_path)
    assert " ".join(output(console).split()).startswith("no snapshot now: snapshot at the end of this run — no filesystem")
