"""kscreen back-end (DSP-007): ``kscreen-doctor -j`` parser (Plasma 6 priority / Plasma 5 primary), ``to_state`` /
``apply_argv``, and ``display.monitors`` on a Plasma session through a stateful fake kscreen-doctor (FakeRunner only —
no session bus, no KScreen). Identities come from the M2 monitors (sysfs EDID) by the DRM connector name KWin uses."""

from __future__ import annotations

import json

import pytest

from fai_linop.core.runner import FakeRunner, Result
from fai_linop.detect.monitor import Monitor, parse_edid
from fai_linop.display import DisplayError, Target
from fai_linop.display import kscreen as K
from fai_linop.display.monitors import MonitorsModule
from sysroot import build_edid
from test_display import EXTERNAL, EXTERNAL_MODES, LAPTOP, LAPTOP_MODES, facts

LAPTOP_ID = ("BOE", 0x0A1B, "")
SCREEN_ID = ("GSM", 0x5BBF, "203NTABC1234")


def doc(*, plasma6=True, screen_mode="2", screen_scale=1.0) -> str:
    def output(oid, name, modes, current, pos, primary, scale=1.0, rotation=1, connected=True, enabled=True):
        out = {"id": oid, "name": name, "connected": connected, "enabled": enabled, "currentModeId": current,
               "preferredModes": [m["id"] for m in modes[:1]], "pos": {"x": pos[0], "y": pos[1]}, "scale": scale,
               "rotation": rotation, "modes": modes, "type": 1}
        if plasma6:
            out["priority"] = 1 if primary else 2
        else:
            out["primary"] = primary
        return out

    laptop = [{"id": "1", "name": "2560x1600@165", "refreshRate": 165.00199890136719,
               "size": {"width": 2560, "height": 1600}},
              {"id": "2", "name": "2560x1600@60", "refreshRate": 59.972, "size": {"width": 2560, "height": 1600}}]
    screen = [{"id": "1", "name": "1920x1080@180", "refreshRate": 180.0, "size": {"width": 1920, "height": 1080}},
              {"id": "2", "name": "1920x1080@60", "refreshRate": 60.0, "size": {"width": 1920, "height": 1080}}]
    return json.dumps({"outputs": [
        output(1, "eDP-1", laptop, "1", (1920, 0), True, scale=1.25),
        output(2, "HDMI-A-1", screen, screen_mode, (0, 260), False, scale=screen_scale),
        output(3, "DP-1", [], "", (0, 0), False, connected=False, enabled=False),
    ], "screen": {"id": 0}})


def identities():
    """An optional map connector -> EDID identity (the display module leaves this lookup to select)."""
    monitors = [Monitor("eDP-1", parse_edid(build_edid(vendor="BOE", product=0x0A1B, serial=0, serial_text=""))),
                Monitor("HDMI-A-1", parse_edid(build_edid())), Monitor("DP-2", None)]
    return {m.connector: m.identity for m in monitors if m.identity}


def parsed(**kw):
    outs, priority = K.parse_json(doc(**kw), identities())
    return {o.name: o for o in outs}, priority


# ------------------------------------------------------------------ parser (fixtures)
def test_parse_plasma6():
    out, priority = parsed()
    laptop, screen, dp = out["eDP-1"], out["HDMI-A-1"], out["DP-1"]
    assert priority and laptop.primary and not screen.primary
    assert laptop.identity == LAPTOP_ID and screen.identity == SCREEN_ID and dp.identity is None
    assert laptop.current.text == "2560x1600@165.00" and laptop.modes[0].preferred and laptop.scale == 1.25
    assert (laptop.x, laptop.y, laptop.width, laptop.height) == (1920, 0, 2560, 1600)
    assert screen.current.refresh == 60.0 and laptop.id == "1"
    assert not dp.connected and dp.current is None


def test_parse_plasma5_primary_and_rotation():
    text = doc(plasma6=False).replace('"rotation": 1, "modes": [{"id": "1", "name": "2560x1600@165"',
                                      '"rotation": 2, "modes": [{"id": "1", "name": "2560x1600@165"')
    outs, priority = K.parse_json(text, identities())
    assert not priority and outs[0].primary and outs[0].rotation == "left"


