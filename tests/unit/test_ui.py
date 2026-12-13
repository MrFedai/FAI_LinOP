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
    assert "Gaming  (not available yet)\n" in text  # no milestone code on the console (v4.1.1 406)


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


def test_final_summary_is_one_line_and_the_failed_modules(console):
    """v4.3.2 K-3: the apply list showed every module; the end is ONE count line + each failed module's reason."""
    results = [ModuleResult("demo.echo", done=["a"]), ModuleResult("demo.x", status="failed", failed=["b"],
                                                                     messages=["rc 1"])]
    Reporter(RunLog(console)).show_report(results, dry_run=False)
    assert output(console).splitlines() == ["1 done · 1 failed", "✗ demo.x — rc 1"]


def test_final_summary_table_only_with_verbose_and_never_in_a_dry_run(console):
    results = [ModuleResult("demo.echo", done=["a"]), ModuleResult("demo.x", status="failed", messages=["rc 1"])]
    Reporter(RunLog(console, verbose=True)).show_report(results, dry_run=False)
    assert "Summary" in output(console) and "demo.echo" in output(console)
    console.file.seek(0)
    console.file.truncate()
    Reporter(RunLog(console, verbose=True)).show_report(results, dry_run=True)  # "completed 0 0" misled
    text = output(console)
    assert "Summary" not in text and "demo.echo" not in text and "done" not in text
    assert text.splitlines() == ["1 failed", "✗ demo.x — rc 1"]


def test_console_ui_prompts_from_stream(console):
    from fai_linop.core.module import Question

    ui = ConsoleUI(RunLog(console), stream=io.StringIO("\nn\nbeta\n"))
    assert ui.confirm("Go?", True) is True  # empty answer -> default
    assert ui.ask(Question("b", "Bool?", kind="bool"), True) is False
    assert ui.ask(Question("c", "Pick", kind="choice", choices=("alpha", "beta")), "alpha") == "beta"


def test_choice_is_numbered_one_per_line_with_example(console):
    from fai_linop.core.module import Question
    from fai_linop.core.profile import ZSH_THEME_HINTS, ZSH_THEMES

    ui = ConsoleUI(RunLog(console), stream=io.StringIO("9\n2\n\nbira\n"))
    q = Question("zsh_theme", "Zsh theme", kind="choice", choices=ZSH_THEMES, hints=ZSH_THEME_HINTS)
    assert ui.ask(q, "agnoster") == "robbyrussell"  # 9 is out of range -> asked again, 2 = robbyrussell
    text = output(console)
    assert " 1) agnoster  (Powerline:" in text and " 4) powerlevel10k  (" in text
    assert " 5) none  (plain Zsh, no Oh-My-Zsh)" in text  # K-3: none = no Oh-My-Zsh
    assert "Select [1-5] (1)" in text and "number from 1 to 5" in text
    assert ui.ask(q, "bira") == "bira"  # Enter keeps the default
    assert ui.ask(q, "agnoster") == "bira"  # the name still works


def _staged_registry():
    from fai_linop.core.module import Plan

    class Apps(DemoModule):
        id, title, menu, order = "demo.apps", "Apps", "apps", 5

        def plan(self, ctx, answers):
            return Plan(self.id, [])

    class Desk(Apps):
        id, title, menu, order = "demo.desk", "Desk", "desktop", 20

    return Registry([Apps, DemoModule, Desk])


def test_menu_section_continues_with_the_next_one(console):
    from fai_linop.ui.menu import run_menu

    ran: list[list[str]] = []
    # 2 = Applications; Enter -> next section (3. Terminal); n -> back to the menu; 0 = exit
    ui = ConsoleUI(RunLog(console), stream=io.StringIO("2\n\nn\n0\n"))
    run_menu(ui, _staged_registry(), run_modules=lambda ms: ran.append([m.id for m in ms]) or 0,
             run_check=lambda: 0)
    assert ran == [["demo.apps"], ["demo.echo"]]
    text = output(console)
    assert "Continue with 3. Terminal & Shell?" in text and "Continue with 4. Desktop Customization?" in text
    assert "11. Full staged run" in text


def test_menu_full_run_by_number_and_letter(console):
    from fai_linop.ui.menu import run_menu

    ran: list[list[str]] = []
    ui = ConsoleUI(RunLog(console), stream=io.StringIO("11\nf\n0\n"))
    run_menu(ui, _staged_registry(), run_modules=lambda ms: ran.append([m.id for m in ms]) or 0,
             run_check=lambda: 0)
    assert ran == [["demo.apps", "demo.echo", "demo.desk"]] * 2
