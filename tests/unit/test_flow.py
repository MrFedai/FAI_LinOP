"""Staged flow (D30, SYS-015/016/031/033), batch flow (SYS-017) and dry run (SYS-018)."""

from __future__ import annotations

import io

import pytest

from fai_linop.core.errors import PreflightFailed, UserAbort
from fai_linop.core.flow import BatchFlow, StagedFlow
from fai_linop.core.journal import read_journal
from fai_linop.core.module import Check
from fai_linop.core.preflight import CheckResult, Preflight
from fai_linop.core.profile import Profile
from fai_linop.core.state import RunState
from fai_linop.recovery.runs import run_info
from fai_linop.ui.menu import ConsoleUI
from helpers import BlockedModule, DemoModule, EmptyModule, output


def ok_preflight(ctx, calls=None):
    calls = calls if calls is not None else []

    def disk():
        calls.append("disk")
        return CheckResult("disk", True, "50 GB free")

    return Preflight(
        ctx.runner, ctx.log,
        disk=disk,
        network=lambda required: CheckResult("network", True, "ok", fatal=required),
        sudo=lambda runner: CheckResult("sudo", True, "ok"),
        speed=None,
    )


def ui_for(ctx, answers: str) -> ConsoleUI:
    return ConsoleUI(ctx.log, stream=io.StringIO(answers))


def test_staged_flow_one_module_at_a_time_and_saves_answers(make_ctx, console):
    ctx = make_ctx(profile_text='# mine\n[modules]\n"demo.echo" = true\n')
    calls: list[str] = []
    # Demo: configure? (default yes) -> word -> apply? ; Empty: configure? yes ; reboot now? no
    ui = ui_for(ctx, "\nworld\ny\ny\nn\n")
    outcome = StagedFlow(ctx, ui, ok_preflight(ctx, calls)).run([DemoModule(), EmptyModule()])
    assert [r.status for r in outcome.results] == ["completed", "completed"]
    assert outcome.exit_code == 0 and outcome.needs_reboot
    assert calls == ["disk"]  # preflight once, before the first mutating module
    assert [c.argv[-1] for c in ctx.runner.executed_mutating] == ["world", "vm.demo=1"]  # no reboot ran
    saved = Profile.load(ctx.profile.path)
    assert saved.get("demo.echo", "word") == "world"  # becomes next run's default (SYS-016)
    assert saved.module_enabled("demo.echo") and saved.module_enabled("demo.empty")
    assert ctx.profile.path.read_text().startswith("# mine")
    text = output(console)
    assert text.index("Set up Demo?") < text.index("Which word?") < text.index("Set up Empty?")
    # summary line + the diff as one line (v4.3.2 K-1); the full diff with -v and in the log file (D10)
    assert "say world" in text and "1 line changed" in text and "+vm.demo=1" not in text
    assert "+vm.demo=1" in ctx.log.path.read_text(encoding="utf-8")
    assert "vm.demo 0 -> 1" not in text  # details only with -v
    entries = read_journal(ctx.journal.path)
    state = RunState.from_entries(entries)
    assert state.completed == ["demo.echo", "demo.empty"] and state.pending == [] and state.finished
    snapshot = [e for e in entries if e["action"] == "snapshot"]
    assert snapshot and snapshot[0]["status"] == "skipped"  # honest: snapshot support is M10


def test_staged_flow_declined_module_is_skipped_and_remembered(make_ctx):
    ctx = make_ctx()
    outcome = StagedFlow(ctx, ui_for(ctx, "n\n"), ok_preflight(ctx)).run([DemoModule()])
    assert outcome.results == [] and ctx.runner.calls == []
    assert Profile.load(ctx.profile.path).get("modules", "demo.echo") is False


def test_staged_flow_not_confirmed_changes_nothing(make_ctx):
    ctx = make_ctx()
    outcome = StagedFlow(ctx, ui_for(ctx, "y\nabc\nn\n"), ok_preflight(ctx)).run([DemoModule()])
    assert outcome.results[0].status == "skipped" and ctx.runner.calls == []
    assert Profile.load(ctx.profile.path).get("demo.echo", "word") == "abc"  # answers still saved (D30)


def test_staged_flow_blocked_module_never_plans(make_ctx):
    ctx = make_ctx()
    outcome = StagedFlow(ctx, ui_for(ctx, "y\n"), ok_preflight(ctx)).run([BlockedModule()])
    assert outcome.results[0].status == "skipped" and "desktop" in outcome.results[0].messages[0]


def test_staged_flow_reboot_prompt_runs_reboot_only_on_yes(make_ctx):
    ctx = make_ctx()
    StagedFlow(ctx, ui_for(ctx, "y\nw\ny\ny\n"), ok_preflight(ctx)).run([DemoModule()])
    assert ctx.runner.calls[-1].argv == ("systemctl", "reboot")


