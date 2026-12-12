"""v4.1.1 405: optimisation / cleanup / review ask one question per module; the profile picks the steps, each
step has one purpose line, read-only reports are not counted as changes, Bluetooth leaves a default alone."""

from __future__ import annotations

import pytest

from fai_linop.core.module import Action, Plan
from fai_linop.debloat.review import ReviewModule
from fai_linop.optimize import catalog
from fai_linop.optimize.cleanup import CleanupModule
from fai_linop.optimize.steps import StepsModule
from fai_linop.ui.report import plan_count
from m9kit import m9_ctx, put, root_of, unit_states
from seckit import ids, notes

REVIEW_IDS = ["review.packages", "review.optional", "review.services", "review.startup"]
REVIEW_KEYS = [i.split(".")[1] for i in REVIEW_IDS]
UNIT = "bluetooth.service"
BLUEZ_DEFAULT = """[Policy]
# AutoEnable defines option to enable all controllers when they are found.
# This includes adapters present on start as well as adapters that are plugged
# in later on. Defaults to
# 'true'.
#AutoEnable=true
"""


@pytest.mark.parametrize("module", [StepsModule(), CleanupModule(), ReviewModule()], ids=lambda m: m.id)
def test_no_question_per_step(module, make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path)
    assert module.questions(ctx) == []
    assert module.default_answers(ctx) == {}


def test_empty_profile_plans_the_defaults(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    unit_states(runner, files=("fstrim.timer",))
    planned = ids(StepsModule().plan(ctx, {}))
    assert {"trim.enable", "journald.file", "report.boot", "report.memory"} <= set(planned)
    assert "report.network" not in planned  # default = false
    assert ids(ReviewModule().plan(ctx, {})) == REVIEW_IDS
    assert "cleanup.cache" in ids(CleanupModule().plan(ctx, {}))


def test_step_turned_off_in_the_profile_is_not_planned(make_ctx, tmp_path):
    profile = ('["optimize.steps"]\ntrim = false\nnetwork = true\n'
               '["optimize.cleanup"]\ncache = false\n'
               '["debloat.review"]\nservices = false\n')
    ctx, runner = m9_ctx(make_ctx, tmp_path, profile=profile)
    unit_states(runner, files=("fstrim.timer",))
    planned = ids(StepsModule().plan(ctx, {}))
    assert "trim.enable" not in planned and "report.network" in planned
    assert "cleanup.cache" not in ids(CleanupModule().plan(ctx, {}))
    assert ids(ReviewModule().plan(ctx, {})) == [i for i in REVIEW_IDS if i != "review.services"]


def test_every_item_has_a_short_purpose():
    for item in catalog.load().values():
        assert item.short.strip() and len(item.short) <= 70, item.id


def test_plan_line_is_title_purpose_and_level(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    unit_states(runner, files=("fstrim.timer",))
    action = StepsModule().plan(ctx, {}).actions[0]
    item = catalog.load()["trim"]
    assert action.description == f"{item.title}: {item.short} [Safe]"
    assert f"why: {item.why}" in action.details  # the long explanation stays in -v


def test_read_only_steps_are_not_counted_as_changes():
    change, report = Action("a", "a"), Action("r", "r", kind="report", mutating=False)
    assert plan_count(Plan("m", [change, change, report])) == "2 change(s), 1 report(s)"
    assert plan_count(Plan("m", [change])) == "1 change(s)"
    assert plan_count(Plan("m", [report])) == "1 report(s)"


def bluetooth_plan(make_ctx, tmp_path, conf, *, running=True):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    unit_states(runner, enabled=(UNIT,) if running else (), active=(UNIT,) if running else ())
    (root_of(ctx) / "sys/class/bluetooth/hci0").mkdir(parents=True)
    put(root_of(ctx), "/etc/bluetooth/main.conf", conf)
    only = {item.id: item.id == "bluetooth" for item in StepsModule().items()}
    only.update({key: False for key in REVIEW_KEYS})  # the reviews optimize.steps runs since K-8
    return StepsModule().plan(ctx, only)


def test_bluetooth_default_true_in_the_comment_changes_nothing(make_ctx, tmp_path):
    plan = bluetooth_plan(make_ctx, tmp_path, BLUEZ_DEFAULT)
    assert plan.empty and "Bluetooth AutoEnable: already the default" in notes(plan)


def test_bluetooth_default_still_enables_a_stopped_service(make_ctx, tmp_path):
    plan = bluetooth_plan(make_ctx, tmp_path, BLUEZ_DEFAULT, running=False)
    assert ids(plan) == ["bluetooth.enable"]


def test_bluetooth_active_false_is_set_to_true(make_ctx, tmp_path):
    plan = bluetooth_plan(make_ctx, tmp_path, BLUEZ_DEFAULT + "AutoEnable=false\n")
    assert ids(plan) == ["bluetooth.file"]
    assert "AutoEnable=true\n" in plan.actions[0].content and "AutoEnable=false" not in plan.actions[0].content
