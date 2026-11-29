"""Dotfile differences (D10, CFG-003): one ``FileChange`` per file, with the unified diff that is always shown."""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path

CREATE, UPDATE, SAME = "create", "update", "same"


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
        if self.status == CREATE:
            return f"{self.name}: create {self.target} ({len(self.new.splitlines())} lines)"
        if self.status == SAME:
            return f"{self.name}: {self.target} is up to date"
        changed = sum(1 for line in self.diff.splitlines()
                      if line[:1] in "+-" and not line.startswith(("+++", "---")))
        return f"{self.name}: update {self.target} ({changed} changed lines, backup first)"
