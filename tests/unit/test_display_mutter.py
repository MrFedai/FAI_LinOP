"""GNOME monitors through Mutter DisplayConfig (DSP-004, DSP-002/003/006/009) — FakeRunner only, never a real bus."""

from __future__ import annotations

import json

import pytest

from fai_linop.core.errors import PlanError
from fai_linop.core.profile import Profile
from fai_linop.core.runner import FakeRunner
from fai_linop.display import Target
from fai_linop.display.monitors import MonitorsModule
from fai_linop.display.mutter import DEST, MutterBackend, apply_argv, parse_state
from test_display import EXTERNAL, EXTERNAL_MODES, LAPTOP, LAPTOP_MODES, MutterBus, edid_monitor, facts


def calls(runner):
    """busctl calls in order: 'Get' or 'Apply:<method>'."""
    out = []
    for c in runner.calls:
        if c.argv[0] != "busctl":
            continue
        if "GetCurrentState" in c.argv:
            out.append("Get")
        else:
            i = c.argv.index("ApplyMonitorsConfig")
            out.append(f"Apply:{c.argv[i + 3]}")
    return out


def gnome_ctx(make_ctx, *, bus=None, profile="", dry_run=False, monitors=(LAPTOP, EXTERNAL), programs=None):
    bus = bus or MutterBus.owner()
    runner = bus.attach(FakeRunner(programs=programs if programs is not None else {"sudo": "/usr/bin/sudo"}))
    ctx = make_ctx(runner=runner, profile_text=profile, dry_run=dry_run)
    ctx.facts["system"] = facts("gnome", monitors=monitors)
    return ctx, bus


def full_run(module, ctx):
    answers = module.default_answers(ctx)
    assert not [p for p in module.validate(ctx, answers) if p.blocking]
    plan = module.plan(ctx, answers)
    result = module.apply(ctx, plan)
    return plan, result, module.verify(ctx, plan)


# ------------------------------------------------------------------ parsing / argv
def test_parse_get_current_state():
    state = parse_state(MutterBus.owner().state_json())
    assert state.serial == 1
    edp = state.output("eDP-1")
    assert edp.enabled and edp.primary and edp.vendor == "AUO" and (edp.x, edp.y) == (1920, 0)
    assert edp.current.text == "2560x1600@60" and len(edp.modes) == len(LAPTOP_MODES)
    assert edp.modes[0].preferred and edp.modes[0].scales == (1.0, 1.25, 1.5, 2.0)


def test_parse_errors_are_display_errors():
    from fai_linop.display import DisplayError

    with pytest.raises(DisplayError):
        parse_state("{}")
    with pytest.raises(DisplayError):
        parse_state("not json")


def test_apply_argv_counts_and_options_end():
    t = [Target("eDP-1", LAPTOP_MODES[1], 1920, -260, 1.25, 0, True), Target("HDMI-A-1", None)]
    argv = apply_argv(9, t, 1)
    i = argv.index("--")
    assert argv[:i] == ["busctl", "--user", "call"] and argv[i + 1] == DEST  # "-260" can never be an option
    assert argv[i + 4:] == ["ApplyMonitorsConfig", "uua(iiduba(ssa{sv}))a{sv}", "9", "1", "1",
                            "1920", "-260", "1.25", "0", "true", "1", "eDP-1", LAPTOP_MODES[1].id, "0", "0"]


# ------------------------------------------------------------------ the module on GNOME
def test_first_run_applies_max_modes_temporarily_then_persistently_and_records_identities(make_ctx, paths,
                                                                                          isolated_home):
    xml = isolated_home / ".config" / "monitors.xml"
    xml.parent.mkdir(parents=True, exist_ok=True)
    xml.write_text("<monitors version='2'/>\n")
    ctx, bus = gnome_ctx(make_ctx)
    module = MonitorsModule()
    plan, result, checks = full_run(module, ctx)

    assert [a.id for a in plan.actions] == ["profile:monitors", "display:apply"]
    apply_line = plan.actions[1].description
    assert "2560x1600@60 → 2560x1600@165" in apply_line and "1920x1080@60 → 2560x1440@60" in apply_line
    assert any(n.startswith("recovery:") and "TEMPORARILY" in n for n in plan.notes)
    assert result.status == "completed", result.messages
    assert all(c.ok for c in checks), [c for c in checks if not c.ok]
    # the Mutter call sequence: plan read, previous-state read, temporary + read back, persistent + read, verify read
    assert calls(ctx.runner) == ["Get", "Get", "Get", "Apply:1", "Get", "Get", "Apply:2", "Get", "Get"]
    assert bus.outputs["eDP-1"]["current"] == LAPTOP_MODES[1].id

    saved = Profile.load(paths.default_profile).setting("display", "monitors")
    assert [(m["vendor"], m["product"]) for m in saved] == [("AUO", 0x9A9F), ("SAM", 0x7255)]
    assert "eDP" not in json.dumps(saved) and "HDMI" not in json.dumps(saved) and "@" not in json.dumps(saved)
    assert Profile.load(paths.default_profile).validate() == []

    previous = next(e for e in ctx.journal.entries if e["action"] == "display:previous")
    assert previous["previous"][0]["width"] == 2560 and previous["previous"][0]["refresh"] == 60.0
    assert previous["monitors_xml"] and open(previous["monitors_xml"]).read() == "<monitors version='2'/>\n"