def test_no_reboot_prompt_when_not_needed(make_ctx, console):
    ctx = make_ctx()
    StagedFlow(ctx, ui_for(ctx, "y\n"), ok_preflight(ctx)).run([EmptyModule()])
    assert "Reboot" not in output(console) and ctx.runner.calls == []


def test_preflight_failure_stops_before_any_change(make_ctx):
    ctx = make_ctx()
    pf = Preflight(ctx.runner, ctx.log, disk=lambda: CheckResult("disk", False, "2 GB free"),
                   network=lambda required: CheckResult("network", True, "ok"),
                   sudo=lambda r: CheckResult("sudo", True, "ok"), speed=None)
    with pytest.raises(PreflightFailed):
        StagedFlow(ctx, ui_for(ctx, "y\nw\ny\n"), pf).run([DemoModule()])
    assert ctx.runner.executed_mutating == []
    run = run_info(ctx.journal.run_id, read_journal(ctx.journal.path))
    assert run.status == "failed"  # ended, not "interrupted": the next `apply` does not resume it


def test_batch_flow_applies_enabled_modules_with_one_confirmation(make_ctx):
    ctx = make_ctx(profile_text='[modules]\n"demo.echo" = true\n"demo.empty" = true\n["demo.echo"]\nword = "saved"\n')
    outcome = BatchFlow(ctx, ui_for(ctx, "y\nn\n"), ok_preflight(ctx)).run([DemoModule(), EmptyModule(), BlockedModule()])
    assert [r.module_id for r in outcome.results] == ["demo.empty", "demo.echo"]
    assert ctx.runner.executed_mutating[0].argv == ("echo", "saved")  # answers from the saved profile


def test_batch_flow_yes_skips_confirmation_and_reboot_prompt(make_ctx, console):
    ctx = make_ctx(profile_text='[modules]\n"demo.echo" = true\n')
    outcome = BatchFlow(ctx, ui_for(ctx, ""), ok_preflight(ctx)).run([DemoModule()], yes=True)
    assert outcome.exit_code == 0 and len(ctx.runner.executed_mutating) == 2
    assert "take effect after a reboot" in output(console)


def test_batch_flow_not_confirmed_aborts(make_ctx):
    ctx = make_ctx(profile_text='[modules]\n"demo.echo" = true\n')
    with pytest.raises(UserAbort):
        BatchFlow(ctx, ui_for(ctx, "n\n"), ok_preflight(ctx)).run([DemoModule()])
    assert ctx.runner.executed_mutating == []


def test_dry_run_records_zero_mutating_commands_and_writes_nothing(make_ctx, console):
    ctx = make_ctx(dry_run=True, profile_text='[modules]\n"demo.echo" = true\n')
    before = ctx.profile.path.read_text()
    calls: list[str] = []
    outcome = BatchFlow(ctx, ui_for(ctx, ""), ok_preflight(ctx, calls)).run([DemoModule()])
    assert outcome.exit_code == 0 and outcome.planned
    assert ctx.runner.executed_mutating == [] and ctx.runner.calls == []
    assert calls == []  # no preflight in dry run
    assert not ctx.journal.path.exists() and not ctx.paths.backup_dir("test-run").exists()
    assert ctx.profile.path.read_text() == before
    assert "Dry run: nothing was changed." in output(console)


def test_staged_flow_in_dry_run_executes_nothing(make_ctx):
    ctx = make_ctx(dry_run=True)
    outcome = StagedFlow(ctx, ui_for(ctx, "y\nw\ny\n"), ok_preflight(ctx)).run([DemoModule()])
    assert outcome.results[0].done == ["say", "tune"]
    assert ctx.runner.executed_mutating == [] and all(not c.executed for c in ctx.runner.calls)
    assert not ctx.profile.path.exists()


def test_partial_failure_exit_code(make_ctx):
    from fai_linop.core.runner import FakeRunner

    runner = FakeRunner().on(["sysctl"], prefix=True, returncode=1)
    ctx = make_ctx(runner=runner, profile_text='[modules]\n"demo.echo" = true\n"demo.empty" = true\n')
    outcome = BatchFlow(ctx, ui_for(ctx, ""), ok_preflight(ctx)).run([DemoModule(), EmptyModule()], yes=True)
    assert outcome.exit_code == 3  # partial: some failed, others done
    state = RunState.from_entries(read_journal(ctx.journal.path))
    assert "demo.echo" in state.failed


