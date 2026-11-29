"""Hyprland monitors (DSP-005, D18 #2): hyprctl live apply + verify + fallback, then the generated block."""

from __future__ import annotations

import json

from fai_linop.core.runner import FakeRunner
from fai_linop.display import Target
from fai_linop.display.hyprland import HyprlandBackend, block_lines, offline_block, parse_state, rule, rule_name
from fai_linop.display.monitors import MonitorsModule
from fai_linop.dotfiles import deploy as dot_deploy
from fai_linop.dotfiles.substitute import MONITOR_BEGIN, MONITOR_END, Inputs, check
from test_display import EXTERNAL, EXTERNAL_MODES, LAPTOP, LAPTOP_MODES, HyprBus, facts

REPO_CONF = dot_deploy.REPO_ROOT / "configs/hypr/hyprland.conf"
LAYOUT = [{"vendor": "AUO", "product": 0x9A9F, "x": 1920, "y": -260, "scale": 1.0, "primary": True, "name": "laptop"},
          {"vendor": "SAM", "product": 0x7255, "serial": "HNAW600123", "x": 0, "y": 0, "name": "samsung"}]


def deployed_conf(home, block=None):
    """hyprland.conf as desktop.hyprland deploys it (repo + D18 #2 block)."""
    lines = block if block is not None else offline_block(LAYOUT, [LAPTOP, EXTERNAL], "resolution")
    data = dot_deploy.render_dotfile(dot_deploy.get("hyprland"), Inputs(user="arcontest", home=home,
                                                                         monitor_block=lines))
    target = home / ".config/hypr/hyprland.conf"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def hypr_ctx(make_ctx, *, bus=None, profile="", dry_run=False):
    bus = bus or HyprBus.owner()
    runner = bus.attach(FakeRunner(programs={"sudo": "/usr/bin/sudo"}))
    ctx = make_ctx(runner=runner, profile_text=profile, dry_run=dry_run)
    ctx.facts["system"] = facts("hyprland", dbus=False)
    return ctx, bus


def block_of(text: str) -> list[str]:
    lines = text.splitlines()
    return lines[lines.index(MONITOR_BEGIN) + 1:lines.index(MONITOR_END)]


# ------------------------------------------------------------------ parsing / rules
def test_parse_hyprctl_monitors():
    raw = json.loads(HyprBus.owner().respond(("hyprctl", "monitors", "all", "-j")).stdout)
    raw[0]["description"] += " (eDP-1)"
    raw.append({"name": "DP-2", "description": "", "disabled": True, "width": 0, "height": 0, "refreshRate": 0,
                "availableModes": ["1920x1080@60.00Hz", "garbage"]})
    state = parse_state(json.dumps(raw))
    edp = state.output("eDP-1")
    assert edp.description == "AU Optronics 0x9A9F" and edp.primary is None
    assert edp.current.text == "2560x1600@60" and len(edp.modes) == len(LAPTOP_MODES)
    dp2 = state.output("DP-2")
    assert not dp2.enabled and dp2.current is None and len(dp2.modes) == 1


def test_rules_use_identity_descriptions():
    t = Target("eDP-1", LAPTOP_MODES[1], 1920, -260, 1.25, 1)
    assert rule(t) == "eDP-1,2560x1600@165.00,1920x-260,1.25,transform,1"
    assert rule(Target("HDMI-A-1", None), "desc:Samsung X") == "desc:Samsung X,disable"
    assert rule_name("eDP-1", "AU Optronics 0x9A9F") == "desc:AU Optronics 0x9A9F"
    assert rule_name("eDP-1", "Bad, Name") == "eDP-1" and rule_name("eDP-1", "") == "eDP-1"


def test_offline_block_uses_hyprland_keywords_never_modes():
    office = {"vendor": "DEL", "product": 1, "name": "office"}
    lines = offline_block(LAYOUT + [office], [LAPTOP, EXTERNAL], "resolution")
    assert "monitor=eDP-1,highres,1920x-260,1" in lines and "monitor=HDMI-A-1,highres,0x0,1" in lines
    assert "# office: not connected" in lines and lines[-1] == "monitor=,highres,auto,1"
    assert offline_block([], [], "refresh")[-1] == "monitor=,highrr,auto,1"
    off = offline_block([dict(LAYOUT[1], enabled=False)], [EXTERNAL], "resolution")
    assert "monitor=HDMI-A-1,disable" in off
    assert not any("@" in line for line in lines)


