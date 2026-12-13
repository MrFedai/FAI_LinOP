"""The one progress display (SYS-028): percent, where (step / file), rate and ETA for long steps."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.padding import Padding
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    ProgressColumn,
    Task,
    TaskID,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)
from rich.spinner import Spinner
from rich.table import Column
from rich.text import Text

from fai_linop.core.flow import MARKS, known_note, result_note, row_text
from fai_linop.core.log import RunLog, print_line
from fai_linop.core.module import ModuleResult
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED


class RateColumn(ProgressColumn):
    """Items per second (rich only ships a byte-rate column)."""

    def render(self, task: Task) -> Text:
        speed = task.finished_speed or task.speed
        return Text(f"{speed:.1f}/s" if speed else "  -/s", style="progress.data.speed")


WIDE = 110  # below this many columns the rate / ETA columns are left out: no cut-off columns (v4.1.1 406)


@dataclass
class Tracker:
    progress: Progress | None  # None: nothing is drawn (dry run)
    task: TaskID | None
    done: float = 0

    def advance(self, amount: float = 1, *, where: str | None = None) -> None:
        """Advance; ``where`` names the current step / file / package shown next to the bar."""
        self.done += amount
        if self.progress is None or self.task is None:
            return
        if where is not None:
            self.progress.update(self.task, where=where)
        self.progress.advance(self.task, amount)

    @property
    def completed(self) -> float:
        return self.progress.tasks[0].completed if self.progress is not None else self.done


# ------------------------------------------------------------------ one long command (v4.3.2 K-4)
class PercentColumn(ProgressColumn):
    """The tool's own percent; nothing when the tool gives none (never a made-up number)."""

    def render(self, task: Task) -> Text:
        return Text("" if task.total is None else f"{task.percentage:>3.0f}%", style="progress.percentage")


class TimeColumn(ProgressColumn):
    """ETA once the tool's percent has moved (estimated from it); elapsed time while the tool gives no percent."""

    def render(self, task: Task) -> Text:
        if task.total is None:
            elapsed = int(task.elapsed or 0)
            return Text(f"{elapsed // 60}:{elapsed % 60:02d}", style="progress.elapsed")
        remaining = task.time_remaining
        if remaining is None or task.finished:
            return Text("")
        seconds = int(remaining)
        return Text(f"ETA {seconds // 60}:{seconds % 60:02d}", style="progress.remaining")


STEP_BAR = 20


