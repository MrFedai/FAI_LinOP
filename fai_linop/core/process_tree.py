"""The processes a command started, read from ``/proc`` (v4.5.0, V3): what a timeout has to stop.

A child that detached itself (double fork: its parent is gone) is no longer found below the command. A process is
known by its pid AND its start time, so a pid the kernel gave to another program is never signalled.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROC = Path("/proc")
ZOMBIE = ("Z", "X")  # ended, only its exit code is still waiting to be read


@dataclass(frozen=True)
class Process:
    pid: int
    started: str  # clock ticks since boot


def _stat(pid: int) -> tuple[str, int, str] | None:
    """(state, parent pid, start time); None when there is no such process."""
    try:
        text = (PROC / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
        fields = text.rsplit(")", 1)[1].split()  # the name in "( … )" may hold spaces and brackets
        return fields[0], int(fields[1]), fields[19]
    except (OSError, IndexError, ValueError):
        return None


def tree(pid: int) -> list[Process]:
    """``pid`` and every process below it, parents first; zombies left out."""
    stats: dict[int, tuple[str, int, str]] = {}
    children: dict[int, list[int]] = {}
    try:
        pids = [int(name) for name in os.listdir(PROC) if name.isdigit()]
    except OSError:
        pids = []
    for each in pids:
        stat = _stat(each)
        if stat is not None:
            stats[each] = stat
            children.setdefault(stat[1], []).append(each)
    found: list[Process] = []
    waiting = [pid]
    while waiting:
        each = waiting.pop(0)
        if each in stats and stats[each][0] not in ZOMBIE:
            found.append(Process(each, stats[each][2]))
        waiting += children.get(each, [])
    return found


def alive(process: Process) -> bool:
    stat = _stat(process.pid)
    return stat is not None and stat[0] not in ZOMBIE and stat[2] == process.started
