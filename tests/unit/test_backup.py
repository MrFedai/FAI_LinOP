"""Per-file backup (REC-011, D10): sha256, permissions, first copy kept, sudo path, dry run."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat

import pytest

from fai_linop.core.backup import BackupStore, sha256_file
from fai_linop.core.errors import BackupError
from fai_linop.core.runner import FakeRunner, Result


def make_file(path, content=b"color-scheme='prefer-dark'\n", mode=0o640):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.chmod(path, mode)
    return path


def test_backup_verifies_sha256_and_keeps_permissions(tmp_path):
    original = make_file(tmp_path / "home" / ".zshrc", mode=0o640)
    store = BackupStore(tmp_path / "backup", FakeRunner())
    rec = store.backup(original)
    copy = tmp_path / "backup" / str(original).lstrip("/")
    assert rec.copy == str(copy) and copy.read_bytes() == original.read_bytes()
    assert rec.sha256 == hashlib.sha256(original.read_bytes()).hexdigest() == sha256_file(copy)
    assert rec.mode == 0o640 and stat.S_IMODE(copy.stat().st_mode) == 0o600  # v4.1.1 301: mode in the record
    assert rec.uid == original.stat().st_uid and rec.ts
    assert store.verify(rec)


def test_first_backup_is_never_overwritten(tmp_path):
    original = make_file(tmp_path / "f.conf", b"v1\n")
    store = BackupStore(tmp_path / "backup", FakeRunner())
    first = store.backup(original)
    original.write_bytes(b"v2\n")
    second = store.backup(original)
    assert second == first and open(first.copy, "rb").read() == b"v1\n"
    # survives a new store on the same run directory (manifest)
    again = BackupStore(tmp_path / "backup", FakeRunner()).backup(original)
    assert again.sha256 == first.sha256


def test_corrupted_backup_fails_verification(tmp_path):
    original = make_file(tmp_path / "f.conf")
    store = BackupStore(tmp_path / "backup", FakeRunner())
    rec = store.backup(original)
    with open(rec.copy, "ab") as fh:
        fh.write(b"tampered")
    assert not store.verify(rec)
    with pytest.raises(BackupError):
        store.restore(rec)


def test_restore_puts_bytes_and_mode_back(tmp_path):
    original = make_file(tmp_path / "f.conf", b"orig\n", mode=0o600)
    store = BackupStore(tmp_path / "backup", FakeRunner())
    rec = store.backup(original)
    original.write_bytes(b"changed\n")
    os.chmod(original, 0o644)
    store.restore(rec)
    assert original.read_bytes() == b"orig\n" and stat.S_IMODE(original.stat().st_mode) == 0o600


def test_dry_run_writes_nothing(tmp_path):
    original = make_file(tmp_path / "f.conf")
    store = BackupStore(tmp_path / "backup", FakeRunner(dry_run=True), dry_run=True)
    rec = store.backup(original)
    assert rec.dry_run and rec.sha256 == sha256_file(original)
    assert not (tmp_path / "backup").exists()


def test_missing_file_is_an_error(tmp_path):
    with pytest.raises(BackupError):
        BackupStore(tmp_path / "b", FakeRunner()).backup(tmp_path / "nope")


def test_unreadable_root_file_is_copied_with_sudo(tmp_path, monkeypatch):
    original = make_file(tmp_path / "etc" / "sysctl.conf", b"vm.swappiness=10\n", mode=0o600)
    digest = sha256_file(original)
    real_access = os.access
    monkeypatch.setattr(os, "access", lambda p, m: False if str(p) == str(original) else real_access(p, m))

    def fake_cp(argv):
        shutil.copyfile(argv[-2], argv[-1])
        return Result(argv, 0)

    runner = (
        FakeRunner()
        .on(["stat", "-c", "%a %u %g", str(original)], stdout="644 0 0\n")
        .on(["sha256sum", str(original)], stdout=f"{digest}  {original}\n")
        .on(["cp"], prefix=True, respond=fake_cp)
    )
    store = BackupStore(tmp_path / "backup", runner)
    rec = store.backup(original)
    assert rec.sudo and rec.mode == 0o644 and rec.uid == 0 and rec.sha256 == digest
    assert all(c.sudo for c in runner.calls)
    assert [c.argv[2] for c in runner.calls] == ["stat", "sha256sum", "cp", "chown", "chmod"]
    assert store.verify(rec)
