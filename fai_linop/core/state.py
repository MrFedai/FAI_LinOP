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
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = self.path.open("a+", encoding="utf-8")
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
STARTED, COMPLETED, FAILED, SKIPPED, PENDING = "started", "completed", "failed", "skipped", "pending"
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