@pytest.mark.parametrize("bad", ["not json", "[]", '{"outputs": 3}'])
def test_parse_rejects_non_kscreen_output(bad):
    with pytest.raises(ValueError):
        K.parse_json(bad)


# ------------------------------------------------------------------ DisplayState / apply argv
def test_to_state_connected_outputs_kscreen_mode_ids_and_primary_syntax():
    outs, priority = K.parse_json(doc().replace('"rotation": 1, "modes": [{"id": "1", "name": "2560x1600@165"',
                                                '"rotation": 8, "modes": [{"id": "1", "name": "2560x1600@165"'))
    state = K.to_state(outs, priority)
    assert [o.connector for o in state.outputs] == ["eDP-1", "HDMI-A-1"] and state.extra == {"priority": True}
    laptop, screen = state.outputs
    assert laptop.identity is None  # kscreen-doctor prints no EDID: select finds it in M2 by connector
    assert laptop.current.id == "1" and laptop.scale == 1.25 and laptop.transform == 3 and laptop.primary
    assert screen.current.id == "2" and [m.id for m in screen.modes] == ["1", "2"] and screen.modes[0].scales == ()
    assert K.to_state(*K.parse_json(doc(plasma6=False))).extra == {"priority": False}


def test_apply_argv_plasma6_and_plasma5():
    state = K.to_state(*K.parse_json(doc()))
    laptop, screen = state.output("eDP-1"), state.output("HDMI-A-1")
    targets = [Target("eDP-1", None), Target("HDMI-A-1", screen.modes[0], 0, 260, 1.0, 0, True)]
    argv, err = K.apply_argv(state, targets)
    assert err == "" and argv == [
        "kscreen-doctor", "output.HDMI-A-1.enable", "output.HDMI-A-1.mode.1", "output.HDMI-A-1.position.0,260",
        "output.HDMI-A-1.scale.1", "output.HDMI-A-1.rotation.normal", "output.HDMI-A-1.priority.1",
        "output.eDP-1.disable"]
    argv, _ = K.apply_argv(state, [Target("eDP-1", laptop.modes[0], 1920, 0, 1.25, 1)])
    assert "output.eDP-1.scale.1.25" in argv and "output.eDP-1.rotation.left" in argv
    plasma5 = K.to_state(*K.parse_json(doc(plasma6=False)))
    argv, _ = K.apply_argv(plasma5, [Target("HDMI-A-1", screen.modes[1], primary=True)])
    assert argv[-1] == "output.HDMI-A-1.primary"
    argv, err = K.apply_argv(state, [Target("DP-7", laptop.modes[0])])
    assert argv == [] and "no longer connected" in err
    foreign = type(laptop.modes[0])("9", 2560, 1600, 60.0)
    argv, err = K.apply_argv(state, [Target("eDP-1", foreign)])
    assert argv == [] and "no kscreen mode id" in err


