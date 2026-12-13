"""The one progress display (SYS-028): percent, where (step / file), rate and ETA for long steps."""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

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
        self._progress = progress
        try:
            yield Tracker(progress, task)
        finally:
            self._progress = None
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
