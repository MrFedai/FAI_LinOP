"""The bar of one long step (v4.3.2 K-4): ``follow`` + ``Feed`` fed by a progress parser, drawn under the running
module's row; percent and ETA only when the tool gives a percent, a speed only when the tool prints one."""

from __future__ import annotations

import io

from rich.console import Console

from fai_linop.core.log import RunLog
from fai_linop.core.runner import FakeRunner
from fai_linop.package.apt import parse_status
from fai_linop.package.base import Step, parse_git, program_of
from fai_linop.ui import progress
from fai_linop.ui.progress import ApplyList, Feed, follow

UPGRADE = "\n".join([
    "Reading package lists...",
    "dlstatus:1:0:Retrieving file 1 of 3",
    "Get:1 http://archive.ubuntu.com/ubuntu noble-updates/main amd64 libc6 amd64 2.39-0ubuntu8.4 [3,262 kB]",
    "dlstatus:2:40:Retrieving file 2 of 3",
    "dlstatus:3:80:Retrieving file 3 of 3",
    "Fetched 45.2 MB in 12s (3,800 kB/s)",
    "pmstatus:dpkg-exec:0:Running dpkg",
    "pmstatus:libc6:amd64:25.0000:Unpacking libc6:amd64",
    "Setting up libc6:amd64 (2.39-0ubuntu8.4) ...",
    "pmstatus:libc6:amd64:75.0000:Configuring libc6:amd64",
])


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def live_rows() -> tuple[ApplyList, Console]:
    console = Console(file=io.StringIO(), force_terminal=True, width=65)
    return ApplyList(RunLog(console), [("system.base", "Base system"), ("apps.install", "Applications")],
                     live=True), console


def shown(rows: ApplyList) -> list[str]:
    out = Console(file=io.StringIO(), width=65, color_system=None)
    out.print(rows.renderable())
    return [line.rstrip() for line in out.file.getvalue().splitlines()]


def test_bar_sits_under_the_running_row_and_follows_apt():
    rows, console = live_rows()
    clock = Clock()
    try:
        rows.start("system.base")
        with follow(console, "Upgrade all packages with apt", get_time=clock) as feed:
            assert "Upgrade all packages" in shown(rows)[1]  # no percent yet: label + elapsed time
            assert "%" not in shown(rows)[1] and "ETA" not in shown(rows)[1]
            handle = feed.handler(parse_status)
            handle("dlstatus:1:10:Retrieving file 1 of 3")
            clock.now += 2
            handle("dlstatus:2:40:Retrieving file 2 of 3")
            bar = shown(rows)[1]
            assert bar.startswith("    Downloading") and "40%" in bar and "ETA" in bar
            assert "/s" not in bar  # apt gives no bytes: no speed is shown
            handle("pmstatus:libc6:amd64:25.0000:Unpacking libc6:amd64")
            bar = shown(rows)[1]
            assert "Installing" in bar and "25%" in bar and "Unpacking libc6" in bar
            assert "ETA" not in bar  # a new phase: the ETA is estimated afresh, not carried over
            assert shown(rows)[2] == "[ ] Applications"
        assert len(shown(rows)) == 2  # the bar leaves with its step
    finally:
        rows.close()
    assert progress._active is None


def test_speed_only_when_the_tool_prints_one():
    rows, console = live_rows()
    try:
        rows.start("system.base")
        with follow(console, "Downloading ohmyzsh") as feed:
            feed.handler(parse_git)("Receiving objects:  45% (450/1000), 1.20 MiB | 2.30 MiB/s")
            assert "2.30 MiB/s" in shown(rows)[1] and "45%" in shown(rows)[1]
    finally:
        rows.close()


def test_no_percent_means_no_percent_and_no_eta():
    """A build / a tool without a percent: stage + elapsed time, never a made-up percent or ETA."""
    feed = Feed(progress.build_step_progress(Console(file=io.StringIO(), width=65)), "Building")
    feed.step(Step("Building", None, "yay-bin"))
    task = feed.progress.tasks[0]
    assert task.total is None
    assert str(progress.PercentColumn().render(task)) == ""
    assert "ETA" not in str(progress.TimeColumn().render(task))


