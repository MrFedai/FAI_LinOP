"""UI: progress (SYS-028), coloured report (SYS-029, SYS-030), menu (SYS-013)."""

from __future__ import annotations

import io

from fai_linop.core.log import RunLog
from fai_linop.core.module import Action, ModuleResult, Plan
from fai_linop.core.registry import Registry
from fai_linop.ui.menu import MENU, ConsoleUI, render_menu
from fai_linop.ui.progress import track
from fai_linop.ui.report import Reporter
from helpers import DemoModule, output


def test_progress_shows_percent_where_rate_eta(console):
    with track(console, "Installing", total=4) as t:
        for name in ("zsh", "git", "fzf", "eza"):
            t.advance(where=name)
        assert t.completed == 4
    text = output(console)
    assert "Installing" in text and "100%" in text and "ETA" in text and "4/4" in text and "/s" in text


def test_menu_matches_brief_section_8(console):
    assert [e.title for e in MENU] == [
        "Personal Configuration", "Applications", "Terminal & Shell", "Desktop Customization", "Gaming",
        "Cybersecurity", "Optimization", "Debloat", "Backup & Restore", "Compatibility Check",
    ]
    assert [e.number for e in MENU] == [str(n) for n in range(1, 11)]
    render_menu(ConsoleUI(RunLog(console)), Registry([DemoModule]))
    text = output(console)
    assert "3. Terminal & Shell\n" in text  # Demo is registered there: no "not available" mark
    assert "Gaming  (not available yet — M8b)" in text


def test_report_short_by_default_details_with_verbose(tmp_path, console):
    log = RunLog(console, tmp_path / "l.jsonl")
    plan = Plan("demo.echo", [Action("a", "install zsh", details=["zsh 5.9"], one_way=True, needs_reboot=True)])
    Reporter(log).show_plan(DemoModule(), plan, verbose=False)
    text = output(console)
    assert "install zsh (ONE-WAY, not covered by rollback, reboot)" in text and "zsh 5.9" not in text
    log.verbose = True
    Reporter(log).show_plans([(DemoModule(), plan)], verbose=True)
    assert "zsh 5.9" in output(console) and "Reversible" in output(console)
    log.close()
    assert "zsh 5.9" in (tmp_path / "l.jsonl").read_text()  # details always reach the log file


def test_final_summary_table(console):
    Reporter(RunLog(console)).show_report(
        [ModuleResult("demo.echo", done=["a"]), ModuleResult("demo.x", status="failed", failed=["b"], messages=["rc 1"])],
        dry_run=True,
    )
    text = output(console)
    assert "dry run" in text and "demo.echo" in text and "failed" in text and "rc 1" in text


def test_console_ui_prompts_from_stream(console):
    from fai_linop.core.module import Question

    ui = ConsoleUI(RunLog(console), stream=io.StringIO("\nn\nbeta\n"))
    assert ui.confirm("Go?", True) is True  # empty answer -> default
    assert ui.ask(Question("b", "Bool?", kind="bool"), True) is False
    assert ui.ask(Question("c", "Pick", kind="choice", choices=("alpha", "beta")), "alpha") == "beta"
