"""Streamed command output (v4.3.2 K-4): ``run(..., on_line=…)`` hands every output line to a callback as it comes."""

from __future__ import annotations

import io
import os
import signal
import sys
import time

import pytest
from rich.console import Console

from fai_linop.core import runner as runner_module
from fai_linop.core.log import RunLog, read_log
from fai_linop.core.process_tree import Process, alive, tree
from fai_linop.core.runner import TIMEOUT_RC, FakeRunner, RealRunner, output_lines

LINES = "import sys, time\nfor i in range(3):\n    print(f'line {i}', flush=True)\n    time.sleep(0.05)\n"


def test_real_runner_streams_lines_in_order_and_keeps_the_full_output():
    seen: list[str] = []
    res = RealRunner().run([sys.executable, "-c", LINES + "sys.exit(3)"], on_line=seen.append)
    assert seen == ["line 0", "line 1", "line 2"]
    assert res.returncode == 3 and not res.timed_out
    assert res.stdout == "line 0\nline 1\nline 2\n"


def test_lines_arrive_while_the_command_runs():
    stamps: list[float] = []
    script = "import time\nprint('first', flush=True)\ntime.sleep(0.6)\nprint('last', flush=True)\n"
    start = time.monotonic()
    res = RealRunner().run([sys.executable, "-c", script], on_line=lambda _line: stamps.append(time.monotonic()))
    assert res.ok and len(stamps) == 2
    assert stamps[0] - start < stamps[1] - start - 0.4  # the first line came before the command ended


def test_stderr_lines_and_carriage_returns_reach_the_callback():
    seen: list[str] = []
    script = ("import sys\nsys.stderr.write('Receiving objects:  10%\\rReceiving objects: 100%\\n')\n"
              "sys.stderr.flush()\nprint('done')\n")
    res = RealRunner().run([sys.executable, "-c", script], on_line=seen.append)
    assert "Receiving objects:  10%" in seen and "Receiving objects: 100%" in seen and "done" in seen
    assert res.stderr == "Receiving objects:  10%\rReceiving objects: 100%\n"  # the Result keeps the raw text


def test_streamed_timeout_kills_the_process():
    seen: list[str] = []
    script = "import time\nprint('started', flush=True)\ntime.sleep(30)\n"
    start = time.monotonic()
    res = RealRunner().run([sys.executable, "-c", script], timeout=0.5, mutating=False, on_line=seen.append)
    assert res.timed_out and res.returncode == TIMEOUT_RC
    assert time.monotonic() - start < 10 and seen == ["started"]
    assert "started" in res.stdout


