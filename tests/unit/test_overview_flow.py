"""Overview flow (D39, v4.3.0 #4): the screen's selection is saved -> every ticked module planned -> ONE summary with
an attention block -> PKGBUILD reviews -> ONE confirmation -> applied in order with no further question. Stale-plan
guard, dry run, Esc, journal flow name ``overview``. FakeRunner + tmp_path only: the real system is never touched."""

from __future__ import annotations

import io
import os

import pytest

from fai_linop.core.errors import UserAbort
from fai_linop.core.flow import OVERVIEW, STALE, OverviewFlow, attention, attention_lines
from fai_linop.core.journal import read_journal
from fai_linop.core.module import Action, Module, Plan
from fai_linop.core.preflight import CheckResult, Preflight
from fai_linop.core.profile import MODULES, Profile
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED, RunState
from fai_linop.optimize.snapshot import SnapshotModule
from fai_linop.recovery.resume import RESUMABLE_FLOWS, find_interrupted
from fai_linop.recovery.runs import list_runs
from fai_linop.ui.menu import ConsoleUI
from fai_linop.ui.overview import OverviewResult
from fai_linop.ui.report import STATUS_STYLE
from helpers import output
from test_aur_review import Builder
from m9kit import bare
from test_end_snapshot import ctx_for


# ------------------------------------------------------------------ kit
def preflight(ctx):
    return Preflight(ctx.runner, ctx.log, disk=lambda: CheckResult("disk", True, "ok"),
                     network=lambda required: CheckResult("network", True, "ok"),
                     sudo=lambda runner: CheckResult("sudo", True, "ok"), speed=None)


class RecordingUI(ConsoleUI):
    """ConsoleUI over scripted answers that records every question and module apply in one event list."""

    def __init__(self, log, answers: str, events: list[str]) -> None:
        super().__init__(log, stream=io.StringIO(answers))
        self.events = events
        self.defaults: list[bool] = []
        self.asking = False

    def confirm(self, prompt, default):
        if not self.asking:  # a yes/no ``ask`` answers through confirm: recorded once, as the ask
            self.events.append(f"confirm:{prompt}")
            self.defaults.append(default)
        return super().confirm(prompt, default)

    def ask(self, question, default):
        self.events.append(f"ask:{question.key}")
        self.asking = True
        try:
            return super().ask(question, default)
        finally:
            self.asking = False


class Step(Module):
    """One plain command; ``extra`` actions are added to its plan (diff, removal, ONE-WAY)."""

    def __init__(self, mid: str, events: list[str], *extra: Action, order: int = 10) -> None:
        self.id, self.title, self.order = mid, mid.title(), order  # type: ignore[misc]
        self.events, self.extra = events, extra

    def plan(self, ctx, answers):
        return Plan(self.id, [Action(f"{self.id}.run", f"run {self.id}", argv=("do", self.id)), *self.extra])

    def apply(self, ctx, plan):
        self.events.append(f"apply:{self.id}")
        return super().apply(ctx, plan)


def zshrc_diff() -> str:
    path = os.path.expanduser("~/.zshrc")
    return f"--- {path}\n+++ {path}\n-old\n+new"


def overwrite() -> Action:
    return Action("zshrc", "write ~/.zshrc", kind="file", argv=("write", "zshrc"), diff=zshrc_diff())


def selection(ctx, *ids: str, started: bool = True, answers=None) -> OverviewResult:
    profile = Profile(ctx.profile.path, ctx.profile.dumps())
    for mid in ids:
        profile.set(MODULES, mid, True)
    return OverviewResult(started, list(ids), dict(answers or {}), profile)


def run(ctx, modules, answers="", events=None, *, sel=None):
    events = events if events is not None else []
    ui = RecordingUI(ctx.log, answers, events)
    sel = sel if sel is not None else selection(ctx, *[m.id for m in modules])
    return OverviewFlow(ctx, ui, preflight(ctx)).run(modules, sel), ui


def did(runner, word):
    return [c.argv for c in runner.executed_mutating if c.argv[:2] == ("do", word)]


