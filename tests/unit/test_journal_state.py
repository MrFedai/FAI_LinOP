"""Journal (REC-010) and run state / paths / lock (D6, D29)."""

from __future__ import annotations

from datetime import datetime

import pytest

from fai_linop.core.journal import Journal, read_journal
from fai_linop.core.state import AlreadyRunning, Paths, RunLock, RunState, new_run_id


def test_journal_write_read_roundtrip(tmp_path):
    path = tmp_path / "runs" / "r1" / "journal.jsonl"
    with Journal(path, run_id="r1") as j:
        j.record("", "run", "started", phase="start", modules=["a", "b", "c"])
        j.record("a", "module", "started", phase="apply")
        j.record("a", "write-zshrc", "completed", kind="file", phase="apply", backup="/b/.zshrc", reversible=True)
        j.record("a", "module", "completed", phase="verify")
        j.record("b", "module", "failed", phase="apply", message="exit code 1")
    entries = read_journal(path)
    assert len(entries) == 5
    assert entries[2]["kind"] == "file" and entries[2]["backup"] == "/b/.zshrc"
    assert all(e["run"] == "r1" and e["ts"] for e in entries)
    state = RunState.from_entries(entries)
    assert state.planned == ["a", "b", "c"]
    assert state.completed == ["a"] and state.failed == ["b"] and state.pending == ["c"]
    assert state.phase == {"a": "verify", "b": "apply"}
    assert not state.finished


def test_dry_run_journal_writes_nothing(tmp_path):
    path = tmp_path / "journal.jsonl"
    j = Journal(path, dry_run=True)
    j.record("a", "module", "started")
    assert not path.exists() and len(j.entries) == 1


def test_truncated_last_line_is_tolerated(tmp_path):
    path = tmp_path / "journal.jsonl"
    with Journal(path) as j:
        j.record("a", "module", "completed")
    with path.open("a") as fh:
        fh.write('{"module": "b", "act')  # interrupted mid-write
    assert [e["module"] for e in read_journal(path)] == ["a"]


@pytest.mark.parametrize("bad", [b"GARBAGE", b"\xff\xfe", b"[1, 2]"])
def test_damaged_middle_line_is_skipped_with_a_warning(tmp_path, caplog, bad):
    path = tmp_path / "journal.jsonl"
    path.write_bytes(b'{"module": "a"}\n' + bad + b'\n{"module": "b"}\n')
    assert [e["module"] for e in read_journal(path)] == ["a", "b"]
    assert f"{path}:2: unreadable journal line skipped" in caplog.text


def test_secrets_masked_in_journal(tmp_path):
    path = tmp_path / "j.jsonl"
    j = Journal(path)
    j.masker.add("pa55word")
    j.record("a", "x", "completed", message="used pa55word")
    j.close()
    assert "pa55word" not in path.read_text()


def test_state_retry_moves_module_between_buckets():
    entries = [
        {"action": "run", "status": "started", "modules": ["a"]},
        {"module": "a", "action": "module", "status": "failed", "phase": "apply"},
        {"module": "a", "action": "module", "status": "completed", "phase": "verify"},
        {"action": "run", "status": "completed"},
    ]
    state = RunState.from_entries(entries)
    assert state.completed == ["a"] and state.failed == [] and state.pending == [] and state.finished


def test_paths_follow_xdg_and_d29(isolated_home):
    paths = Paths.from_env()
    assert paths.config_dir == isolated_home / ".config" / "linop"
    assert paths.state_dir == isolated_home / ".local" / "state" / "linop"
    assert paths.default_profile.name == "profile.toml"
    assert paths.journal_file("r").parts[-3:] == ("runs", "r", "journal.jsonl")
    assert paths.log_file("r") == paths.state_dir / "logs" / "r.jsonl"


def test_paths_default_without_xdg():
    paths = Paths.from_env({"HOME": "/home/u"})
    assert str(paths.config_dir) == "/home/u/.config/linop"
    assert str(paths.state_dir) == "/home/u/.local/state/linop"


def test_run_id_is_timestamped_and_unique():
    rid = new_run_id(datetime(2026, 11, 29, 14, 30, 5))
    assert rid.startswith("20261129-143005-")
    assert new_run_id() != new_run_id()


def test_run_lock_is_exclusive(tmp_path):
    lock_path = tmp_path / "linop.lock"
    with RunLock(lock_path):
        with pytest.raises(AlreadyRunning):
            RunLock(lock_path).acquire()
    with RunLock(lock_path):  # released: can be taken again
        pass
