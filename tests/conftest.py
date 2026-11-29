"""Shared fixtures. Unit tests never change the real system: FakeRunner, tmp_path, XDG paths redirected."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from rich.console import Console

from fai_linop.core.backup import BackupStore
from fai_linop.core.journal import Journal
from fai_linop.core.log import RunLog
from fai_linop.core.module import Context
from fai_linop.core.profile import Profile
from fai_linop.core.runner import FakeRunner
from fai_linop.core.state import Paths

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own HOME / XDG dirs: nothing is written to the real home."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))
    monkeypatch.delenv("LINOP_REAL_RUN", raising=False)
    return home


@pytest.fixture(autouse=True)
def isolated_system_root(tmp_path, monkeypatch):
    """`linop` detection reads an empty fake root by default, never this machine's /etc, /proc or /sys.
    Tests that need a system build a tree under tmp_path (see tests/unit/sysroot.py)."""
    root = tmp_path / "empty-root"
    root.mkdir()
    monkeypatch.setattr("fai_linop.cli.SYSTEM_ROOT", root)
    return root


@pytest.fixture
def console():
    return Console(file=io.StringIO(), force_terminal=False, width=200, highlight=False)


@pytest.fixture
def paths(isolated_home):
    return Paths.from_env()


@pytest.fixture
def make_ctx(tmp_path, console, paths):
    def factory(*, dry_run=False, profile_text="", runner=None, journal_file=True):
        log = RunLog(console, paths.log_file("test-run"), run_id="test-run")
        runner = runner or FakeRunner(programs={"sudo": "/usr/bin/sudo"})
        runner.dry_run, runner.log = dry_run, log
        profile_path = paths.default_profile
        if profile_text:
            profile_path.parent.mkdir(parents=True, exist_ok=True)
            profile_path.write_text(profile_text, encoding="utf-8")
        return Context(
            runner=runner,
            profile=Profile.load(profile_path),
            journal=Journal(paths.journal_file("test-run") if journal_file else None, run_id="test-run",
                            dry_run=dry_run),
            log=log,
            paths=paths,
            backup=BackupStore(paths.backup_dir("test-run"), runner, dry_run=dry_run),
            dry_run=dry_run,
        )

    return factory
