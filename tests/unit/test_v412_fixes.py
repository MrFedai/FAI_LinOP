"""v4.1.2 #4 #9 #102 #103 #104: flow skip reasons, dry-run wording, planning OSError, Ctrl+C, small error paths."""

from __future__ import annotations

import http.client
import io
import os
import stat

import pytest

from fai_linop.core.errors import ProfileError
from fai_linop.core.flow import BatchFlow, StagedFlow
from fai_linop.core.journal import read_journal
from fai_linop.core.module import Action, Module, Plan
from fai_linop.core.preflight import CheckResult, Preflight, speed_test
from fai_linop.core.profile import Profile
from fai_linop.core.runner import CANNOT_RUN_RC, RealRunner
from fai_linop.recovery import commands as recovery
from fai_linop.recovery.resume import find_interrupted
from fai_linop.recovery.runs import run_info
from fai_linop.terminal.starship import StarshipModule
from fai_linop.ui import keys
from fai_linop.ui.menu import ConsoleUI
from helpers import DemoModule, output


def ok_preflight(ctx):
    return Preflight(ctx.runner, ctx.log, disk=lambda: CheckResult("disk", True, "ok"),
                     network=lambda required: CheckResult("network", True, "ok"),
                     sudo=lambda r: CheckResult("sudo", True, "ok"), speed=None)


def ui_for(ctx, answers: str) -> ConsoleUI:
    return ConsoleUI(ctx.log, stream=io.StringIO(answers))


class FakeZsh(Module):
    id, title, order = "terminal.zsh", "Zsh", 10
    choice_group, choice_prompt, profile_section = "shell", "Which shell?", "shell"

    def chosen_answers(self):
        return {"name": "zsh"}

    def plan(self, ctx, answers):
        return Plan(self.id, [Action("z", "say zsh", argv=("echo", "zsh"))])


class FakeFish(FakeZsh):
    id, title, order = "terminal.fish", "Fish", 20

    def chosen_answers(self):
        return {"name": "fish"}


# ---------------------------------------------------------------- #4
def test_batch_plan_asks_skip_reason_from_the_saved_shell(make_ctx):
    ctx = make_ctx(profile_text='[shell]\nname = "zsh"\n[modules]\n"terminal.starship" = true\n')
    outcome = BatchFlow(ctx, ui_for(ctx, ""), ok_preflight(ctx)).run([FakeZsh(), StarshipModule()], yes=True)
    assert [m.id for m, _ in outcome.planned] == []
    assert [(r.module_id, r.status) for r in outcome.results] == [("terminal.starship", "skipped")]
    assert not ctx.runner.executed_mutating


def test_staged_zsh_pick_clears_the_starship_flag(make_ctx):
    ctx = make_ctx(profile_text='[modules]\n"terminal.starship" = true\n')
    StagedFlow(ctx, ui_for(ctx, "1\n"), ok_preflight(ctx)).run([FakeZsh(), FakeFish(), StarshipModule()])
    assert Profile.load(ctx.profile.path).get("modules", "terminal.starship") is False


# ---------------------------------------------------------------- #9
def test_dry_run_never_says_done(make_ctx, console):
    ctx = make_ctx(dry_run=True)
    StagedFlow(ctx, ui_for(ctx, "y\nw\n"), ok_preflight(ctx)).run([DemoModule()])
    text = output(console)
    assert ": done" not in text and "planned, would change 2 items" in text


def test_dry_run_overwrite_prints_a_line_and_asks_nothing(make_ctx, console):
    ctx = make_ctx(dry_run=True)
    ui = ui_for(ctx, "y\nw\n")  # only the yes/no and the word: a third question would hit EOF
    StagedFlow(ctx, ui, ok_preflight(ctx)).run([DemoModule()])
    text = output(console)
    assert "Overwrite" not in text.replace("would overwrite", "") and "would overwrite" in text


def test_review_summary_counts_entries_not_units(make_ctx, tmp_path):
    from fai_linop.debloat.review import review_startup

    ctx = make_ctx()
    from fai_linop.debloat.protected import ROOT
    from fai_linop.core.paths import HOME

    ctx.facts[HOME], ctx.facts[ROOT] = str(tmp_path / "home"), str(tmp_path / "root")
    ctx.runner.on(["systemctl", "--user"], prefix=True, stdout="foo.service enabled enabled\n")
    summary, _, short = review_startup(ctx)
    assert summary == "0 personal + 0 system autostart entries, 1 enabled user unit(s)"
    assert short == "0 personal · 0 system · 1 user unit"


# ---------------------------------------------------------------- #102
class PlanOSError(Module):
    id, title, order = "demo.bad", "Bad", 10

    def plan(self, ctx, answers):
        raise PermissionError(13, "Permission denied", "/etc/x")


