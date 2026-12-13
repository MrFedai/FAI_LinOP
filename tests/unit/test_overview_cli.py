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


# ------------------------------------------------------------------ K-2 / K-8 (v4.4.0): the saved profile
SAVED_DEMO = '[modules]\n"demo.echo" = true\n\n["demo.echo"]\nword = "saved"\n\n[theme]\nmode = "light"\n'


def test_g_screen_ignores_the_saved_ticks_and_answers(console, paths):
    paths.default_profile.parent.mkdir(parents=True, exist_ok=True)
    paths.default_profile.write_text(SAVED_DEMO, encoding="utf-8")
    assert run(console, ["--dry-run"]) == 0
    text = output(console)
    assert "[ ] Demo" in text and "Start — 0 selected" in text  # not in the set: its own default (off)
    assert "say saved" not in text
    assert paths.default_profile.read_text(encoding="utf-8") == SAVED_DEMO  # dry run: never written


def test_h_start_saves_the_selection_and_keeps_other_settings(console, paths):
    paths.default_profile.parent.mkdir(parents=True, exist_ok=True)
    paths.default_profile.write_text(SAVED_DEMO, encoding="utf-8")
    assert run(console, [], "\n") == 0
    saved = paths.default_profile.read_text(encoding="utf-8")
    assert '"demo.echo" = false' in saved and 'word = "hello"' in saved  # the screen's selection
    assert 'mode = "light"' in saved  # not a module answer: kept


def test_i_quit_keeps_the_saved_profile(console, paths):
    paths.default_profile.parent.mkdir(parents=True, exist_ok=True)
    paths.default_profile.write_text(SAVED_DEMO, encoding="utf-8")
    assert run(console, [], "q\n") == 0
    assert paths.default_profile.read_text(encoding="utf-8") == SAVED_DEMO


def test_j_apply_and_dash_m_still_read_the_saved_profile(console, paths):
    paths.default_profile.parent.mkdir(parents=True, exist_ok=True)
    paths.default_profile.write_text(SAVED_DEMO, encoding="utf-8")
    assert run(console, ["--dry-run", "apply", "--yes"]) == 0
    assert "say saved" in output(console)
    console.file.seek(0)
    console.file.truncate()
    assert run(console, ["-m", "demo.echo", "--dry-run"], "y\n\ny\n") == 0  # Enter keeps the saved word
    assert "say saved" in output(console)
