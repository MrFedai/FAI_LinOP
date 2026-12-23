"""Paths (D29), run ids, the run lock and the run state derived from the journal (D6).

The journal (``core/journal.py``) is the single record of what happened; ``RunState`` replays it into
completed / failed / skipped / pending modules and the last phase of each, which drives the final report
and, from M10, resume.
"""

from __future__ import annotations

import fcntl
import os
import secrets
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from fai_linop.core.errors import LinopError

APP = "linop"
PRIVATE_DIR = 0o700  # FAI_LinOP's own directories: journals, logs and backups are the user's alone (v4.1.1 301)
PRIVATE_FILE = 0o600


def private_dir(path: Path, *, narrow: bool = True) -> Path:
    """Create ``path`` owner-only: every missing component is made 0700 (XDG base dir rule).

    ``narrow`` also brings an existing ``path`` down to 0700; it is False only for a directory the user may have
    chosen themselves (``--profile`` somewhere else), which FAI_LinOP creates but never re-permissions.
    """
    missing: list[Path] = []
    probe = path
    while not probe.exists() and probe != probe.parent:
        missing.append(probe)
        probe = probe.parent
    for directory in reversed(missing):
        directory.mkdir(mode=PRIVATE_DIR, exist_ok=True)
        os.chmod(directory, PRIVATE_DIR)  # mkdir's mode goes through the umask
    if narrow and not missing and path.is_dir() and (path.stat().st_mode & 0o777) != PRIVATE_DIR:
        os.chmod(path, PRIVATE_DIR)
    return path


def private_open(path: str, flags: int) -> int:
    """``opener`` for ``open()``: a new file is created 0600, never readable by other users for a moment."""
    return os.open(path, flags, PRIVATE_FILE)


@dataclass(frozen=True)
class Paths:
    """Everything FAI_LinOP owns on the machine uses `linop` (D29)."""

    config_dir: Path  # ~/.config/linop
    state_dir: Path  # ~/.local/state/linop

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Paths:
        env = os.environ if env is None else env
        home = Path(env.get("HOME") or Path.home())
        config = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
        state = Path(env.get("XDG_STATE_HOME") or home / ".local" / "state")
        return cls(config / APP, state / APP)

    @property
    def default_profile(self) -> Path:
        return self.config_dir / "profile.toml"

    @property
    def runs_dir(self) -> Path:
        return self.state_dir / "runs"

    @property
    def logs_dir(self) -> Path:
        return self.state_dir / "logs"

    @property
    def reports_dir(self) -> Path:
        return self.state_dir / "reports"  # `linop check --report`

    @property
    def lock_file(self) -> Path:
        return self.state_dir / "linop.lock"

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def journal_file(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "journal.jsonl"

    def backup_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "backup"

    def log_file(self, run_id: str) -> Path:
        return self.logs_dir / f"{run_id}.jsonl"

    def secure(self) -> list[Path]:
        """Narrow FAI_LinOP's own directories that already exist to 0700; returns the ones that were changed.

        Only ``~/.config/linop`` and ``~/.local/state/linop`` with its runs, run folders, backups and logs
        (earlier versions created them 0755 through the umask). Nothing is created here.
        """
        dirs = [self.config_dir, self.state_dir, self.runs_dir, self.logs_dir, self.reports_dir]
        if self.runs_dir.is_dir():
            for run in sorted(self.runs_dir.iterdir()):
                if run.is_dir() and not run.is_symlink():
                    dirs += [run, run / "backup"]
        changed: list[Path] = []
        for directory in dirs:
            if directory.is_dir() and not directory.is_symlink() and (directory.stat().st_mode & 0o777) != PRIVATE_DIR:
                os.chmod(directory, PRIVATE_DIR)
                changed.append(directory)
        return changed


def new_run_id(now: datetime | None = None) -> str:
    """Sortable, timestamped and unique: ``20261129-143005-a1b2``."""
    now = now or datetime.now()
    return f"{now:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


class AlreadyRunning(LinopError):
    """Another FAI_LinOP run holds the lock."""


class RunLock:
    """Exclusive lock for mutating runs (one apply at a time). Released on exit; stale locks free themselves."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh: TextIO | None = None

    def acquire(self) -> None:
        private_dir(self.path.parent)
        fh = open(self.path, "a+", encoding="utf-8", opener=private_open)  # noqa: SIM115 - held until release()
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.close()
            raise AlreadyRunning(f"another FAI_LinOP run is active (lock: {self.path})") from None
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()}\n")
        fh.flush()
        self._fh = fh

    def release(self) -> None:
        if self._fh is not None:
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None

    def __enter__(self) -> RunLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


# Journal statuses used by the flows
STARTED, COMPLETED, FAILED, SKIPPED = "started", "completed", "failed", "skipped"
MODULE = "module"  # journal `action` value of module-level entries
RUN = "run"  # journal `action` value of run-level entries


@dataclass
class RunState:
    """Module states replayed from journal entries."""

    planned: list[str] = field(default_factory=list)
    completed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    phase: dict[str, str] = field(default_factory=dict)  # module -> last phase seen
    finished: bool = False

    @property
    def pending(self) -> list[str]:
        done = set(self.completed) | set(self.failed) | set(self.skipped)
        return [m for m in self.planned if m not in done]

    @classmethod
    def from_entries(cls, entries: Iterable[Mapping[str, Any]]) -> RunState:
        state = cls()
        for e in entries:
            module, action, status = e.get("module"), e.get("action"), e.get("status")
            if action == RUN:
                if status == STARTED:
                    state.planned = list(e.get("modules", []))
                elif status in (COMPLETED, FAILED):
                    state.finished = True
                continue
            if module and e.get("phase"):
                state.phase[module] = e["phase"]
            if action != MODULE or not module:
                continue
            for bucket in (state.completed, state.failed, state.skipped):
                if module in bucket:
                    bucket.remove(module)
            if status == COMPLETED:
                state.completed.append(module)
            elif status == FAILED:
                state.failed.append(module)
            elif status == SKIPPED:
                state.skipped.append(module)
            if module not in state.planned:
                state.planned.append(module)
        return state