# ------------------------------------------------------------------ a) one confirmation, nothing asked while applying
def test_three_modules_one_confirmation_no_question_while_applying(make_ctx, console):
    ctx, events = make_ctx(), []
    modules = [Step("alpha", events, order=1), Step("beta", events, order=2), Step("gamma", events, order=3)]
    outcome, ui = run(ctx, modules, "\n", events)  # Enter = the default (yes: no attention block)
    asked = [e for e in events if e.startswith(("confirm:", "ask:"))]
    assert asked == ["confirm:Apply 3 modules?"]
    first_apply = events.index("apply:alpha")
    assert all(not e.startswith(("confirm:", "ask:")) for e in events[first_apply:])
    assert [e for e in events if e.startswith("apply:")] == ["apply:alpha", "apply:beta", "apply:gamma"]
    assert [r.status for r in outcome.results] == [COMPLETED] * 3 and outcome.exit_code == 0
    text = output(console)
    assert text.index("run alpha") < text.index("run gamma") < text.index("Apply 3 modules?")


# ------------------------------------------------------------------ b) overwrite: diff + attention block, default no
def test_overwrite_shows_the_diff_names_the_file_and_defaults_to_no(make_ctx, console):
    ctx, events = make_ctx(), []
    outcome, ui = run(ctx, [Step("shell", events, overwrite())], "y\n", events)
    text = output(console)
    assert "+new" not in text and "1 line changed" in text  # K-1: one line per file, the full diff with -v
    assert "Attention:" in text and "overwrites 1 file (linop rollback restores it):\n!     ~/.zshrc" in text
    assert text.index("1 line changed") < text.index("Attention:") < text.index("Apply 1 module?")
    assert ui.defaults == [False]
    assert ("write", "zshrc") in [c.argv for c in ctx.runner.executed_mutating]


# ------------------------------------------------------------------ c) empty attention block: default yes
def test_no_attention_block_defaults_to_yes(make_ctx, console):
    ctx, events = make_ctx(), []
    outcome, ui = run(ctx, [Step("alpha", events)], "\n", events)
    assert ui.defaults == [True] and "Attention:" not in output(console)
    assert did(ctx.runner, "alpha")


# ------------------------------------------------------------------ d) package removal named one by one
def test_package_removal_lists_every_name(make_ctx, console):
    ctx, events = make_ctx(), []
    remove = Action("debloat", "remove 2 apps", kind="package", argv=("pkg-remove", "gnome-clocks", "gnome-maps"),
                    removes=("gnome-clocks", "gnome-maps"))
    one_way = Action("omz", "install Oh-My-Zsh", argv=("git", "clone", "omz"), one_way=True)
    ui_events: list[str] = []
    with pytest.raises(UserAbort):  # "no" (the default here): nothing is removed
        run(ctx, [Step("debloat", events, remove, one_way)], "\n", ui_events)
    assert ui_events == ["confirm:Apply 1 module?"] and ctx.runner.executed_mutating == []
    text = output(console)
    assert "removes 2 packages: gnome-clocks, gnome-maps" in text
    assert "one-way: install Oh-My-Zsh" in text
    assert "Apply 1 module? [y/n] (n)" in text  # default no
    assert attention_lines(attention(Plan("x", [remove]))) == [
        "removes 2 packages: gnome-clocks, gnome-maps (not rolled back)"]


# ------------------------------------------------------------------ e) AUR review before the confirmation
def test_aur_step_is_kept_and_its_pkgbuild_asked_before_the_confirmation(make_ctx, console):
    ctx, events, shown = make_ctx(), [], []
    outcome, ui = run(ctx, [Builder(shown)], "y\n\n", events)
    assert events[:2] == ["ask:aur_review_ok", "confirm:Apply 1 module?"]
    assert not [e for e in events[2:] if e.startswith(("confirm:", "ask:"))]
    assert shown == ["fetched"]
    text = output(console)
    assert text.index("pkgname=foo") < text.index("Apply 1 module?")
    argvs = [c.argv for c in ctx.runner.executed_mutating]
    assert ("aur-build", "foo") in argvs and ("pkg-install", "bar") in argvs


def test_aur_review_no_leaves_the_build_out_and_reports_it(make_ctx, console):
    ctx, events, shown = make_ctx(), [], []
    outcome, ui = run(ctx, [Builder(shown)], "\n\n", events)  # review: Enter = no; apply: Enter = yes
    argvs = [c.argv for c in ctx.runner.executed_mutating]
    assert ("aur-build", "foo") not in argvs and ("pkg-install", "bar") in argvs
    (result,) = outcome.results
    assert result.status == COMPLETED and "skipped: foo needs your review" in result.messages
    assert any(e["action"] == "review" and e["status"] == SKIPPED for e in read_journal(ctx.journal.path))


