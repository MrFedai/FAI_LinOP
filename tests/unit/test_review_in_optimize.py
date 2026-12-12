"""v4.2.0 K-8 (owner 2026-12-12, D38 h): "Review packages and services?" is no longer asked; the four read-only reviews
are report steps of ``optimize.steps``. ``linop -m review`` and the debloat menu entry keep ``debloat.review``; the
profile's ``["debloat.review"] <review> = false`` still turns one off. FakeRunner + tmp_path only."""

from __future__ import annotations

import io
import tomllib

from fai_linop.cli import pick_modules
from fai_linop.core.flow import StagedFlow
from fai_linop.core.profile import validate_profile
from fai_linop.core.registry import default_registry
from fai_linop.debloat.review import ReviewModule
from fai_linop.optimize.steps import StepsModule
from fai_linop.ui.menu import ConsoleUI
from helpers import output
from m5kit import run
from m9kit import m9_ctx, mutating_argvs, unit_states
from seckit import ids
from test_short_questions import preflight

REVIEW_IDS = ["review.packages", "review.optional", "review.services", "review.startup"]


def test_review_is_not_in_the_full_run_but_stays_runnable():
    registry = default_registry()
    flow = [m.id for m in registry.flow()]
    assert "debloat.review" not in flow and {"debloat.gnome", "optimize.steps"} <= set(flow)
    assert [m.id for m in pick_modules(registry, "review")] == ["debloat.review"]
    assert "debloat.review" in [m.id for m in registry.for_menu("debloat")]


def test_optimize_plans_the_four_reviews_read_only(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    unit_states(runner, files=("fstrim.timer",))
    plan = StepsModule().plan(ctx, {})
    planned = ids(plan)
    assert planned[-4:] == REVIEW_IDS and "report.boot" in planned
    assert planned.index("report.memory") < planned.index("review.packages")  # after its own reports
    reviews = [a for a in plan.actions if a.id in REVIEW_IDS]
    assert all(not a.mutating and a.kind == "report" for a in reviews)
    assert "package / service review" in StepsModule.summary


def test_profile_key_turns_one_review_off_and_old_answer_is_ignored(make_ctx, tmp_path):
    profile = '[modules]\n"debloat.review" = true\n["debloat.review"]\nservices = false\n'
    assert validate_profile(tomllib.loads(profile)) == []
    ctx, runner = m9_ctx(make_ctx, tmp_path, profile=profile)
    unit_states(runner, files=("fstrim.timer",))
    planned = ids(StepsModule().plan(ctx, {}))
    assert "review.services" not in planned and {"review.packages", "review.startup"} <= set(planned)


def test_staged_run_does_not_ask_and_no_to_optimize_runs_no_review(make_ctx, tmp_path, console):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    modules = [m for m in default_registry().flow() if m.id in ("debloat.gnome", "optimize.steps")]
    ui = ConsoleUI(ctx.log, stream=io.StringIO("n\n" * 5))
    StagedFlow(ctx, ui, preflight(ctx)).run(modules)
    text = output(console)
    assert "Review packages and services" not in text and "Optimize the system?" in text
    assert not [e for e in ctx.journal.entries if str(e.get("action", "")).startswith("review.")]


def test_review_alone_gives_the_same_four_lines_and_changes_nothing(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    runner.on(["pacman", "-Qqett"], stdout="vlc\n")
    plan, result, _ = run(ReviewModule(), ctx)
    assert ids(plan) == REVIEW_IDS and not plan.mutating
    assert [a.description for a in plan.actions] == [
        a.description for a in StepsModule().plan(ctx, {}).actions if a.id in REVIEW_IDS]
    assert mutating_argvs(runner) == []  # only queries: nothing removed, disabled or changed
    assert all(not c.mutating for c in runner.calls)
