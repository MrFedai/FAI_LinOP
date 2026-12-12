"""V431 #1 (K-1, owner 2026-12-12): in the overview flow (D39) the one shared Flathub yes (D38 g) is asked at the
summary stage, after the summary and before the ONE confirmation — also when the Applications row was never opened.
Yes -> saved in the profile, the waiting modules planned again (Flathub remote + Flatpak installs), applied without
the stale-plan guard dropping them. No -> nothing added, the report names what was skipped, the profile is unchanged.
Asked once for every module; never when already allowed or when nothing waits; never in a dry run (like the PKGBUILD
reviews). FakeRunner + tmp_path only: the real system is never touched."""

from __future__ import annotations

import pytest
from m9kit import bare
from test_apps_module import profile as apps_profile
from test_apps_module import setup
from test_overview_flow import run

from fai_linop.core.flow import STALE, flathub_prompt
from fai_linop.core.journal import read_journal
from fai_linop.core.module import Module, Plan
from fai_linop.core.profile import Profile, approved_repos
from fai_linop.core.state import COMPLETED, SKIPPED
from fai_linop.fonts.manager import package_manager
from helpers import output

PLANIFY, CLAPGREP = "io.github.alainm23.planify", "de.leopoldluley.Clapgrep"  # Flatpak-only on Arch (packages.toml)
NAMES = "clapgrep, planify"  # the queue is sorted (APP-018)
DECLINED = f"skipped: Flathub not approved — {NAMES}"
# the staged / batch notes for a missing Flathub yes: the overview question says it, they are not printed before it
TWICE = ("Flathub not approved", "needs your yes to Flathub", "choose 'Applications'", "(flathub)", CLAPGREP, PLANIFY)


class FlatUser(Module):
    """Another module whose packages fall back to Flatpak: it reads the same shared yes (D38 g)."""

    def __init__(self, mid: str, pids: tuple[str, ...], order: int = 900) -> None:
        self.id, self.title, self.order = mid, mid.title(), order  # type: ignore[misc]
        self.pids = pids

    def plan(self, ctx, answers):
        pkg = package_manager(ctx).plan_install(list(self.pids), module_id=self.id)
        return Plan(self.id, list(pkg.actions), list(pkg.notes))


def flat_ctx(make_ctx, tmp_path, *, extra=("planify", "clapgrep"), approved=None, dry_run=False):
    """Arch, Applications with Flatpak-only apps in the saved selection; the screen never opened its row."""
    module, ctx, runner = setup(make_ctx, tmp_path, text=apps_profile(["base"], extra=list(extra), approved=approved),
                                dry_run=dry_run)
    ctx.facts["package_manager"].approvals = lambda: approved_repos(ctx.profile)  # what package_manager(ctx) wires
    return module, ctx, runner


def asked(events):
    return [e for e in events if e.startswith(("confirm:", "ask:"))]


def executed(runner):
    return [bare(c.argv) for c in runner.executed_mutating]


def flatpak_steps(runner):
    return [a for a in executed(runner) if a[:1] == ("flatpak",)]


@pytest.mark.parametrize("verbose", [False, True])  # -v prints the notes too: still none before the question
def test_one_flathub_question_after_the_summary_before_the_confirmation_yes(make_ctx, tmp_path, console, verbose):
    module, ctx, runner = flat_ctx(make_ctx, tmp_path)
    ctx.verbose = verbose
    events: list[str] = []
    outcome, ui = run(ctx, [module], "y\n\n", events)
    assert flathub_prompt(2) == "Add Flathub for 2 apps?" and len(flathub_prompt(2)) <= 50
    assert asked(events) == ["confirm:Add Flathub for 2 apps?", "confirm:Apply 1 module?"]
    assert ui.defaults == [False, True]  # Flathub: default no (D38 g); apply: no attention block -> yes
    text = output(console)
    detail = f"Flathub (Flatpak apps) is needed for: {NAMES}"
    assert text.index("Install") < text.index(detail) < text.index("Add Flathub") < text.index("Apply 1 module?")
    before = text[:text.index(detail)]
    assert not [w for w in TWICE if w in before]  # no "skipped" note contradicts the question (V431 #1 fix)
    steps = flatpak_steps(runner)
    assert any("remote-add" in a and "flathub" in a for a in steps)
    assert any(PLANIFY in a for a in steps) and any(CLAPGREP in a for a in steps)
    (result,) = outcome.results
    assert not any(STALE in m for m in result.messages)  # the new steps were in the summary's plan
    assert approved_repos(Profile.load(ctx.profile.path)) == ["flathub"]
    assert any(e["action"] == "flathub" and e["status"] == COMPLETED for e in read_journal(ctx.journal.path))