# ------------------------------------------------------------------ fake kscreen-doctor
class KScreen:
    """Stateful fake of KScreen behind ``kscreen-doctor``; ``dead`` = (output, mode id) accepted but never active."""

    def __init__(self, outs: dict[str, dict], *, dead=(), plasma6=True):
        self.outputs = outs  # name -> {modes [display OutputMode with kscreen ids], current, x, y, scale, primary, on}
        self.dead, self.plasma6 = set(dead), plasma6
        self.applied: list[tuple[str, ...]] = []

    @classmethod
    def owner(cls, *, names=("eDP-1", "HDMI-A-1"), **kw):
        laptop = [type(m)(str(i + 1), m.width, m.height, m.refresh, m.preferred) for i, m in enumerate(LAPTOP_MODES)]
        external = [type(m)(str(i + 1), m.width, m.height, m.refresh, m.preferred)
                    for i, m in enumerate(EXTERNAL_MODES)]
        return cls({
            names[0]: {"modes": laptop, "current": "1", "x": 1920, "y": 0, "scale": 1.0, "primary": True, "on": True},
            names[1]: {"modes": external, "current": "1", "x": 0, "y": 0, "scale": 1.0, "primary": False, "on": True},
        }, **kw)

    def attach(self, runner: FakeRunner) -> FakeRunner:
        runner.on(["kscreen-doctor"], prefix=True, respond=self.respond)
        runner.programs.setdefault("kscreen-doctor", "/usr/bin/kscreen-doctor")
        return runner

    def mode(self, name: str):
        o = self.outputs[name]
        return next(m for m in o["modes"] if m.id == o["current"])

    def json(self) -> str:
        items = []
        for oid, (name, o) in enumerate(self.outputs.items(), 1):
            item = {"id": oid, "name": name, "connected": True, "enabled": o["on"], "currentModeId": o["current"],
                    "pos": {"x": o["x"], "y": o["y"]}, "scale": o["scale"], "rotation": 1,
                    "preferredModes": [m.id for m in o["modes"] if m.preferred],
                    "modes": [{"id": m.id, "refreshRate": m.refresh, "size": {"width": m.width, "height": m.height}}
                              for m in o["modes"]]}
            item.update({"priority": 1 if o["primary"] else 2} if self.plasma6 else {"primary": o["primary"]})
            items.append(item)
        return json.dumps({"outputs": items})

    def respond(self, argv):
        if list(argv[1:]) == ["-j"]:
            return Result(argv, 0, self.json())
        self.applied.append(tuple(argv))
        for token in argv[1:]:
            _, name, action, *rest = token.split(".")
            value, o = ".".join(rest), self.outputs[name]
            if action in ("enable", "disable"):
                o["on"] = action == "enable"
            elif action == "mode" and (name, value) not in self.dead:
                o["current"] = value
            elif action == "position":
                o["x"], o["y"] = (int(v) for v in value.split(","))
            elif action == "scale":
                o["scale"] = float(value)
            elif action in ("priority", "primary"):
                for other in self.outputs.values():
                    other["primary"] = False
                o["primary"] = True
        return Result(argv, 0, "")


LAYOUT = ('[display]\n[[display.monitors]]\nvendor = "SAM"\nproduct = 29269\nserial = "HNAW600123"\nx = 0\ny = 0\n'
          '[[display.monitors]]\nvendor = "AUO"\nproduct = 39583\nx = 2560\ny = 0\nprimary = true\n')


def kde_ctx(make_ctx, *, kscreen=None, monitors=(LAPTOP, EXTERNAL), dry_run=False):
    kscreen = kscreen or KScreen.owner()
    runner = kscreen.attach(FakeRunner(programs={"sudo": "/usr/bin/sudo"}))
    ctx = make_ctx(runner=runner, profile_text=LAYOUT, dry_run=dry_run)
    ctx.facts["system"] = facts("kde", monitors=monitors)
    return ctx, kscreen


def full_run(module, ctx):
    answers = module.default_answers(ctx)
    assert not [p for p in module.validate(ctx, answers) if p.blocking]
    plan = module.plan(ctx, answers)
    result = module.apply(ctx, plan)
    return plan, result, module.verify(ctx, plan)


# ------------------------------------------------------------------ display.monitors on Plasma
def test_monitors_on_plasma_best_modes_layout_one_call(make_ctx):
    ctx, ks = kde_ctx(make_ctx)
    module = MonitorsModule()
    assert module.detect(ctx)["backend"] == "kscreen"
    plan, result, checks = full_run(module, ctx)
    assert [a.id for a in plan.actions] == ["display:apply"]
    assert any("no temporary mode" in n for n in plan.notes)  # recovery text says what KScreen does
    assert result.status == "completed", result.messages
    assert checks and all(c.ok for c in checks), [c for c in checks if not c.ok]
    assert any(c.name == "persistent" and c.ok for c in checks)  # KScreen saved what was verified
    assert ks.mode("eDP-1").same(LAPTOP_MODES[1]) and ks.mode("HDMI-A-1").same(EXTERNAL_MODES[3])
    assert (ks.outputs["eDP-1"]["x"], ks.outputs["eDP-1"]["primary"]) == (2560, True)
    assert len(ks.applied) == 1  # no second "persistent" call: KScreen already saved it
    assert ctx.runner.executed_mutating[0].argv[0] == "kscreen-doctor"
    plan2 = module.plan(ctx, module.default_answers(ctx))
    assert plan2.actions == []  # idempotent


