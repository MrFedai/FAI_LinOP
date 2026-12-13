"""CLI skeleton (SYS-013, SYS-017, SYS-018, SYS-021, SYS-026): entry function called directly, never a subprocess."""

from __future__ import annotations

import io
import runpy
import sys
from pathlib import Path

import pytest

from fai_linop import __version__
from fai_linop.cli import main
from fai_linop.core.errors import ExitCode
from fai_linop.core.log import read_log
from fai_linop.core.registry import Registry
from fai_linop.core.runner import FakeRunner
from fai_linop.core.state import Paths
from helpers import DemoModule, output

REPO = Path(__file__).resolve().parents[2]


def log_files(paths: Paths):
    return sorted(paths.logs_dir.glob("*.jsonl")) if paths.logs_dir.exists() else []


def test_version(console, capsys):
    assert main(["--version"], console=console) == 0
    assert f"FAI_LinOP {__version__}" in capsys.readouterr().out


def test_usage_error_exit_code(console, capsys):
    assert main(["--no-such-flag"], console=console) == 2


def test_check_is_read_only_and_logs_to_tmp(console, paths):
    runner = FakeRunner()
    assert main(["--check"], console=console, runner=runner, system="Linux", euid=1000) == 0
    text = output(console)
    assert "FAI_LinOP" in text and "Compatibility" in text and "Support level: unknown" in text
    # Read-only: no tool on PATH (FakeRunner), so detection falls back to files. Host files can still trigger a
    # read-only probe (e.g. /usr/sbin/sshd on a CI runner -> `systemctl is-active sshd`), never a change.
    assert all(not c.mutating and not c.sudo for c in runner.calls), runner.calls
    files = log_files(paths)
    assert len(files) == 1 and str(files[0]).startswith(str(paths.state_dir))
    assert read_log(files[0])[0]["command"] == "check"
    assert not paths.runs_dir.exists()


def test_dry_run_without_modules_is_honest(console, paths):
    runner = FakeRunner()
    assert main(["plan"], console=console, runner=runner, registry=Registry(), system="Linux", euid=1000) == 0
    text = output(console)
    assert "No modules are available in this build yet" in text and "nothing was changed" in text
    assert runner.executed_mutating == []
    assert not paths.runs_dir.exists() and not paths.default_profile.exists()
    assert log_files(paths)


def test_plan_with_module_records_zero_mutating_commands(console, paths):
    paths.config_dir.mkdir(parents=True)
    paths.default_profile.write_text('[modules]\n"demo.echo" = true\n')
    runner = FakeRunner()
    code = main(["plan"], console=console, runner=runner, registry=Registry([DemoModule]), system="Linux", euid=1000)
    assert code == 0
    assert "say hello" in output(console)
    assert runner.executed_mutating == [] and runner.calls == []
    assert not paths.runs_dir.exists()
    events = read_log(log_files(paths)[0])
    assert any(e["msg"].startswith("Dry run") for e in events)


def test_apply_yes_runs_through_runner_and_journals(console, paths):
    from fai_linop.core.preflight import CheckResult, Preflight
    from fai_linop.core.log import RunLog

    paths.config_dir.mkdir(parents=True)
    paths.default_profile.write_text('[modules]\n"demo.echo" = true\n')
    runner = FakeRunner()
    pf = Preflight(runner, RunLog(console), disk=lambda: CheckResult("disk", True, "ok"),
                   network=lambda required: CheckResult("network", True, "ok"),
                   sudo=lambda r: CheckResult("sudo", True, "ok"), speed=None)
    code = main(["apply", "--yes"], console=console, runner=runner, registry=Registry([DemoModule]),
                system="Linux", euid=1000, preflight=pf)
    assert code == 0
    assert [c.argv[0] for c in runner.executed_mutating] == ["echo", "sudo"]
    journals = list(paths.runs_dir.glob("*/journal.jsonl"))
    assert len(journals) == 1


def test_root_is_refused(console):
    assert main(["plan"], console=console, system="Linux", euid=0) == 1
    assert "normal user" in output(console)


def test_non_linux_exits_linux_only(console, monkeypatch):
    assert main(["--check"], console=console, system="Darwin", euid=1000) == 4
    assert "Linux only" in output(console)
    monkeypatch.setattr("fai_linop.core.preflight.platform.system", lambda: "Windows")
    assert main(["plan"], console=console, euid=1000) == 4


def test_menu_entries_without_modules_say_not_available(console, paths):
    code = main(["menu"], console=console, runner=FakeRunner(), registry=Registry(), stdin=io.StringIO("3\nf\n10\n0\n"),
                system="Linux", euid=1000)
    assert code == 0
    text = output(console)
    assert "1. Personal Configuration" in text and "10. Compatibility Check" in text and "0. Exit" in text
    assert "Terminal & Shell: not available yet" in text
    assert "Full staged run: not available yet" in text
    assert "unknown Linux · " in text  # system header above the menu (SYS-014), one line (v4.3.2)
    assert "Compatibility" in text  # the check entry ran
    assert "✓" not in text  # no fake success