# ------------------------------------------------------------------ f) "no" to the confirmation
def test_no_changes_nothing_and_keeps_the_selection(make_ctx):
    ctx, events = make_ctx(), []
    with pytest.raises(UserAbort):
        run(ctx, [Step("alpha", events), Step("beta", events, order=20)], "n\n", events)
    assert ctx.runner.calls == [] or ctx.runner.executed_mutating == []
    assert not [e for e in events if e.startswith("apply:")]
    saved = Profile.load(ctx.profile.path)
    assert saved.module_enabled("alpha") and saved.module_enabled("beta")


# ------------------------------------------------------------------ g) stale plan: a new overwrite is not applied
class Drifting(Step):
    """The second plan (right before applying) gains an overwrite the summary never showed."""

    def __init__(self, events):
        super().__init__("drift", events)
        self.plans = 0

    def plan(self, ctx, answers):
        self.plans += 1
        plan = super().plan(ctx, answers)
        if self.plans > 1:
            plan.actions.append(overwrite())
        return plan


def test_new_overwrite_after_the_summary_is_not_applied_and_reported(make_ctx, console):
    ctx, events = make_ctx(), []
    module = Drifting(events)
    outcome, ui = run(ctx, [module], "\n", events)
    assert module.plans == 2 and ui.defaults == [True]
    argvs = [c.argv for c in ctx.runner.executed_mutating]
    assert ("write", "zshrc") not in argvs and ("do", "drift") in argvs  # the rest of the module still runs
    (result,) = outcome.results
    assert any(STALE in m and "~/.zshrc" in m for m in result.messages)
    assert STALE in output(console)
    assert [e for e in events if e.startswith(("confirm:", "ask:"))] == ["confirm:Apply 1 module?"]


def test_same_overwrite_planned_again_is_not_stale(make_ctx):
    ctx, events = make_ctx(), []
    outcome, ui = run(ctx, [Step("shell", events, overwrite())], "y\n", events)
    assert outcome.results[0].status == COMPLETED and not any(STALE in m for m in outcome.results[0].messages)


# ------------------------------------------------------------------ h) dry run
def test_dry_run_shows_the_summary_and_changes_nothing(make_ctx, console):
    ctx, events = make_ctx(dry_run=True), []
    before = ctx.profile.path.read_bytes() if ctx.profile.path.exists() else None
    outcome, ui = run(ctx, [Step("alpha", events), Step("shell", events, overwrite(), order=20)], "", events)
    text = output(console)
    assert "run alpha" in text and "1 line changed" in text and "!     ~/.zshrc" in text
    assert "Dry run: nothing was changed" in text
    assert ctx.runner.executed_mutating == [] and not [e for e in events if e.startswith(("confirm:", "apply:"))]
    assert (ctx.profile.path.read_bytes() if ctx.profile.path.exists() else None) == before


# ------------------------------------------------------------------ i) a failing module does not stop the next
def test_failing_module_does_not_stop_the_next_and_is_red(make_ctx, console):
    ctx, events = make_ctx(), []
    ctx.runner.on(["do", "broken"], returncode=1)
    outcome, ui = run(ctx, [Step("broken", events, order=1), Step("after", events, order=2)], "\n", events)
    assert [r.status for r in outcome.results] == [FAILED, COMPLETED]
    assert did(ctx.runner, "after") and outcome.exit_code == 3
    text = output(console)  # v4.3.2 K-3: the ticked rows + one count line + the failed module, no table
    assert "red" in STATUS_STYLE[FAILED] and "✗ Broken" in text and "✓ After" in text
    assert "1 done · 1 failed" in text and "Summary" not in text


# ------------------------------------------------------------------ j) Esc
def test_escape_saves_nothing_and_runs_nothing(make_ctx):
    ctx, events = make_ctx(profile_text='# mine\n[modules]\n"alpha" = false\n'), []
    before = ctx.profile.path.read_bytes()
    sel = selection(ctx, "alpha", started=False)
    outcome, ui = run(ctx, [Step("alpha", events)], "", events, sel=sel)
    assert ctx.profile.path.read_bytes() == before
    assert ctx.runner.calls == [] and events == [] and outcome.exit_code == 0 and outcome.results == []
    assert not ctx.journal.path.exists() or read_journal(ctx.journal.path) == []


