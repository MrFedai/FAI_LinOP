"""`linop` entry wired to the overview screen (D39, v4.3.0 #5): bare `linop` / `linop install` / `--dry-run` open the
screen; `-m`, `menu`, `apply`, `plan` keep their flows; root refusal (D15) and "Linux only" (D31) come before the
screen. FakeRunner + tmp_path only."""

from __future__ import annotations

import io

from fai_linop import cli
from fai_linop.cli import main
from fai_linop.core.registry import Registry
from fai_linop.core.runner import FakeRunner
from helpers import DemoModule, output

SCREEN = "choose what to apply"


def run(console, argv, stdin="\n", *, runner=None, **kw):
    kw = {"system": "Linux", "euid": 1000, **kw}
    return main(argv, console=console, runner=runner or FakeRunner(), registry=Registry([DemoModule]),
                stdin=io.StringIO(stdin), **kw)


def test_a_dry_run_opens_the_screen_without_module_questions(console, paths):
    runner = FakeRunner()
    assert run(console, ["--dry-run"], runner=runner) == 0
    text = output(console)
    assert SCREEN in text and "Start" in text
    assert "Set up Demo?" not in text and "Which word?" not in text
    assert "Dry run: nothing was changed" in text
    assert runner.executed_mutating == []


def test_b_dash_m_still_asks_the_staged_questions(console, paths):
    runner = FakeRunner()
    assert run(console, ["-m", "demo.echo", "--dry-run"], "y\nhi\ny\n", runner=runner) == 0
    text = output(console)
    assert "Set up Demo?" in text and SCREEN not in text
    assert runner.executed_mutating == []


def test_c_apply_yes_dry_run_is_unchanged(console, paths):
    assert run(console, ["--dry-run", "apply", "--yes"]) == 0
    text = output(console)
    assert SCREEN not in text and "Dry run: nothing was changed" in text


def test_d_root_and_non_linux_are_refused_before_the_screen(console, paths):
    assert run(console, [], euid=0) != 0
    assert SCREEN not in output(console)
    assert run(console, [], system="Windows") == 4
    assert SCREEN not in output(console)


def test_e_quit_saves_nothing_and_exits_ok(console, paths):
    assert run(console, [], "q\n") == 0
    assert SCREEN in output(console)
    assert not paths.default_profile.exists()


def test_f_interrupted_run_warning_comes_before_the_screen(console, paths, monkeypatch):
    class Point:
        def describe(self):
            return "run X was interrupted"

    monkeypatch.setattr(cli.recovery, "interrupted_point", lambda ctx, run_id=None: Point())
    assert run(console, ["--dry-run"], "q\n") == 0
    text = output(console)
    assert "run X was interrupted" in text and text.index("run X was interrupted") < text.index(SCREEN)