def test_identity_moves_with_the_monitor_not_the_connector(make_ctx):
    """The Samsung is now on DP-2 (M2 says so by EDID); the profile entry still lands on it."""
    moved = Monitor("DP-2", EXTERNAL.edid)
    ctx, ks = kde_ctx(make_ctx, kscreen=KScreen.owner(names=("eDP-1", "DP-2")), monitors=(LAPTOP, moved))
    full_run(MonitorsModule(), ctx)
    assert ks.mode("DP-2").same(EXTERNAL_MODES[3]) and ks.outputs["DP-2"]["x"] == 0


def test_plasma_x11_names_without_identity_are_left_alone(make_ctx):
    ctx, ks = kde_ctx(make_ctx, kscreen=KScreen.owner(names=("eDP-1", "HDMI-1")))  # X11 name, kernel: HDMI-A-1
    module = MonitorsModule()
    plan = module.plan(ctx, module.default_answers(ctx))
    assert any("HDMI-1" in n and "no usable EDID identity" in n for n in plan.notes)
    module.apply(ctx, plan)
    assert ks.mode("HDMI-1").same(EXTERNAL_MODES[0])  # untouched (D13 never guesses)


def test_fallback_and_plasma5_primary(make_ctx):
    dead_id = next(m.id for m in KScreen.owner().outputs["HDMI-A-1"]["modes"] if m.same(EXTERNAL_MODES[3]))
    ctx, ks = kde_ctx(make_ctx, kscreen=KScreen.owner(dead={("HDMI-A-1", dead_id)}, plasma6=False))
    _, result, checks = full_run(MonitorsModule(), ctx)
    assert result.status == "completed", result.messages
    assert ks.mode("HDMI-A-1").same(EXTERNAL_MODES[1]) and all(c.ok for c in checks)
    assert all("priority" not in t for call in ks.applied for t in call)  # Plasma 5 speaks ".primary"


def test_dry_run_and_rollback(make_ctx):
    ctx, ks = kde_ctx(make_ctx, dry_run=True)
    module = MonitorsModule()
    module.apply(ctx, module.plan(ctx, module.default_answers(ctx)))
    assert ctx.runner.executed_mutating == [] and ks.applied == []
    ctx, ks = kde_ctx(make_ctx)
    full_run(module, ctx)
    result = module.rollback(ctx, ctx.journal.entries)
    assert result.status == "completed", result.messages
    assert ks.mode("eDP-1").same(LAPTOP_MODES[0]) and ks.outputs["eDP-1"]["x"] == 1920


def test_kscreen_backend_contract():
    backend = K.KScreenBackend()
    assert backend.persists_itself and backend.recovery
    assert backend.supports({"system": facts("kde")}) and not backend.supports({"system": facts("kde", dbus=False)})
    assert not backend.supports({"system": facts("gnome")}) and not backend.supports({})
    assert backend.available(FakeRunner()) and not backend.available(FakeRunner(programs={"kscreen-doctor": "/x"}))
    runner = FakeRunner()
    assert backend.apply(runner, None, [Target("eDP-1", LAPTOP_MODES[0])], persistent=True) == ""
    assert runner.calls == []  # "keep" sends nothing: KScreen saved the configuration when it was applied
    assert "disables every monitor" in backend.apply(runner, None, [Target("eDP-1", None)], persistent=False)
    with pytest.raises(DisplayError, match="unexpected answer"):
        backend.read(FakeRunner().on(["kscreen-doctor", "-j"], stdout="kscreen.doctor: not running"))
    with pytest.raises(DisplayError, match="exit code 1"):
        backend.read(FakeRunner().on(["kscreen-doctor", "-j"], returncode=1))