class After(DemoModule):
    id, title, order = "demo.after", "After", 20

    def questions(self, ctx):
        return []

    def plan(self, ctx, answers):
        return Plan(self.id, [Action("a", "say a", argv=("echo", "a"))])


def test_staged_plan_oserror_fails_the_module_only(make_ctx):
    ctx = make_ctx()
    outcome = StagedFlow(ctx, ui_for(ctx, "y\ny\nn\n"), ok_preflight(ctx)).run([PlanOSError(), After()])
    assert outcome.results[0].status == "failed"
    assert "planning failed: /etc/x: Permission denied" in outcome.results[0].messages[0]
    assert outcome.results[1].module_id == "demo.after"
    assert run_info(ctx.journal.run_id, ctx.journal.entries).status == "failed"


def test_batch_plan_oserror_fails_the_module_only(make_ctx):
    ctx = make_ctx(profile_text='[modules]\n"demo.bad" = true\n"demo.after" = true\n')
    outcome = BatchFlow(ctx, ui_for(ctx, ""), ok_preflight(ctx)).run([PlanOSError(), After()], yes=True)
    assert outcome.results[0].status == "failed" and "permission denied" in outcome.results[0].messages[0].lower()
    assert [m.id for m, _ in outcome.planned] == ["demo.after"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_unreadable_dotfile_target_fails_the_module(make_ctx, tmp_path):
    target = tmp_path / "conf"
    target.write_text("x")
    target.chmod(0)

    class Reader(Module):
        id, title, order = "demo.read", "Reader", 10

        def plan(self, ctx, answers):
            target.read_bytes()
            return Plan(self.id)

    try:
        ctx = make_ctx()
        outcome = StagedFlow(ctx, ui_for(ctx, "y\n"), ok_preflight(ctx)).run([Reader(), After()][:1])
    finally:
        target.chmod(stat.S_IRUSR | stat.S_IWUSR)
    assert outcome.results[0].status == "failed"
    assert "permission denied" in outcome.results[0].messages[0].lower()


class DetectOSError(PlanOSError):
    def detect(self, ctx):
        raise PermissionError(13, "Permission denied", "/proc/x")


def test_detect_oserror_fails_the_module_and_the_run_goes_on(make_ctx):
    ctx = make_ctx()
    outcome = StagedFlow(ctx, ui_for(ctx, "y\ny\nn\n"), ok_preflight(ctx)).run([DetectOSError(), After()])
    assert [r.status for r in outcome.results][0] == "failed" and len(outcome.results) == 2


# ---------------------------------------------------------------- #103
class Interrupt(Exception):
    pass


def test_ctrl_c_before_any_step_is_aborted_not_interrupted(make_ctx):
    ctx = make_ctx()
    ui = ui_for(ctx, "")
    ui.confirm = lambda prompt, default: (_ for _ in ()).throw(KeyboardInterrupt)  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        StagedFlow(ctx, ui, ok_preflight(ctx)).run([DemoModule()])
    recovery.mark_aborted(ctx.journal)
    entries = read_journal(ctx.journal.path)
    assert run_info(ctx.journal.run_id, entries).status == "aborted"
    assert find_interrupted(ctx.paths) is None


def test_ctrl_c_after_a_step_started_stays_interrupted(make_ctx):
    ctx = make_ctx()
    ctx.journal.record("", "run", "started", phase="start", flow="staged", modules=["demo.echo"])
    ctx.journal.record("demo.echo", "say", "started", phase="apply")
    recovery.mark_aborted(ctx.journal)
    assert run_info(ctx.journal.run_id, read_journal(ctx.journal.path)).status == "interrupted"


# ---------------------------------------------------------------- #104
def test_real_runner_unrunnable_program_is_rc_126(tmp_path):
    script = tmp_path / "noexec"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o644)
    res = RealRunner().run([str(script)], mutating=False)
    assert res.returncode == CANNOT_RUN_RC and res.stderr


def test_real_runner_missing_cwd_names_the_folder(tmp_path):
    res = RealRunner().run(["true"], mutating=False, cwd=str(tmp_path / "gone"))
    assert res.returncode == CANNOT_RUN_RC and "no such directory" in res.stderr


def test_read_key_eof_raises(monkeypatch):
    monkeypatch.setattr(keys.os, "read", lambda fd, n: b"")
    with pytest.raises(EOFError):
        keys.read_key(0)


def test_non_utf8_profile_is_a_profile_error(tmp_path):
    path = tmp_path / "p.toml"
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(ProfileError, match="not UTF-8"):
        Profile.load(path)


def test_speed_test_survives_incomplete_read():
    def fetch(url):
        raise http.client.IncompleteRead(b"x")

    res = speed_test(fetch)
    assert res.fatal is False and not res.ok