def test_second_run_is_idempotent(make_ctx, paths):
    ctx, bus = gnome_ctx(make_ctx)
    module = MonitorsModule()
    full_run(module, ctx)
    again = make_ctx(runner=ctx.runner, profile_text=paths.default_profile.read_text())
    again.facts["system"] = ctx.facts["system"]
    plan = module.plan(again, module.default_answers(again))
    assert plan.empty, [a.description for a in plan.actions]
    assert "every monitor already runs its best mode and the profile layout" in plan.notes


def test_fallback_is_reported_and_no_mode_is_stored(make_ctx, paths):
    bus = MutterBus.owner(dead={EXTERNAL_MODES[3].id})  # the 2560x1440 mode never comes up on this cable
    ctx, _ = gnome_ctx(make_ctx, bus=bus)
    plan, result, checks = full_run(MonitorsModule(), ctx)
    assert result.status == "completed" and all(c.ok for c in checks)
    assert bus.outputs["HDMI-A-1"]["current"] == EXTERNAL_MODES[1].id  # next best: 1920x1080@180
    res = next(e for e in ctx.journal.entries if e["action"] == "display:result")
    assert res["attempts"] == 2 and any("did not become active" in m for m in res["messages"])
    assert "180" not in paths.default_profile.read_text()


def test_refresh_first_answer_is_saved_as_the_tie_break(make_ctx):
    ctx, bus = gnome_ctx(make_ctx, profile='[display]\ntie_break = "refresh"\n')
    full_run(MonitorsModule(), ctx)
    assert bus.outputs["HDMI-A-1"]["current"] == EXTERNAL_MODES[1].id  # 180 Hz wins over 2560x1440@60


def test_dry_run_changes_nothing(make_ctx, paths):
    ctx, bus = gnome_ctx(make_ctx, dry_run=True)
    plan, result, checks = full_run(MonitorsModule(), ctx)
    assert plan.actions and result.status == "completed" and checks == []
    assert bus.applied == [] and ctx.runner.executed_mutating == []
    assert not paths.default_profile.exists() and not paths.runs_dir.exists()


def test_rollback_reapplies_the_previous_layout(make_ctx):
    ctx, bus = gnome_ctx(make_ctx)
    module = MonitorsModule()
    full_run(module, ctx)
    result = module.rollback(ctx, ctx.journal.entries)
    assert result.status == "completed", result.messages
    assert bus.outputs["eDP-1"]["current"] == LAPTOP_MODES[0].id
    assert bus.outputs["HDMI-A-1"]["current"] == EXTERNAL_MODES[0].id
    assert (bus.outputs["eDP-1"]["x"], bus.outputs["HDMI-A-1"]["x"]) == (1920, 0)
    assert [a["method"] for a in bus.applied][-2:] == [1, 2]


def test_rollback_without_mutter_restores_monitors_xml(make_ctx, isolated_home):
    xml = isolated_home / ".config" / "monitors.xml"
    xml.parent.mkdir(parents=True, exist_ok=True)
    xml.write_text("old layout\n")
    ctx, bus = gnome_ctx(make_ctx)
    module = MonitorsModule()
    full_run(module, ctx)
    xml.write_text("new layout written by Mutter\n")
    ctx.runner.on(["busctl"], prefix=True, returncode=1, stderr="no session bus")
    result = module.rollback(ctx, ctx.journal.entries)
    assert "restore:monitors.xml" in result.done and xml.read_text() == "old layout\n"
    assert any("next login" in m for m in result.messages)


def test_rollback_with_nothing_recorded(make_ctx):
    ctx, _ = gnome_ctx(make_ctx)
    assert MonitorsModule().rollback(ctx, []).status == "skipped"


# ------------------------------------------------------------------ validate / errors
def test_validate_reports_unsupported_sessions(make_ctx):
    ctx, _ = gnome_ctx(make_ctx)
    module = MonitorsModule()
    ctx.facts["system"] = facts("sway")
    message = module.validate(ctx, {})[0].message
    assert "no display back-end" in message and "sway" in message and "kscreen-doctor" in message
    assert "xrandr" in message
    ctx.facts["system"] = facts("gnome")
    ctx.runner.programs.pop("busctl")
    assert "busctl" in module.validate(ctx, {})[0].message
    ctx.runner.programs["busctl"] = "/usr/bin/busctl"
    ctx.facts["system"] = facts("gnome", monitors=())
    problems = module.validate(ctx, {})
    assert problems and not problems[0].blocking and "EDID identity" in problems[0].message


def test_unreachable_mutter_is_a_planning_error(make_ctx):
    ctx, _ = gnome_ctx(make_ctx)
    ctx.runner.on(["busctl"], prefix=True, returncode=1, stderr="Failed to connect to bus")
    with pytest.raises(PlanError, match="not reachable"):
        MonitorsModule().plan(ctx, {"tie_break": "resolution"})


def test_unidentified_monitor_is_never_recorded(make_ctx, paths):
    ctx, bus = gnome_ctx(make_ctx, monitors=(LAPTOP,))  # HDMI-A-1 without a readable EDID
    plan, result, _ = full_run(MonitorsModule(), ctx)
    assert any("HDMI-A-1" in n and "no usable EDID identity" in n for n in plan.notes)
    saved = Profile.load(paths.default_profile).setting("display", "monitors")
    assert [m["vendor"] for m in saved] == ["AUO"]
    assert bus.outputs["HDMI-A-1"]["current"] == EXTERNAL_MODES[0].id  # left as it was


def test_backend_contract_object():
    backend = MutterBackend()
    assert backend.persists_itself and backend.recovery and backend.name == "mutter"
    assert not backend.supports({"system": facts("hyprland")})
    other = edid_monitor("DP-1", "DEL", 1)
    assert backend.supports({"system": facts("gnome", monitors=(other,))})