def test_a_lower_percent_restarts_the_pass():
    feed = Feed(progress.build_step_progress(Console(file=io.StringIO(), width=65)), "Upgrading")
    feed.step(Step("Checking", 90.0, "keys"))
    first = feed.task
    feed.step(Step("Checking", 10.0, "integrity"))
    assert feed.task != first and feed.percent == 10.0 and feed.progress.tasks[0].completed == 10.0


def test_without_a_terminal_nothing_is_drawn_and_nothing_printed():
    console = Console(file=io.StringIO(), width=65)  # not a terminal (pipe, log)
    with follow(console, "Upgrading") as feed:
        feed.handler(parse_status)("dlstatus:1:50:Retrieving file 1 of 2")
        assert feed.progress is None and feed.percent == 50.0
    assert console.file.getvalue() == ""
    rows = ApplyList(RunLog(console), [("a", "Alpha")], live=False)
    try:
        rows.start("a")
        with follow(console, "Upgrading") as feed:
            assert feed.progress is None
    finally:
        rows.close()
    assert "Upgrading" not in console.file.getvalue()


def test_dry_run_draws_nothing_and_runs_nothing():
    runner = FakeRunner(dry_run=True).on(["apt-get"], prefix=True, stdout=UPGRADE)
    console = Console(file=io.StringIO(), force_terminal=True, width=65)
    seen: list[str] = []
    with follow(console, "Upgrading", show=False) as feed:
        runner.run(["apt-get", "upgrade"], sudo=True, on_line=lambda line: (seen.append(line), feed.handler(
            parse_status)(line)))
        assert feed.progress is None
    assert seen == [] and runner.executed_mutating == []


def test_a_nested_step_hands_the_place_back():
    rows, console = live_rows()
    try:
        rows.start("apps.install")
        with follow(console, "Installing", total=3) as outer:
            outer.advance(0, where="apt: 2 packages")
            with follow(console, "Add the Flathub remote") as inner:
                assert rows._progress is inner.progress
            assert rows._progress is outer.progress
            assert "1/3 apt: 2 packages" in shown(rows)[2]
    finally:
        rows.close()


class StreamSpy(FakeRunner):
    """Records which commands were run with a line callback (= with a progress bar)."""

    def __init__(self, **kwargs) -> None:
        super().__init__(programs={"sudo": "/usr/bin/sudo"}, **kwargs)
        self.streamed: list[tuple[str, ...]] = []

    def run(self, argv, **kwargs):
        if kwargs.get("on_line") is not None:
            self.streamed.append(tuple(argv))
        return super().run(argv, **kwargs)


def test_the_long_steps_stream_their_output(make_ctx):
    """system.base upgrade (run_actions), the Timeshift snapshot, the cache cleaning and the Oh-My-Zsh fetch run
    with a line callback; a short file step does not."""
    from fai_linop.core.module import Action
    from fai_linop.optimize.cleanup import _clean_with_progress
    from fai_linop.package.base import run_actions
    from fai_linop.recovery.snapshot import TIMESHIFT, SnapshotTool, run_snapshot
    from fai_linop.security.base import Step as OptStep

    spy = StreamSpy()
    ctx = make_ctx(runner=spy)
    upgrade = Action("apt.upgrade", "Upgrade all packages with apt", kind="package", sudo=True,
                     argv=("env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "-o", "APT::Status-Fd=1", "upgrade"))
    remove = Action("cleanup.temp", "Remove staging folders", kind="command", argv=("rm", "-rf", "--", "/x"))
    assert run_actions(ctx, "system.base", [upgrade, remove]).failed == []
    run_snapshot(ctx, SnapshotTool(TIMESHIFT, "installed"), "linop")
    cache = OptStep("cleanup.cache", "Clean the package cache", kind="command", argv=("apt-get", "autoclean"),
                    sudo=True)
    assert _clean_with_progress(ctx, cache).ok
    assert [program_of(argv) for argv in spy.streamed] == ["apt-get", "timeshift", "apt-get"]  # never the rm


def test_count_and_item_for_a_step_of_several_commands():
    feed = Feed(None, "Installing applications", total=9)
    feed.advance(0, where="apt: 7 packages")
    feed.step(Step("Installing", 30.0, "Unpacking zsh"))
    assert feed.text() == "1/9 apt: 7 packages · Unpacking zsh"
    feed.advance(7, where="org.example.App")
    assert feed.text() == "8/9 org.example.App" and feed.completed == 7