def _group_modules():
    from fai_linop.core.module import Action, Plan

    class A(DemoModule):
        id, title, order = "demo.a", "Alpha", 10
        choice_group, choice_prompt, choice_hint = "demo", "Which demo?", "the first"

        def questions(self, ctx):
            return []

        def plan(self, ctx, answers):
            return Plan(self.id, [Action("a", "say a", argv=("echo", "a"))])

    class B(A):
        id, title, order, choice_hint = "demo.b", "Beta", 20, "the second"

        def plan(self, ctx, answers):
            return Plan(self.id, [Action("b", "say b", argv=("echo", "b"))])

    return A(), B()


def test_choice_group_is_one_numbered_question_and_no_second_confirmation(make_ctx, console):
    """D37: alternatives (terminal emulators, shells) are one numbered pick; no "Apply?" without a diff / ONE-WAY."""
    ctx = make_ctx()
    a, b = _group_modules()
    outcome = StagedFlow(ctx, ui_for(ctx, "2\n"), ok_preflight(ctx)).run([a, b])
    assert [r.module_id for r in outcome.results] == ["demo.b"]
    assert [c.argv for c in ctx.runner.executed_mutating] == [("echo", "b")]
    text = output(console)
    assert ">> Which demo?" in text and " 1) Alpha  (the first)" in text and " 3) Skip" in text
    assert "Set up" not in text and "Overwrite" not in text
    assert ctx.profile.module_enabled("demo.b") and not ctx.profile.module_enabled("demo.a")
    assert ctx.facts["choice:demo"] == "demo.b"


def test_choice_group_skip_runs_none(make_ctx, console):
    ctx = make_ctx()
    outcome = StagedFlow(ctx, ui_for(ctx, "3\n"), ok_preflight(ctx)).run(list(_group_modules()))
    assert outcome.results == [] and ctx.facts["choice:demo"] == ""


def test_second_confirmation_only_before_a_file_overwrite(make_ctx, console):
    ctx = make_ctx()
    StagedFlow(ctx, ui_for(ctx, "y\nhi\nn\n"), ok_preflight(ctx)).run([DemoModule()])  # its plan carries a diff
    text = output(console)
    assert ">> Overwrite 1 file? [y/n] (y)" in text and not ctx.runner.executed_mutating
    assert text.index("a backup is kept; linop rollback restores it") < text.index(">> Overwrite 1 file?")


# ------------------------------------------------------------------ v4.0.1 1.1: package removal needs its own yes
class RemoveModule(DemoModule):
    id, title, order = "demo.remove", "Remover", 40

    def questions(self, ctx):
        return []

    def plan(self, ctx, answers):
        from fai_linop.core.module import Action, Plan

        return Plan(self.id, [Action("rm", "remove two packages", kind="package", reversible=False,
                                     argv=("pkgrm", "libold", "fonts-old"), removes=("libold", "fonts-old"))])


@pytest.mark.parametrize(("answer", "removed"), [("y", True), ("n", False), ("", False)])
def test_staged_flow_asks_before_removing_packages_default_no(make_ctx, console, answer, removed):
    ctx = make_ctx()
    outcome = StagedFlow(ctx, ui_for(ctx, f"y\n{answer}\n"), ok_preflight(ctx)).run([RemoveModule()])
    assert ">> Remove 2 packages? [y/n] (n)" in output(console)
    assert bool(ctx.runner.executed_mutating) is removed
    if not removed:
        assert outcome.results[0].status == "skipped" and ctx.runner.calls == []


def test_batch_flow_removal_needs_no_extra_confirmation(make_ctx, console):
    ctx = make_ctx(profile_text='[modules]\n"demo.remove" = true\n')
    BatchFlow(ctx, ui_for(ctx, ""), ok_preflight(ctx)).run([RemoveModule()], yes=True)
    assert [c.argv for c in ctx.runner.executed_mutating] == [("pkgrm", "libold", "fonts-old")]
    assert "Remove 2 packages?" not in output(console)


# ------------------------------------------------------------------ v4.0.1 1.3: no verify in a dry run
class FailingVerifyModule(DemoModule):
    def verify(self, ctx, plan):
        return [Check("probe", False, "queried the real system")]


def test_dry_run_does_not_verify(make_ctx):
    ctx = make_ctx(dry_run=True)
    outcome = StagedFlow(ctx, ui_for(ctx, "y\nw\ny\n"), ok_preflight(ctx)).run([FailingVerifyModule()])
    assert [r.status for r in outcome.results] == ["completed"] and outcome.exit_code == 0


def test_real_run_still_verifies(make_ctx):
    ctx = make_ctx()
    outcome = StagedFlow(ctx, ui_for(ctx, "y\nw\ny\nn\n"), ok_preflight(ctx)).run([FailingVerifyModule()])
    assert [r.status for r in outcome.results] == ["partial"]