def test_streamed_input_and_missing_program():
    seen: list[str] = []
    res = RealRunner().run([sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"], input="abc",
                           on_line=seen.append)
    assert res.ok and seen == ["ABC"]
    assert RealRunner().run(["linop-no-such-program-xyz"], on_line=seen.append).returncode == 127


def test_a_broken_display_never_stops_the_command():
    def boom(_line: str) -> None:
        raise RuntimeError("display gone")

    res = RealRunner().run([sys.executable, "-c", LINES], on_line=boom)
    assert res.ok and res.stdout.count("line") == 3


def test_streamed_output_goes_whole_to_the_log_file_masked(tmp_path):
    log = RunLog(Console(file=io.StringIO()), tmp_path / "log.jsonl", run_id="r1")
    log.masker.add("s3cr3t-value")
    runner = RealRunner(log=log)
    runner.run([sys.executable, "-c", "print('a'); print('token s3cr3t-value'); print('z')"], on_line=lambda _l: None)
    log.close()
    event = read_log(tmp_path / "log.jsonl")[-1]
    assert event["stdout"].splitlines() == ["a", "token ****", "z"]
    assert "s3cr3t-value" not in (tmp_path / "log.jsonl").read_text()


def test_dry_run_runs_nothing_and_calls_no_callback(tmp_path):
    seen: list[str] = []
    target = tmp_path / "created"
    for runner in (RealRunner(dry_run=True), FakeRunner(dry_run=True).on(["apt-get"], prefix=True, stdout="x\ny")):
        res = runner.run([sys.executable, "-c", f"open({str(target)!r}, 'w')"] if isinstance(runner, RealRunner)
                         else ["apt-get", "upgrade"], sudo=True, on_line=seen.append)
        assert res.dry_run and runner.executed_mutating == []
    assert seen == [] and not target.exists()


def test_executed_mutating_is_the_same_with_and_without_streaming():
    plain, streamed = FakeRunner(), FakeRunner()
    plain.run(["pacman", "-Syu"], sudo=True)
    streamed.run(["pacman", "-Syu"], sudo=True, on_line=lambda _l: None)
    assert plain.executed_mutating == streamed.executed_mutating


def test_fake_runner_hands_its_recorded_lines_to_the_callback_in_order():
    seen: list[str] = []
    runner = FakeRunner().on(["apt-get", "upgrade"], stdout="one\r\ntwo\n\nthree", stderr="warn\n", returncode=2)
    res = runner.run(["apt-get", "upgrade"], sudo=True, on_line=seen.append)
    assert seen == ["one", "two", "three", "warn"] and res.returncode == 2
    assert res.stdout == "one\r\ntwo\n\nthree"


def test_output_lines_splits_on_carriage_returns():
    assert output_lines("a\rb\r\nc\n\n  \nd") == ["a", "b", "c", "d"]


# ------------------------------------------------------------------ v4.5.0 V3: the timeout stops the whole tree
BOTH = pytest.mark.parametrize("stream", [{}, {"on_line": lambda _line: None}], ids=["run", "stream"])


def running(pid: int) -> bool:
    return any(p.pid == pid for p in tree(pid))


def shell(script: str, stream, **kw):
    """Run a harmless shell script that prints the pids it starts; (result, pids)."""
    res = RealRunner(**kw).run(["sh", "-c", script], timeout=0.5, mutating=False, **stream)
    return res, [int(word) for word in res.stdout.split()]


@BOTH
def test_timeout_stops_children_and_grandchildren(stream):
    start = time.monotonic()
    res, pids = shell("sleep 60 & echo $!; sh -c 'sleep 60 & echo $!; wait' & echo $!; wait", stream)
    assert res.timed_out and res.returncode == TIMEOUT_RC and len(pids) == 3
    assert [p for p in pids if running(p)] == []
    assert time.monotonic() - start < 4  # TERM was enough: nobody waited for KILL


@BOTH
def test_a_child_that_ignores_term_gets_kill(stream, monkeypatch):
    monkeypatch.setattr(runner_module, "TERM_GRACE", 0.3)
    res, pids = shell("sh -c 'trap \"\" TERM; echo $$; while :; do sleep 0.1; done' & wait", stream)
    assert res.timed_out and len(pids) == 1 and not running(pids[0])


@pytest.fixture
def root_processes(monkeypatch, tmp_path):
    """Every signal is refused, as for processes started through sudo; ``sudo`` is a script on PATH."""
    real = os.kill

    def refused(pid, sig):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(runner_module.os, "kill", refused)
    for name in ("TERM_GRACE", "KILL_GRACE", "PIPE_GRACE"):
        monkeypatch.setattr(runner_module, name, 0.3)

    def sudo(body: str) -> None:
        script = tmp_path / "bin/sudo"
        script.parent.mkdir()
        script.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {tmp_path}/sudo.log\n{body}\n")
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{script.parent}:{os.environ['PATH']}")

    return sudo, real, tmp_path / "sudo.log"


@BOTH
def test_root_processes_are_stopped_through_sudo_without_a_prompt(stream, root_processes):
    sudo, _, log = root_processes
    sudo('shift; exec "$@"')
    res, pids = shell("sleep 60 & echo $!; wait", stream)
    assert res.timed_out and res.returncode == TIMEOUT_RC  # not "could not start"
    assert not running(pids[0])
    assert all(line.startswith(("-n kill -TERM ", "-n kill -KILL ")) for line in log.read_text().splitlines())


@BOTH
def test_what_cannot_be_stopped_is_named_once(stream, root_processes, tmp_path):
    sudo, real, _ = root_processes
    sudo("exit 1")  # sudo -n: a password would be needed
    run_log = RunLog(Console(file=io.StringIO()), tmp_path / "run.log")
    res, pids = shell("echo $$; sleep 60 & echo $!; wait", stream, log=run_log)
    try:
        assert res.timed_out and res.returncode == TIMEOUT_RC and all(running(p) for p in pids)
        warnings = [e["msg"] for e in read_log(tmp_path / "run.log") if e["level"] == "warning"]
        assert len(warnings) == 1 and warnings[0].endswith(f"process {pids[0]}, {pids[1]}")
    finally:
        for pid in pids:
            real(pid, signal.SIGKILL)


@BOTH
def test_a_command_that_ends_in_time_is_never_signalled(stream, monkeypatch):
    def no_signal(*args):
        raise AssertionError("signalled")

    monkeypatch.setattr(runner_module.os, "kill", no_signal)
    res, _ = shell("echo 1; exit 3", stream)
    assert res.returncode == 3 and not res.timed_out and res.stdout == "1\n"


def test_a_reused_pid_is_not_the_same_process():
    me = tree(os.getpid())[0]
    assert alive(me) and not alive(Process(me.pid, "1"))