def build_step_progress(console: Console, get_time: Callable[[], float] | None = None) -> Progress:
    """phase · bar (pulses without a percent) · percent · ETA (elapsed without a percent) · where + the tool's speed.
    No speed column of its own: a speed is shown only when the tool prints one (part of ``where``)."""
    return Progress(
        TextColumn("{task.description}", table_column=Column(no_wrap=True)),
        BarColumn(bar_width=STEP_BAR if console.width >= 90 else STEP_BAR // 2),  # narrow: room for "where"
        PercentColumn(),
        TimeColumn(),
        TextColumn("{task.fields[where]}", style="dim", table_column=Column(no_wrap=True, overflow="ellipsis",
                                                                             ratio=1)),
        console=console,
        get_time=get_time,
        expand=True,
    )


class Feed:
    """The progress of one long step, fed with the tool's output lines through a parser (``handler``).

    A new phase, or a percent lower than the last one (the next pass of a counter), restarts the bar so the ETA
    is estimated afresh. ``advance`` / ``begin``: a step made of several commands (apps install) counts its items,
    shown as ``3/9`` before ``where``. ``progress`` None: nothing is drawn (dry run, no terminal), the state is kept."""

    def __init__(self, progress: Progress | None, label: str, total: int = 0) -> None:
        self.progress = progress
        self.label = label
        self.total = total
        self.done = 0
        self.phase = ""
        self.percent: float | None = None
        self.item = ""
        self.where = ""
        self.speed = ""
        self.task: TaskID | None = None
        if progress is not None:
            self.task = progress.add_task(label, total=None, where="")
        self._draw()

    # ---------------------------------------------------------------- a parser's lines
    def handler(self, parser: Callable[[str], Any] | None) -> Callable[[str], None]:
        def handle(line: str) -> None:
            step = parser(line) if parser is not None else None
            if step is not None:
                self.step(step)

        return handle

    def step(self, step: Any) -> None:
        """``step``: a ``package.base.Step`` (phase, percent, where, speed — only what the tool printed)."""
        percent = step.percent
        restart = (step.phase and step.phase != self.phase) or (
            percent is not None and self.percent is not None and percent < self.percent)
        if restart:
            self._restart(step.phase or self.phase)
        if percent is not None:
            self.percent = max(0.0, min(float(percent), 100.0))
        if step.where:
            self.where = step.where
        self.speed = step.speed or (self.speed if not restart else "")
        self._draw()

    # ---------------------------------------------------------------- a step of several commands
    def begin(self, item: str) -> None:
        """A new command of the step starts (``item``: the package / group it installs)."""
        self.item = item
        self.where = ""
        self._restart("")
        self._draw()

    def advance(self, amount: float = 1, *, where: str | None = None) -> None:
        """Tracker-compatible: ``where`` = the next command starts; ``amount`` = items finished."""
        self.done += int(amount)
        if where is not None:
            self.begin(where)
        else:
            self._draw()

    @property
    def completed(self) -> float:
        return self.done

    # ---------------------------------------------------------------- drawing
    def text(self) -> str:
        """The ``where`` column: ``3/9 zsh · Unpacking zsh · 2.3 MiB/s`` (count only for a step of several items)."""
        count = f"{min(self.done + 1, self.total)}/{self.total}" if self.total else ""
        parts = [p for p in (" ".join(x for x in (count, self.item) if x), self.where, self.speed) if p]
        return " · ".join(dict.fromkeys(parts))

    def _restart(self, phase: str) -> None:
        """A fresh task: no percent (pulsing bar, elapsed time) and no speed samples left for the ETA."""
        self.phase = phase
        self.percent = None
        self.speed = ""
        if self.progress is not None and self.task is not None:
            self.progress.remove_task(self.task)
            self.task = self.progress.add_task(phase or self.label, total=None, where="")

    def _draw(self) -> None:
        if self.progress is None or self.task is None:
            return
        if self.percent is None:
            self.progress.update(self.task, description=self.phase or self.label, where=self.text())
        else:
            self.progress.update(self.task, description=self.phase or self.label, total=100.0,
                                 completed=self.percent, where=self.text())


@contextmanager
def follow(console: Console, label: str, *, total: int = 0, show: bool = True,
           get_time: Callable[[], float] | None = None) -> Iterator[Feed]:
    """``with follow(console, "Upgrading") as feed: runner.run(argv, on_line=feed.handler(parser))``.

    The bar sits under the running row of the open apply list (live on a terminal); with no list open it is its own
    live display, on a terminal only. ``show=False`` (dry run) or no terminal: nothing is drawn — the log file has it.
    """
    global _standalone
    if not show or (_active is None and (not console.is_terminal or _standalone)):
        yield Feed(None, label, total)  # nothing drawn; a second live display is never opened
        return
    if _active is not None:
        if _active._live is None:
            yield Feed(None, label, total)
            return
        progress = build_step_progress(console, get_time)
        with _active.hosting(progress):  # a nested step (a repository step inside the apps install) takes the
            yield Feed(progress, label, total)  # place of the outer bar until it ends
        return
    progress = build_step_progress(console, get_time)
    _standalone = True
    try:
        with progress:
            yield Feed(progress, label, total)
    finally:
        _standalone = False


def build_progress(console: Console, *, transfer: bool = False) -> Progress:
    if console.width < WIDE:  # narrow terminal: name, bar, percent, count / bytes, elapsed, current step
        return Progress(
            TextColumn("{task.description}"),
            BarColumn(bar_width=20),
            TaskProgressColumn(),
            TransferSpeedColumn() if transfer else MofNCompleteColumn(),
            TimeElapsedColumn(),  # ticks during a long download: visibly alive
            TextColumn("{task.fields[where]}", style="dim"),
            console=console,
        )
    return Progress(
        TextColumn("{task.description}"),
        BarColumn(),
        TaskProgressColumn(),  # percent
        TransferSpeedColumn() if transfer else MofNCompleteColumn(),
        TextColumn("") if transfer else RateColumn(),
        TimeElapsedColumn(),
        TextColumn("ETA"),
        TimeRemainingColumn(),
        TextColumn("{task.fields[where]}", style="dim"),
        console=console,
    )


@contextmanager
def track(console: Console, description: str, total: float, *, transfer: bool = False,
          show: bool = True) -> Iterator[Tracker]:
    """``with track(console, "Installing", total=12) as t: t.advance(where="zsh")``; ``show=False`` (a dry run:
    nothing is installed, so nothing progresses) draws no bar. While an apply list is open (v4.3.2 K-3) the bar is
    drawn under the running module's row (``ApplyList.track``), never as a second live display."""
    if not show:
        yield Tracker(None, None)
        return
    if _active is not None:
        with _active.track(description, total, transfer=transfer) as tracker:
            yield tracker
        return
    progress = build_progress(console, transfer=transfer)
    with progress:
        task = progress.add_task(description, total=total, where="")
        yield Tracker(progress, task)


# ------------------------------------------------------------------ apply list (owner 2026-12-13, v4.3.2 K-3)
PENDING, RUNNING = "pending", "running"
MARK_STYLES = {COMPLETED: "green", FAILED: "bold red", "partial": "bold red", SKIPPED: "yellow"}
NOTE_STYLES = {FAILED: "red", "partial": "red"}  # done / skipped notes are dim
BAR_INDENT = 4  # the progress bar sits under the running row's title

_active: ApplyList | None = None  # the open list: ``track`` draws its bar there
_standalone = False  # a ``follow`` bar is open without a list (its own live display)


def row_line(mark: str, title: str, note: str, status: str) -> Text:
    """One finished row, ONE terminal line ("…" when too wide): ``✓ Applications — 1 installed``."""
    row = Text(f"{mark} ", style=MARK_STYLES.get(status, ""))
    row.append(title)
    if note:
        row.append(f" — {note}", style=NOTE_STYLES.get(status, "dim"))
    row.no_wrap = True
    row.overflow = "ellipsis"
    return row


class ApplyList:
    """The modules of one run while they apply: pending ``[ ]`` (dim), the running one (spinner + elapsed time, its
    progress bar under it — the hook for package-manager progress), done ``✓`` + note, failed ``✗`` + reason, skipped
    ``–`` + reason. ``live``: redrawn in place on a terminal (rich Live), the final list printed once at the end;
    otherwise (pipes, tests, ``LINOP_NUMBERED=1``) one line per module as it finishes, in order. Every finished row also
    goes to the log file. ``known``: results decided before applying (nothing to do, skipped at planning)."""

    def __init__(self, log: RunLog, rows: Sequence[tuple[str, str]], known: Mapping[str, ModuleResult] | None = None,
                 *, live: bool = False) -> None:
        global _active
        self.log = log
        self.console = log.console
        self.live = live
        self.titles = dict(rows)
        self.order = [mid for mid, _ in rows]
        self.state: dict[str, tuple[str, str]] = {mid: (PENDING, "") for mid in self.order}
        self._printed: set[str] = set()
        self._started: dict[str, float] = {}
        self._spinner = Spinner("dots", style="cyan")
        self._progress: Progress | None = None
        for mid, result in (known or {}).items():
            if mid in self.state:
                self._set(mid, result.status, known_note(result))
        self._live: Live | None = None
        if live:
            self._live = Live(console=self.console, get_renderable=self.renderable, auto_refresh=True,
                              refresh_per_second=8, transient=True)
            self._live.start()
        _active = self

    # ------------------------------------------------------------ the flow's calls (core.flow.ApplyRows)
    def start(self, module_id: str) -> None:
        self.state[module_id] = (RUNNING, "")
        self._started[module_id] = time.monotonic()
        self._flush(before=module_id)
        self._refresh()

    def finish(self, module_id: str, result: ModuleResult) -> None:
        self._set(module_id, result.status, result_note(result))
        self._flush()
        self._refresh()

    @contextmanager
    def paused(self) -> Iterator[None]:
        """The live list leaves the terminal while ``sudo`` asks for the password, then comes back."""
        if self._live is None or not self._live.is_started:
            yield
            return
        self._live.stop()
        try:
            yield
        finally:
            self._live.start()

    def close(self) -> None:
        global _active
        if _active is self:
            _active = None
        if self._live is not None:
            self._live.stop()  # transient: the moving list goes, the final one is printed once below
            self._live = None
            for mid in self.order:
                if self.state[mid][0] != PENDING:
                    print_line(self.console, self._row(mid))
            return
        self._flush(final=True)

    # ------------------------------------------------------------ progress hook (#5: package-manager progress)
    @contextmanager
    def track(self, description: str, total: float, *, transfer: bool = False) -> Iterator[Tracker]:
        """A progress bar under the running row (live only; without a terminal nothing progresses on screen)."""
        if self._live is None:
            yield Tracker(None, None)
            return
        progress = build_progress(self.console, transfer=transfer)
        task = progress.add_task(description, total=total, where="")
        with self.hosting(progress):
            yield Tracker(progress, task)

    @contextmanager
    def hosting(self, progress: Progress) -> Iterator[None]:
        """``progress`` is drawn under the running row while the block runs (``track``, ``follow``); a nested one
        hands the place back to the outer one when it ends."""
        previous, self._progress = self._progress, progress
        try:
            yield
        finally:
            self._progress = previous
            self._refresh()

    # ------------------------------------------------------------ drawing
    def renderable(self) -> RenderableType:
        rows: list[RenderableType] = []
        for mid in self.order:
            status, _ = self.state[mid]
            if status == PENDING:
                rows.append(Text(f"[ ] {self.titles[mid]}", style="dim", no_wrap=True, overflow="ellipsis"))
            elif status == RUNNING:
                rows.append(self._running(mid))
                if self._progress is not None:
                    rows.append(Padding(self._progress.get_renderable(), (0, 0, 0, BAR_INDENT)))
            else:
                rows.append(self._row(mid))
        return Group(*rows)

    def _running(self, mid: str) -> RenderableType:
        elapsed = int(time.monotonic() - self._started.get(mid, time.monotonic()))
        text = Text(self.titles[mid], style="bold", no_wrap=True, overflow="ellipsis")
        text.append(f"  {elapsed // 60}:{elapsed % 60:02d}", style="dim")
        self._spinner.update(text=text)
        return self._spinner

    def _row(self, mid: str) -> Text:
        status, note = self.state[mid]
        return row_line(MARKS.get(status, "?"), self.titles[mid], note, status)

    def _set(self, mid: str, status: str, note: str) -> None:
        self.state[mid] = (status, note)
        self.log.record("info", f"{MARKS.get(status, '?')} {row_text(self.titles.get(mid, mid), note)}",
                        module=mid, status=status)

    def _flush(self, *, before: str = "", final: bool = False) -> None:
        """Without a terminal: print every finished row not printed yet, in list order, up to the first row still
        pending / running (``before``: the module that starts now; ``final``: everything)."""
        if self.live:
            return
        for mid in self.order:
            status = self.state[mid][0]
            if mid == before or (status in (PENDING, RUNNING) and not final):
                return
            if status not in (PENDING, RUNNING) and mid not in self._printed:
                self._printed.add(mid)
                print_line(self.console, self._row(mid))

    def _refresh(self) -> None:
        if self._live is not None:
            self._live.refresh()