def test_menu_runs_staged_flow_for_registered_module(console, paths):
    runner = FakeRunner()
    # 3 -> Terminal & Shell (Demo): configure? y, word, apply? y, reboot? n, then exit
    code = main(["menu"], console=console, runner=runner, registry=Registry([DemoModule]),
                stdin=io.StringIO("3\ny\nhi\ny\nn\n0\n"), system="Linux", euid=1000,
                preflight=_ok_preflight(runner, console))
    assert code == 0
    assert runner.executed_mutating[0].argv == ("echo", "hi")


def test_linop_starts_at_the_first_module_without_a_menu(console, paths):
    """Owner 2026-11-29: no "where to start" question, the staged run begins with the module (v2.5). Since D39 the
    staged flow is `linop -m NAME` (the bare `linop` opens the overview screen)."""
    runner = FakeRunner()
    code = main(["-m", "demo.echo"], console=console, runner=runner, registry=Registry([DemoModule]),
                stdin=io.StringIO("y\nhi\ny\nn\n"), system="Linux", euid=1000,
                preflight=_ok_preflight(runner, console))
    assert code == 0
    text = output(console)
    assert "1. Personal Configuration" not in text and "Set up Demo?" in text
    assert runner.executed_mutating[0].argv == ("echo", "hi")


def test_dry_run_walks_the_modules_and_changes_nothing(console, paths):
    runner = FakeRunner()
    code = main(["-m", "demo.echo", "--dry-run"], console=console, runner=runner, registry=Registry([DemoModule]),
                stdin=io.StringIO("y\nhi\ny\n"), system="Linux", euid=1000)
    assert code == 0
    assert "Set up Demo?" in output(console) and runner.executed_mutating == []


def test_end_of_input_is_an_abort(console):
    assert main([], console=console, runner=FakeRunner(), stdin=io.StringIO(""), system="Linux", euid=1000) == 130


def test_invalid_profile_fails(console, paths):
    paths.config_dir.mkdir(parents=True)
    paths.default_profile.write_text("[modules]\nzsh = 'yes'\n")
    assert main(["plan"], console=console, runner=FakeRunner(), system="Linux", euid=1000) == 1


def _run_main_py(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(REPO / "main.py"), run_name="__main__")
    return exc.value.code


def test_main_py_check(monkeypatch, capsys, paths):
    monkeypatch.setattr("fai_linop.core.preflight.os.geteuid", lambda: 1000)
    monkeypatch.setattr("fai_linop.core.preflight.platform.system", lambda: "Linux")
    assert _run_main_py(monkeypatch, "--check") == 0
    assert "FAI_LinOP" in capsys.readouterr().out
    assert log_files(paths)


def test_main_py_dry_run_writes_nothing_but_the_log(monkeypatch, capsys, paths):
    monkeypatch.setattr("fai_linop.core.preflight.os.geteuid", lambda: 1000)
    monkeypatch.setattr("fai_linop.core.preflight.platform.system", lambda: "Linux")
    assert _run_main_py(monkeypatch, "plan") == 0
    assert "nothing was changed" in capsys.readouterr().out
    assert not paths.runs_dir.exists() and not paths.config_dir.exists()
    assert [p.parent.name for p in log_files(paths)] == ["logs"]


def test_main_py_version(monkeypatch, capsys):
    assert _run_main_py(monkeypatch, "--version") == 0
    assert __version__ in capsys.readouterr().out


def _ok_preflight(runner, console):
    from fai_linop.core.log import RunLog
    from fai_linop.core.preflight import CheckResult, Preflight

    return Preflight(runner, RunLog(console), disk=lambda: CheckResult("disk", True, "ok"),
                     network=lambda required: CheckResult("network", True, "ok"),
                     sudo=lambda r: CheckResult("sudo", True, "ok"), speed=None)


def test_module_option_runs_one_module_by_name_number_or_group():
    """Owner 2026-11-30: `linop -m NAME` tests one module (id, short name, number from `-m list`, choice group)."""
    from fai_linop.cli import pick_modules
    from fai_linop.core.registry import default_registry

    reg = default_registry()
    assert [m.id for m in pick_modules(reg, "gnome")] == ["desktop.gnome"]
    assert [m.id for m in pick_modules(reg, "desktop.gnome")] == ["desktop.gnome"]
    assert [m.id for m in pick_modules(reg, "1")] == ["system.base"]
    assert [m.id for m in pick_modules(reg, "debloat")] == ["debloat.gnome"]
    terminals = [m.id for m in pick_modules(reg, "terminal")]
    assert terminals[0] == "terminal.terminator" and "terminal.kitty" in terminals
    assert [m.id for m in pick_modules(reg, "kitty")] == terminals  # a member brings its numbered pick
    assert pick_modules(reg, "nosuch") is None and pick_modules(reg, "list") is None


def test_module_option_walks_only_that_module(console, paths):
    runner = FakeRunner()
    code = main(["-m", "echo", "--dry-run"], console=console, runner=runner, registry=Registry([DemoModule]),
                stdin=io.StringIO("y\nhi\ny\n"), system="Linux", euid=1000)
    assert code == 0 and "Set up Demo?" in output(console) and runner.executed_mutating == []
    assert main(["-m", "nosuch"], console=console, runner=runner, registry=Registry([DemoModule]),
                system="Linux", euid=1000) == ExitCode.USAGE
    assert "Modules (linop -m NAME" in output(console)