def test_no_adds_nothing_reports_the_names_and_keeps_the_profile(make_ctx, tmp_path, console):
    module, ctx, runner = flat_ctx(make_ctx, tmp_path)
    events: list[str] = []
    outcome, ui = run(ctx, [module], "n\n\n", events)
    assert asked(events) == ["confirm:Add Flathub for 2 apps?", "confirm:Apply 1 module?"]
    text = output(console)  # the flow prints the report after applying
    question = text.index("Add Flathub")
    assert not [w for w in TWICE if w in text[:question]]  # the summary does not say it before the question
    assert DECLINED in text[question:]  # the report after the "no" names them (same short ids as the question)
    assert flatpak_steps(runner) == []
    assert any(a[:1] == ("pacman",) for a in executed(runner))  # native installs go on
    (result,) = outcome.results
    assert DECLINED in result.messages
    assert approved_repos(Profile.load(ctx.profile.path)) == []
    assert any(e["action"] == "flathub" and e["status"] == SKIPPED for e in read_journal(ctx.journal.path))


def test_not_asked_when_flathub_is_already_allowed(make_ctx, tmp_path):
    module, ctx, runner = flat_ctx(make_ctx, tmp_path, approved=["flathub"])
    events: list[str] = []
    run(ctx, [module], "\n", events)
    assert asked(events) == ["confirm:Apply 1 module?"]
    assert any(PLANIFY in a for a in flatpak_steps(runner))


def test_not_asked_when_nothing_needs_flatpak(make_ctx, tmp_path):
    module, ctx, runner = flat_ctx(make_ctx, tmp_path, extra=())
    events: list[str] = []
    run(ctx, [module], "\n", events)
    assert asked(events) == ["confirm:Apply 1 module?"]
    assert flatpak_steps(runner) == []


def test_two_modules_waiting_for_flathub_share_one_question(make_ctx, tmp_path):
    module, ctx, runner = flat_ctx(make_ctx, tmp_path)
    other = FlatUser("extra.flat", ("planify",))
    events: list[str] = []
    outcome, ui = run(ctx, [module, other], "y\n\n", events)
    assert asked(events) == ["confirm:Add Flathub for 2 apps?", "confirm:Apply 2 modules?"]  # planify named once
    entry = next(e for e in read_journal(ctx.journal.path) if e["action"] == "flathub")
    assert set(entry["modules"]) == {"apps.install", "extra.flat"}
    assert {r.module_id: r.status for r in outcome.results}["extra.flat"] == COMPLETED


def test_module_with_only_flatpak_steps_joins_the_run_after_a_yes(make_ctx, tmp_path):
    _, ctx, runner = flat_ctx(make_ctx, tmp_path)
    events: list[str] = []
    outcome, ui = run(ctx, [FlatUser("extra.flat", ("planify",))], "y\n\n", events)
    assert asked(events) == ["confirm:Add Flathub for 1 app?", "confirm:Apply 1 module?"]
    assert any(PLANIFY in a for a in flatpak_steps(runner))
    assert [r.status for r in outcome.results] == [COMPLETED]


def test_module_with_only_flatpak_steps_is_reported_skipped_after_a_no(make_ctx, tmp_path):
    _, ctx, runner = flat_ctx(make_ctx, tmp_path)
    events: list[str] = []
    outcome, ui = run(ctx, [FlatUser("extra.flat", ("planify",))], "n\n", events)
    assert asked(events) == ["confirm:Add Flathub for 1 app?"]  # nothing left to apply: no confirmation
    (result,) = outcome.results
    assert result.status == SKIPPED and result.messages == ["skipped: Flathub not approved — planify"]
    assert runner.executed_mutating == []


def test_dry_run_does_not_ask_and_names_what_waits(make_ctx, tmp_path, console):
    module, ctx, runner = flat_ctx(make_ctx, tmp_path, dry_run=True)
    before = ctx.profile.path.read_bytes()
    events: list[str] = []
    run(ctx, [module], "", events)
    assert asked(events) == []
    assert runner.executed_mutating == []
    text = output(console)
    assert f"Flathub needs your yes for {NAMES}: asked before applying" in text
    assert text.count("Flathub") == 1 and not [w for w in TWICE if w in text]  # one line, no contradicting note
    assert "Dry run: nothing was changed" in text
    assert approved_repos(Profile.load(ctx.profile.path)) == [] and ctx.profile.path.read_bytes() == before


def test_staged_and_batch_notes_are_unchanged(make_ctx, tmp_path):
    """`linop -m` / `linop apply` / `linop plan` keep the module's own Flathub notes (only the overview leaves them)."""
    module, ctx, runner = flat_ctx(make_ctx, tmp_path)
    plan = module.plan(ctx, module.default_answers(ctx))
    assert f"skipped: Flathub not approved — {CLAPGREP}, {PLANIFY}" in plan.notes  # its text as before (Flatpak ids)
    assert any("choose 'Applications'" in n for n in plan.notes)
