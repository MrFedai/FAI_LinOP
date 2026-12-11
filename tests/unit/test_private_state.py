"""v4.1.1 301: content for root never passes through a file the user can change; FAI_LinOP's own state is 0700.

FakeRunner + tmp_path only: no real sudo, nothing outside tmp_path is touched.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from fai_linop.core.backup import BackupStore
from fai_linop.core.journal import Journal
from fai_linop.core.log import RunLog
from fai_linop.core.profile import Profile
from fai_linop.core.runner import FakeRunner
from fai_linop.core.state import Paths, RunLock, private_dir
from fai_linop.package.base import write_root_file
from fai_linop.security.base import write_file


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def root_writes(runner: FakeRunner):
    return [c for c in runner.calls if c.sudo and "install" in c.argv]


# ===================================================================== root files: stdin, no staging
def test_write_root_file_sends_the_content_on_stdin(make_ctx, tmp_path):
    ctx = make_ctx()
    target = tmp_path / "pacman.conf"
    target.write_text("old\n")
    assert write_root_file(ctx, target, "new\n", "0644")
    (call,) = root_writes(ctx.runner)
    assert call.argv == ("sudo", "--", "install", "-m", "0644", "/dev/stdin", str(target))
    assert call.input == "new\n" and call.executed
    assert not any("staging" in arg for c in ctx.runner.calls for arg in c.argv)
    assert not any(p.name == "staging" for p in ctx.paths.state_dir.rglob("*"))
    assert ctx.backup.get(target) is not None  # the previous content is still backed up first


def test_write_root_file_dry_run_writes_nothing(make_ctx, tmp_path):
    ctx = make_ctx(dry_run=True)
    target = tmp_path / "pacman.conf"
    target.write_text("old\n")
    assert write_root_file(ctx, target, "new\n")
    assert ctx.runner.executed_mutating == [] and target.read_text() == "old\n"
    assert [c.input for c in root_writes(ctx.runner)] == ["new\n"]  # recorded as "would run", not run
    assert not ctx.paths.runs_dir.exists()  # no backup copy, no journal, no staging file


def test_security_write_file_sends_the_content_on_stdin(make_ctx, tmp_path):
    ctx = make_ctx()
    target = tmp_path / "etc" / "sysctl.d" / "99-linop-security.conf"
    out = write_file(ctx, target, "kernel.dmesg_restrict = 1\n", "0600")
    assert out.ok and out.extra["created"] is True
    (call,) = root_writes(ctx.runner)
    assert call.argv == ("sudo", "--", "install", "-D", "-m", "0600", "/dev/stdin", str(target))
    assert call.input == "kernel.dmesg_restrict = 1\n"
    assert not any("staging" in arg for c in ctx.runner.calls for arg in c.argv)


def test_security_write_file_dry_run_writes_nothing(make_ctx, tmp_path):
    ctx = make_ctx(dry_run=True)
    target = tmp_path / "etc" / "x.conf"
    assert write_file(ctx, target, "x\n").ok
    assert ctx.runner.executed_mutating == [] and not target.exists()
    assert not (ctx.paths.run_dir("test-run") / "staging").exists()


# ===================================================================== state directories: 0700
def test_private_dir_creates_every_missing_component_0700_and_narrows(tmp_path):
    old = os.umask(0o022)
    try:
        deep = private_dir(tmp_path / "a" / "b" / "c")
    finally:
        os.umask(old)
    assert [mode(tmp_path / "a"), mode(tmp_path / "a" / "b"), mode(deep)] == [0o700] * 3
    wide = tmp_path / "wide"
    wide.mkdir(mode=0o755)
    os.chmod(wide, 0o755)
    private_dir(wide)
    assert mode(wide) == 0o700
    chosen = tmp_path / "chosen"
    chosen.mkdir()
    os.chmod(chosen, 0o755)
    private_dir(chosen, narrow=False)  # a folder the user chose keeps its mode
    assert mode(chosen) == 0o755


def test_paths_secure_narrows_existing_0755_dirs(tmp_path):
    paths = Paths.from_env({"HOME": str(tmp_path)})
    backup = paths.backup_dir("20261201-000000-abcd")
    for d in (paths.config_dir, paths.logs_dir, backup):
        d.mkdir(parents=True, exist_ok=True)
    for d in (paths.config_dir, paths.state_dir, paths.runs_dir, paths.logs_dir, backup.parent, backup):
        os.chmod(d, 0o755)
    changed = paths.secure()
    for d in (paths.config_dir, paths.state_dir, paths.runs_dir, paths.logs_dir, backup.parent, backup):
        assert mode(d) == 0o700, d
    assert len(changed) == 6 and paths.secure() == []  # idempotent
    os.chmod(tmp_path / ".local", 0o755)  # parents of FAI_LinOP's own dirs are not touched
    paths.secure()
    assert mode(tmp_path / ".local") == 0o755


def test_journal_log_lock_and_profile_dirs_are_private(tmp_path):
    paths = Paths.from_env({"HOME": str(tmp_path)})
    run_id = "20261201-000000-abcd"
    old = os.umask(0o022)
    try:
        log = RunLog(path=paths.log_file(run_id))
        journal = Journal(paths.journal_file(run_id), run_id=run_id)
        journal.record("m", "a", "completed")
        with RunLock(paths.lock_file):
            pass
        profile = Profile(paths.default_profile)
        profile.set("modules", "system.base", True)
        profile.save()
    finally:
        os.umask(old)
    journal.close()
    log.close()
    for d in (paths.state_dir, paths.runs_dir, paths.run_dir(run_id), paths.logs_dir, paths.config_dir):
        assert mode(d) == 0o700, d
    assert mode(paths.journal_file(run_id)) == 0o600 and mode(paths.log_file(run_id)) == 0o600
    assert mode(paths.lock_file) == 0o600


def test_backup_copy_is_0600_in_a_0700_dir(tmp_path):
    original = tmp_path / "user" / ".zshrc"
    original.parent.mkdir()
    original.write_bytes(b"export X=1\n")
    os.chmod(original, 0o644)
    root = tmp_path / "state" / "backup"
    old = os.umask(0o022)
    try:
        store = BackupStore(root, FakeRunner())
        rec = store.backup(original)
    finally:
        os.umask(old)
    copy = Path(rec.copy)
    assert mode(copy) == 0o600 and rec.mode == 0o644 and store.verify(rec)
    assert copy.stat().st_mtime_ns == original.stat().st_mtime_ns
    assert mode(root) == 0o700 and all(mode(p) == 0o700 for p in copy.parents if root in (p, *p.parents))
    assert mode(root / "manifest.jsonl") == 0o600


def test_backup_copy_replaces_a_leftover_without_following_it(tmp_path):
    original = tmp_path / "f.conf"
    original.write_bytes(b"real\n")
    store = BackupStore(tmp_path / "backup", FakeRunner())
    leftover = store.copy_path(original)
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(b"stale\n")  # an interrupted run, not in the manifest
    rec = store.backup(original)
    assert Path(rec.copy).read_bytes() == b"real\n" and mode(Path(rec.copy)) == 0o600
