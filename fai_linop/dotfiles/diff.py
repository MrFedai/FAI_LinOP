"""Dotfile differences (D10, CFG-003): one ``FileChange`` per file, with its unified diff.

Shown short by default (v4.3.2 K-1): ONE line per file (``~/.zshrc: +3 −7 lines``); the full diff with ``-v`` and
always in the log file.
"""

from __future__ import annotations

import difflib
import os
from dataclasses import dataclass
from pathlib import Path

CREATE, UPDATE, SAME = "create", "update", "same"
MINUS = "−"  # U+2212: "+3 −7 lines" reads as a count, not as a diff line


def diff_stat(diff: str) -> tuple[int, int]:
    """(added, removed) lines of a unified diff; the ``+++`` / ``---`` headers are not counted."""
    added = removed = 0
    for line in diff.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def stat_text(diff: str) -> str:
    """``+3 −7 lines`` · ``1 line changed`` (as many added as removed) · ``+4 lines`` · ``no line changes``."""
    added, removed = diff_stat(diff)
    if added == removed:
        return f"{added} line{'s' if added != 1 else ''} changed" if added else "no line changes"
    parts = ([f"+{added}"] if added else []) + ([f"{MINUS}{removed}"] if removed else [])
    return f"{' '.join(parts)} line{'s' if max(added, removed) != 1 else ''}"


def home_path(path: str | Path) -> str:
    """``/home/u/.zshrc`` -> ``~/.zshrc``; any other path as it is."""
    text, home = str(path), os.path.expanduser("~")
    return "~" + text[len(home):] if text == home or text.startswith(home + os.sep) else text


def unified(old: bytes, new: bytes, old_label: str, new_label: str) -> str:
    """Unified diff of two byte strings, shown as UTF-8 (undecodable bytes replaced for display only)."""
    def lines(data: bytes) -> list[str]:
        return data.decode("utf-8", "replace").splitlines(True)

    out: list[str] = []
    for line in difflib.unified_diff(lines(old), lines(new), old_label, new_label):
        out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out)


def read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


@dataclass(frozen=True)
class FileChange:
    """What writing ``new`` to ``target`` would change. ``old`` is None when the target does not exist."""

    name: str
    target: Path
    new: bytes
    old: bytes | None
    old_label: str
    new_label: str

    @property
    def status(self) -> str:
        if self.old is None:
            return CREATE
        return SAME if self.old == self.new else UPDATE

    @property
    def diff(self) -> str:
        if self.status == SAME:
            return ""
        return unified(self.old or b"", self.new, self.old_label if self.old is not None else "/dev/null",
                       self.new_label)

    @property
    def summary(self) -> str:
        """The one line per file (v4.3.2 K-1): ``zshrc: update ~/.zshrc, +3 −7 lines (backup first)``."""
        target = home_path(self.target)
        if self.status == CREATE:
            return f"{self.name}: create {target} ({len(self.new.splitlines())} lines)"
        if self.status == SAME:
            return f"{self.name}: {target} is up to date"
        return f"{self.name}: update {target}, {stat_text(self.diff)} (backup first)"
