"""CommandRunner / FakeRunner (SYS-020)."""

from __future__ import annotations

import io
import sys

import pytest
from rich.console import Console

from fai_linop.core.errors import CommandFailed
from fai_linop.core.log import RunLog, read_log
from fai_linop.core.runner import TIMEOUT_RC, FakeRunner, RealRunner, Result, validate_argv


def test_shell_string_is_rejected():
    with pytest.raises(TypeError, match="shell string"):
        FakeRunner().run("rm -rf /")  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [[], [1, 2], ["ok", None], ["a\0b"]])
def test_invalid_argv_rejected(bad):
    with pytest.raises((TypeError, ValueError)):
        validate_argv(bad)


def test_sudo_is_per_command_prefix():
    runner = FakeRunner()
    runner.run(["pacman", "-S", "zsh"], sudo=True)
    runner.run(["pacman", "-Q", "zsh"], mutating=False)
    assert runner.calls[0].argv == ("sudo", "--", "pacman", "-S", "zsh")
    assert runner.calls[0].sudo is True
    assert runner.calls[1].argv == ("pacman", "-Q", "zsh")


def test_dry_run_skips_mutating_but_runs_probes():
    runner = FakeRunner(dry_run=True).on(["pacman", "-Q", "zsh"], stdout="zsh 5.9")
    probe = runner.run(["pacman", "-Q", "zsh"], mutating=False)
    change = runner.run(["pacman", "-S", "zsh"], sudo=True)
    assert probe.stdout == "zsh 5.9" and not probe.dry_run
    assert change.dry_run and change.ok and change.stdout == ""
    assert runner.executed_mutating == []
    assert [c.executed for c in runner.calls] == [True, False]


def test_fake_runner_scripted_responses_and_prefix():
    runner = (
        FakeRunner(programs={"git": "/usr/bin/git"})
        .on(["fc-list"], prefix=True, stdout="DejaVu")
        .on(["false"], returncode=1, stderr="nope")
        .on_regex(r"^uname -r$", stdout="6.12.0")
    )
    assert runner.run(["fc-list", ":", "family"], mutating=False).stdout == "DejaVu"
    assert runner.run(["false"]).returncode == 1
    assert runner.run(["uname", "-r"], mutating=False).stdout == "6.12.0"
    assert runner.run(["unknown"]).ok
    assert runner.which("git") == "/usr/bin/git" and runner.which("yay") is None


def test_check_raises_on_failure_and_timeout():
    runner = FakeRunner().on(["false"], returncode=1).on(["sleep", "9"], returncode=TIMEOUT_RC, timed_out=True)
    with pytest.raises(CommandFailed) as exc:
        runner.run(["false"], check=True)
    assert exc.value.returncode == 1
    with pytest.raises(CommandFailed, match="timed out"):
        runner.run(["sleep", "9"], check=True)


def test_every_call_has_a_timeout():
    runner = FakeRunner()
    runner.run(["true"])
    runner.run(["true"], timeout=5)
    assert runner.timeouts == [runner.default_timeout, 5]


def test_calls_are_logged_with_secrets_masked(tmp_path):
    log = RunLog(Console(file=io.StringIO()), tmp_path / "log.jsonl", run_id="r1")
    log.masker.add("s3cr3t-value")
    runner = FakeRunner(log=log)
    runner.run(["tool", "--token=abc123", "--key", "s3cr3t-value"])
    log.close()
    text = (tmp_path / "log.jsonl").read_text()
    assert "s3cr3t-value" not in text and "abc123" not in text
    events = read_log(tmp_path / "log.jsonl")
    assert events[-1]["argv"] == ["tool", "--token=****", "--key", "****"]
    assert events[-1]["rc"] == 0


def test_real_runner_executes_list_argv_without_shell():
    runner = RealRunner()
    result = runner.run([sys.executable, "-c", "print('a;b && c')"], mutating=False)
    assert result.ok and result.stdout.strip() == "a;b && c"


def test_real_runner_timeout_and_missing_program():
    runner = RealRunner()
    slow = runner.run([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2, mutating=False)
    assert slow.timed_out and slow.returncode == TIMEOUT_RC
    missing = runner.run(["linop-no-such-program-xyz"], mutating=False)
    assert missing.returncode == 127


def test_real_runner_dry_run_does_not_execute(tmp_path):
    target = tmp_path / "created"
    runner = RealRunner(dry_run=True)
    result = runner.run([sys.executable, "-c", f"open({str(target)!r}, 'w')"])
    assert result.dry_run and not target.exists()
    assert runner.executed_mutating == []


def test_result_ok():
    assert Result(("x",), 0).ok and not Result(("x",), 2).ok