# ------------------------------------------------------------------ k) Snapshot after Applications installs Timeshift
class Apps(Step):
    """Installs Timeshift: after it applied, the FakeRunner knows the program."""

    def __init__(self, events, runner):
        super().__init__("apps.install", events, order=500)
        self.runner = runner

    def apply(self, ctx, plan):
        result = super().apply(ctx, plan)
        self.runner.programs["timeshift"] = "/usr/bin/timeshift"
        return result


def test_snapshot_waits_for_applications_and_runs_after_it(make_ctx, tmp_path, console):
    ctx, runner = ctx_for(make_ctx, tmp_path, programs=())
    events: list[str] = []
    snapshot = SnapshotModule()
    assert snapshot.skip_reason(ctx)  # Timeshift is not installed yet
    outcome, ui = run(ctx, [Apps(events, runner), snapshot], "\n", events)
    text = output(console)
    assert "Timeshift will be installed by Applications" in text
    assert text.index("Timeshift will be installed by Applications") < text.index("Apply 2 modules?")
    assert ui.defaults == [True]  # a snapshot is not ONE-WAY: no attention line
    argvs = [bare(c.argv) for c in runner.executed_mutating]
    timeshift = [a for a in argvs if a[:1] == ("timeshift",)]
    assert timeshift and argvs.index(("do", "apps.install")) < argvs.index(timeshift[0])
    assert [r.status for r in outcome.results] == [COMPLETED, COMPLETED]
    assert not any(STALE in m for r in outcome.results for m in r.messages)


def test_snapshot_reports_when_timeshift_did_not_get_installed(make_ctx, tmp_path):
    ctx, runner = ctx_for(make_ctx, tmp_path, programs=())
    events: list[str] = []
    outcome, ui = run(ctx, [Step("apps.install", events, order=500), SnapshotModule()], "\n", events)
    assert not [c for c in runner.executed_mutating if bare(c.argv)[:1] == ("timeshift",)]
    snap = outcome.results[-1]
    assert snap.status == SKIPPED and any("no snapshot" in m for m in snap.messages)


# ------------------------------------------------------------------ l) journal flow name, resume / rollback lists
def test_journal_flow_name_is_overview_and_the_run_is_listed(make_ctx, paths):
    ctx, events = make_ctx(), []
    run(ctx, [Step("alpha", events)], "\n", events)
    entries = read_journal(ctx.journal.path)
    start = next(e for e in entries if e["action"] == "run")
    assert start["flow"] == OVERVIEW == "overview" and start["modules"] == ["alpha"]
    assert RunState.from_entries(entries).completed == ["alpha"]
    (listed,) = [r for r in list_runs(paths) if r.id == ctx.journal.run_id]
    assert listed.flow == "overview" and listed.changed  # `linop rollback` offers it
    assert "overview" in RESUMABLE_FLOWS


class Interrupted(Step):
    def apply(self, ctx, plan):
        raise KeyboardInterrupt


def test_interrupted_overview_run_is_found_by_resume(make_ctx, paths):
    ctx, events = make_ctx(), []
    with pytest.raises(KeyboardInterrupt):
        run(ctx, [Step("alpha", events, order=1), Interrupted("beta", events, order=2)], "\n", events)
    found = find_interrupted(paths)
    assert found is not None and found.id == ctx.journal.run_id and found.flow == "overview"


# ------------------------------------------------------------------ m) recommended Zsh: nothing in the attention block
def test_recommended_zsh_on_an_empty_home_has_no_one_way_attention(make_ctx, console, tmp_path, isolated_home,
                                                                    monkeypatch):
    """K-6 follow-up: Oh-My-Zsh + the default plugins cloned into it are not ONE-WAY, so the recommended Zsh adds no
    attention line and the ONE confirmation defaults to yes."""
    from fai_linop.terminal.zsh import ZshModule
    from test_zsh import USER, context, recommended_profile, zsh_runner

    monkeypatch.setenv("LOGNAME", USER)
    shells = tmp_path / "shells"
    shells.write_text("/bin/sh\n/bin/bash\n/usr/bin/zsh\n")
    monkeypatch.setattr("fai_linop.terminal.ETC_SHELLS", shells)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=recommended_profile(tmp_path))
    events: list[str] = []
    outcome, ui = run(ctx, [ZshModule()], "\n", events)
    text = output(console)
    assert "one-way" not in text.lower() and "Attention:" not in text
    assert ui.defaults == [True] and events.count("confirm:Apply 1 module?") == 1  # no second confirmation
