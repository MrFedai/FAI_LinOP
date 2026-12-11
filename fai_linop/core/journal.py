"""JSON-lines journal (D6, REC-010): one object per step, always written except in dry run.

Entry fields: ts, run, module, action, kind, status, phase, and optionally before, after, backup,
reversible, message plus free extras. Each line is flushed and fsynced, so an interrupted run leaves a
readable journal (a truncated last line is ignored on read, any other damaged line is skipped with a warning).
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, TextIO

from fai_linop.core.log import Masker, utc_now
from fai_linop.core.state import private_dir, private_open

_LOG = logging.getLogger(__name__)  # readers have no RunLog; without handlers this prints to stderr


class Journal:
    def __init__(self, path: Path | None, *, run_id: str = "", dry_run: bool = False, masker: Masker | None = None):
        self.path = path
        self.run_id = run_id
        self.dry_run = dry_run
        self.masker = masker or Masker()
        self.entries: list[dict[str, Any]] = []  # in-memory copy (dry run keeps only this)
        self._fh: TextIO | None = None

    @property
    def writes_file(self) -> bool:
        return self.path is not None and not self.dry_run

    def record(
        self,
        module: str,
        action: str,
        status: str,
        *,
        kind: str = "",
        phase: str = "",
        **extra: Any,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "ts": utc_now(),
            "run": self.run_id,
            "module": module,
            "action": action,
            "kind": kind,
            "status": status,
            "phase": phase,
        }
        for key, value in extra.items():
            if value is not None:
                entry[key] = self.masker.mask_value(value)
        self.entries.append(entry)
        if self.writes_file:
            fh = self._open()
            fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return entry

    def _open(self) -> TextIO:
        if self._fh is None:
            assert self.path is not None
            private_dir(self.path.parent)  # the run folder: owner-only (v4.1.1 301)
            self._fh = open(self.path, "a", encoding="utf-8", opener=private_open)  # noqa: SIM115 - closed in close()
        return self._fh

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> Journal:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def read_journal(path: Path) -> list[dict[str, Any]]:
    """All readable entries; a damaged line is skipped, not fatal (OSError still propagates)."""
    return list(iter_journal(path))


def iter_journal(path: Path) -> Iterator[dict[str, Any]]:
    if not path.exists():
        return
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            if number == len(lines):  # interrupted while writing the last line
                return
            entry = None
        if isinstance(entry, dict):
            yield entry
        else:
            _LOG.warning("%s:%d: unreadable journal line skipped", path, number)
