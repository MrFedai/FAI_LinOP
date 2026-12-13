"""Summary noise (v4.3.0 #6): the same file write / command shows once, under the first module that has it.
Display only: plan objects are never changed. FakeRunner / tmp_path only."""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from fai_linop.core.flow import BatchFlow
from fai_linop.core.log import RunLog
from fai_linop.core.module import Action, Module, Plan
from fai_linop.ui.menu import ConsoleUI
from fai_linop.ui.report import Reporter
from helpers import DemoModule, output
from test_flow import ok_preflight

@pytest.fixture
def log(console):
    return RunLog(console)


FONT = "~/.config/fontconfig/conf.d/50-linop-fallback.conf"
DIFF = f"--- {FONT}\n+++ {FONT}\n+<alias>JetBrains Mono</alias>"


class Mod(Module):
    def __init__(self, mid: str, *actions: Action, order: int = 10) -> None:
        self.id, self.title, self.order = mid, mid.title(), order  # type: ignore[misc]
        self.actions = actions

    def plan(self, ctx, answers):
        return Plan(self.id, list(self.actions))


def font_write(diff: str = DIFF) -> Action:
    return Action("fonts.write", "write the font fallback file", kind="file", diff=diff)


def fc_cache() -> Action:
    return Action("fonts.cache", "Refresh the font cache (fc-cache -f)", argv=("fc-cache", "-f"))


def items(*mods: Mod) -> list[tuple[Module, Plan]]:
    return [(m, Plan(m.id, list(m.actions))) for m in mods]


def show(console, log, mods, verbose=False) -> str:
    Reporter(log).show_plans(items(*mods), verbose=verbose)
    return output(console)


def three(*extra: Action) -> list[Mod]:
    return [Mod(n, font_write(), fc_cache(), *extra) for n in ("terminator", "zsh", "gnome")]


def test_same_target_and_diff_shows_once(console, log):  # a
    text = show(console, log, three())
    assert text.count("write the font fallback file") == 1
    assert text.count(f"{FONT}: +1 line") == 1  # the one diff line (v4.3.2 K-1), not one per module
    wide = Console(file=io.StringIO(), width=200)
    full = show(wide, RunLog(wide, verbose=True), three(), verbose=True)
    assert full.count("<alias>JetBrains Mono</alias>") == 1  # -v: the full diff, once


def test_same_command_shows_once(console, log):  # b
    assert show(console, log, three()).count("Refresh the font cache") == 1


def test_same_target_other_content_shows_both(console, log):  # c
    other = DIFF.replace("JetBrains Mono", "Fira Code")
    text = show(console, log, [Mod("a", font_write()), Mod("b", font_write(other))])
    assert text.count(f"{FONT}: +1 line") == 2  # one line per write (v4.3.2 K-1)
    wide = Console(file=io.StringIO(), width=200)
    full = show(wide, RunLog(wide, verbose=True), [Mod("a", font_write()), Mod("b", font_write(other))], True)
    assert "JetBrains Mono" in full and "Fira Code" in full


def test_fully_dropped_module_keeps_a_truthful_header(console, log):  # d
    text = show(console, log, three())
    assert "Terminator: 2 change(s)" in text
    assert text.count("no new changes (shown above)") == 2
    assert "Zsh: no new changes" in text and "Gnome: no new changes" in text
    mixed = [Mod("a", font_write()), Mod("b", font_write(), Action("own", "own step", argv=("x",)))]
    out = show(console, log, mixed)
    assert "B: 1 change(s)" in out and "own step" in out


def test_removals_and_one_way_are_never_merged(console, log):
    risky = [Action("rm", "remove foo", argv=("pkg", "rm", "foo"), removes=("foo",)),
             Action("ow", "run installer", argv=("sh", "i"), one_way=True)]
    text = show(console, log, [Mod("a", *risky), Mod("b", *risky)])
    assert text.count("remove foo") == 2 and text.count("run installer") == 2


def test_report_and_menu_show_plans_match(console, log, tmp_path):  # e
    mods = three()
    text_report = show(console, log, mods)
    console.file.seek(0)
    console.file.truncate()
    ConsoleUI(log).show_plans(items(*mods), verbose=False)
    assert output(console) == text_report


def test_verbose_dedupes_too(console, log):
    log.verbose = True
    text = show(console, log, three(), verbose=True)
    assert text.count("<alias>JetBrains Mono</alias>") == 1 and text.count("Refresh the font cache") == 1


def test_dry_run_module_lines_have_no_done(make_ctx, console):  # f
    ctx = make_ctx(dry_run=True, profile_text='[modules]\n"demo.echo" = true\n')
    BatchFlow(ctx, ConsoleUI(ctx.log, stream=io.StringIO("")), ok_preflight(ctx)).run([DemoModule()])
    lines = [ln for ln in output(console).splitlines() if "Demo" in ln]
    assert lines and not any("done" in ln for ln in lines)
    assert "Dry run: nothing was changed" in output(console)


def test_plans_are_not_changed(console, log):  # g
    plans = items(*three())
    lengths = [len(p.actions) for _, p in plans]
    Reporter(log).show_plans(plans, verbose=False)
    assert [len(p.actions) for _, p in plans] == lengths == [2, 2, 2]