def test_block_lines_for_a_verified_configuration():
    state = parse_state(HyprBus.owner().respond(("hyprctl", "monitors", "all", "-j")).stdout)
    lines = block_lines([Target("eDP-1", LAPTOP_MODES[1], 1920, 0, 1.0)], state, "resolution")
    assert "monitor=desc:AU Optronics 0x9A9F,2560x1600@165.00,1920x0,1" in lines


# ------------------------------------------------------------------ the module inside Hyprland
def test_live_apply_then_block_written_only_between_the_markers(make_ctx, isolated_home):
    conf = deployed_conf(isolated_home)
    entries = "".join(f"[[display.monitors]]\nvendor = \"{e['vendor']}\"\nproduct = {e['product']}\n"
                      f"serial = \"{e.get('serial', '')}\"\nx = {e['x']}\ny = {e['y']}\n" for e in LAYOUT)
    ctx, bus = hypr_ctx(make_ctx, profile="[display]\n" + entries)
    module = MonitorsModule()
    answers = module.default_answers(ctx)
    assert not [p for p in module.validate(ctx, answers) if p.blocking]
    plan = module.plan(ctx, answers)
    assert [a.id for a in plan.actions] == ["display:apply", "file:hyprland-monitors"]
    assert plan.actions[1].diff  # the block's diff is shown before anything is written (D10)
    result = module.apply(ctx, plan)
    assert result.status == "completed", result.messages
    assert all(c.ok for c in module.verify(ctx, plan))
    assert "eDP-1,2560x1600@165.00,1920x-260,1" in bus.keywords
    text = conf.read_text()
    block = block_of(text)
    assert "monitor=desc:AU Optronics 0x9A9F,2560x1600@165.00,1920x-260,1" in block
    assert "monitor=desc:Samsung Electric Company Odyssey HNAW600123,2560x1440@60.00,0x0,1" in block
    assert check("hyprland", REPO_CONF.read_bytes(), conf.read_bytes()) == []  # only D18 #2 differs from the repo


def test_fallback_mode_lands_in_the_block(make_ctx, isolated_home):
    conf = deployed_conf(isolated_home)
    ctx, bus = hypr_ctx(make_ctx, bus=HyprBus.owner(dead={"2560x1440@60.00"}))
    module = MonitorsModule()
    plan = module.plan(ctx, module.default_answers(ctx))
    result = module.apply(ctx, plan)
    assert result.status == "completed", result.messages
    assert bus.outputs["HDMI-A-1"]["current"] == (1920, 1080, 180.0)
    assert any(",1920x1080@180.00," in line for line in block_of(conf.read_text()))


def test_conf_without_markers_is_not_touched(make_ctx, isolated_home):
    conf = isolated_home / ".config/hypr/hyprland.conf"
    conf.parent.mkdir(parents=True)
    conf.write_text("monitor=,preferred,auto,1\n")
    ctx, _ = hypr_ctx(make_ctx)
    module = MonitorsModule()
    plan = module.plan(ctx, module.default_answers(ctx))
    assert "file:hyprland-monitors" not in [a.id for a in plan.actions]
    assert any("this session only" in n for n in plan.notes)
    module.apply(ctx, plan)
    assert conf.read_text() == "monitor=,preferred,auto,1\n"


def test_rollback_restores_conf_and_live_layout(make_ctx, isolated_home):
    conf = deployed_conf(isolated_home)
    before = conf.read_bytes()
    ctx, bus = hypr_ctx(make_ctx)
    module = MonitorsModule()
    plan = module.plan(ctx, module.default_answers(ctx))
    module.apply(ctx, plan)
    assert conf.read_bytes() != before
    result = module.rollback(ctx, ctx.journal.entries)
    assert result.status == "completed", result.messages
    assert conf.read_bytes() == before
    assert bus.outputs["eDP-1"]["current"] == (2560, 1600, 60.0) and bus.outputs["eDP-1"]["x"] == 1920


def test_hyprland_backend_contract():
    backend = HyprlandBackend()
    assert not backend.persists_itself and backend.recovery
    assert backend.supports({"system": facts("hyprland", dbus=False)})
    assert backend.available(FakeRunner()) and not backend.available(FakeRunner(programs={"hyprctl": "/x"}))
    assert "disables every monitor" in backend.apply(FakeRunner(), None, [Target("eDP-1", None)], persistent=False)
    assert EXTERNAL_MODES  # the kit's modes are data of the tests, not constants of the product
