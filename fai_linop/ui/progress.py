"""The one progress display (SYS-028): percent, where (step / file), rate and ETA for long steps."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from rich.console import Console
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
from rich.text import Text


class RateColumn(ProgressColumn):
    """Items per second (rich only ships a byte-rate column)."""

    def render(self, task: Task) -> Text:
        speed = task.finished_speed or task.speed
        return Text(f"{speed:.1f}/s" if speed else "  -/s", style="progress.data.speed")


@dataclass
class Tracker:
    progress: Progress
    task: TaskID

    def advance(self, amount: float = 1, *, where: str | None = None) -> None:
        """Advance; ``where`` names the current step / file / package shown next to the bar."""
        if where is not None:
            self.progress.update(self.task, where=where)
        self.progress.advance(self.task, amount)

    @property
    def completed(self) -> float:
        return self.progress.tasks[0].completed


def build_progress(console: Console, *, transfer: bool = False) -> Progress:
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
def track(console: Console, description: str, total: float, *, transfer: bool = False) -> Iterator[Tracker]:
    """``with track(console, "Installing", total=12) as t: t.advance(where="zsh")``."""
    progress = build_progress(console, transfer=transfer)
    with progress:
        task = progress.add_task(description, total=total, where="")
        yield Tracker(progress, task)
