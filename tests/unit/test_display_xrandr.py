"""xrandr back-end (DSP-008): ``xrandr --verbose`` parser with EDID identities, ``to_state`` / ``apply_argv``, and
``display.monitors`` on an X11 session through a stateful fake X server (FakeRunner only — no X server is touched).
Identity comes from the EDID xrandr prints, never from the connector name (D13): the fake names its outputs the way
the amdgpu X driver does (``eDP``, ``HDMI-A-0``) while the kernel (M2) says ``eDP-1`` / ``HDMI-A-1``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fai_linop.core.runner import FakeRunner, Result
from fai_linop.detect.distro import Distribution
from fai_linop.detect.session import Session
from fai_linop.display import DisplayError, Target
from fai_linop.display import xrandr as X
from fai_linop.display.monitors import MonitorsModule
from sysroot import build_edid, dtd
from test_display import EXTERNAL, EXTERNAL_MODES, LAPTOP, LAPTOP_MODES

LAPTOP_EDID = build_edid(vendor="BOE", product=0x0A1B, serial=0, serial_text="", name="BOE 2K")
SCREEN_EDID = build_edid(vendor="GSM", product=0x5BBF, serial=123456, serial_text="203NTABC1234", name="LG ULTRAGEAR")
LAPTOP_ID = ("BOE", 0x0A1B, "")
SCREEN_ID = ("GSM", 0x5BBF, "203NTABC1234")
# the same EDIDs as the M2 kit monitors LAPTOP (AUO, eDP-1) and EXTERNAL (SAM, HDMI-A-1)
KIT_LAPTOP_EDID = build_edid(vendor="AUO", product=0x9A9F, serial=0, serial_text="", name="AUO panel",
                             dtds=[dtd(26850, 1920, 160, 1080, 31)])
KIT_EXTERNAL_EDID = build_edid(vendor="SAM", product=0x7255, serial=0, serial_text="HNAW600123", name="Odyssey",
                               dtds=[dtd(26850, 1920, 160, 1080, 31)])
HEADER_TAIL = "(normal left inverted right x axis y axis)"


def edid_lines(blob: bytes) -> str:
    hexed = blob.hex()
    return "".join(f"\t\t{hexed[i:i + 32]}\n" for i in range(0, len(hexed), 32))


def verbose(*, laptop_pos="1920+0", screen_mode=("0x50", "60.00"), rotation="normal", primary="eDP-1") -> str:
    lp = " primary" if primary == "eDP-1" else ""
    sp = " primary" if primary == "HDMI-1" else ""
    current_60 = " *current" if screen_mode[1] == "60.00" else ""
    current_180 = " *current" if screen_mode[1] == "180.00" else ""
    return (
        "Screen 0: minimum 8 x 8, current 4480 x 1600, maximum 32767 x 32767\n"
        f"eDP-1 connected{lp} 2560x1600+{laptop_pos} (0x48) {rotation} {HEADER_TAIL} 345mm x 215mm\n"
        "\tIdentifier: 0x42\n\tTimestamp:  12345\n\tEDID: \n" + edid_lines(LAPTOP_EDID) +
        "\tBrightness: 1.0\n"
        "  2560x1600 (0x48) 552.750MHz +HSync -VSync *current +preferred\n"
        "        h: width  2560 start 2608 end 2640 total 2720 skew    0 clock 203.22KHz\n"
        "        v: height 1600 start 1603 end 1609 total 1694           clock 165.00Hz\n"
        "  2560x1600 (0x49) 268.500MHz +HSync -VSync\n"
        "        h: width  2560 start 2608 end 2640 total 2720 skew    0 clock  98.71KHz\n"
        "        v: height 1600 start 1603 end 1609 total 1646           clock  59.97Hz\n"
        f"HDMI-1 connected{sp} 1920x1080+0+260 ({screen_mode[0]}) normal {HEADER_TAIL} 527mm x 296mm\n"
        "\tEDID: \n" + edid_lines(SCREEN_EDID) +
        f"  1920x1080 (0x50) 148.500MHz +HSync +VSync{current_60}\n"
        "        h: width  1920 start 2008 end 2052 total 2200 skew    0 clock  67.50KHz\n"
        "        v: height 1080 start 1084 end 1089 total 1125           clock  60.00Hz\n"
        f"  1920x1080 (0x51) 445.500MHz +HSync +VSync{current_180} +preferred\n"
        "        h: width  1920 start 1968 end 2000 total 2200 skew    0 clock 202.50KHz\n"
        "        v: height 1080 start 1083 end 1088 total 1125           clock 180.00Hz\n"
        "  1920x1080i (0x52) 74.250MHz +HSync +VSync Interlace\n"
        "        h: width  1920 start 2008 end 2052 total 2200 skew    0 clock  33.75KHz\n"
        "        v: height 1080 start 1084 end 1094 total 1125           clock  60.00Hz\n"
        f"DP-1 disconnected {HEADER_TAIL}\n"
        "\tIdentifier: 0x44\n"
    )


def outputs(**kw):
    return {o.name: o for o in X.parse_verbose(verbose(**kw))}


# ------------------------------------------------------------------ parser (fixtures)
def test_parse_state_modes_and_edid_identity():
    out = outputs()
    laptop, screen, dp = out["eDP-1"], out["HDMI-1"], out["DP-1"]
    assert laptop.connected and laptop.enabled and laptop.primary and (laptop.x, laptop.y) == (1920, 0)
    assert laptop.identity == LAPTOP_ID and screen.identity == SCREEN_ID
    assert [m.text for m in laptop.modes] == ["2560x1600@165.00", "2560x1600@59.97"]
    assert laptop.current.text == "2560x1600@165.00" and laptop.modes[0].preferred and laptop.modes[0].id == "0x48"
    assert screen.current.refresh == 60.0 and [m.preferred for m in screen.modes] == [False, True, False]
    assert screen.modes[2].interlaced
    assert not dp.connected and not dp.enabled and dp.identity is None


def test_rotation_and_reflection_in_the_header():
    assert outputs(rotation="left")["eDP-1"].rotation == "left"
    text = verbose().replace("(0x48) normal (", "(0x48) normal X axis (")
    assert X.parse_verbose(text)[0].reflection == "x"


def test_plain_xrandr_output_is_parsed_without_identity():
    text = ("HDMI-1 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis) 527mm x 296mm\n"
            "   1920x1080     60.00 +  180.00*\n   1280x720      60.00\n")
    (out,) = X.parse_verbose(text)
    assert out.primary and out.identity is None
    assert [(m.text, m.current, m.preferred) for m in out.modes] == [
        ("1920x1080@60.00", False, True), ("1920x1080@180.00", True, False), ("1280x720@60.00", False, False)]


# ------------------------------------------------------------------ DisplayState / apply argv
def test_to_state_keeps_connected_outputs_with_their_identity_and_scale_one():
    state = X.to_state(X.parse_verbose(verbose(rotation="left")))
    assert [o.connector for o in state.outputs] == ["eDP-1", "HDMI-1"]  # DP-1 is disconnected
    laptop, screen = state.outputs
    assert laptop.identity == LAPTOP_ID and screen.identity == SCREEN_ID
    assert laptop.current.id == "0x48" and laptop.current.refresh == pytest.approx(165.0)
    assert laptop.primary and not screen.primary and laptop.transform == 1 and (laptop.x, laptop.y) == (1920, 0)
    assert all(m.scales == (1.0,) for o in state.outputs for m in o.modes)  # X11: no per-monitor fractional scale
    assert screen.modes[2].interlaced and screen.current.id == "0x50"
    plain = X.to_state(X.parse_verbose("HDMI-1 connected (normal left inverted right x axis y axis)\n"
                                       "   1920x1080     60.00 +\n"))
    assert not plain.outputs[0].enabled and plain.outputs[0].current is None and plain.outputs[0].modes[0].id


def test_transform_of_is_the_inverse_of_transforms():
    for transform, (rotation, reflection) in X.TRANSFORMS.items():
        assert X.transform_of(rotation, reflection) == transform
    assert X.transform_of("normal", "xy") == 2 and X.transform_of("left", "y") == 7
    assert X.transform_of("bogus", "normal") == 0


def test_apply_argv_one_call_enable_first_disable_last():
    state = X.to_state(X.parse_verbose(verbose()))
    laptop, screen = state.output("eDP-1"), state.output("HDMI-1")
    targets = [Target("eDP-1", None), Target("HDMI-1", screen.modes[1], 0, 260, 1.0, 5, True)]
    argv, err = X.apply_argv(state, targets)
    assert err == "" and argv == [
        "xrandr", "--output", "HDMI-1", "--mode", "1920x1080", "--rate", "180.00", "--pos", "0x260",
        "--rotate", "left", "--reflect", "x", "--primary", "--output", "eDP-1", "--off"]
    argv, _ = X.apply_argv(state, [Target("HDMI-1", screen.modes[2])])
    assert argv[argv.index("--mode") + 1] == "1920x1080i"
    argv, err = X.apply_argv(state, [Target("DP-9", laptop.modes[0])])
    assert argv == [] and "no longer connected" in err


# ------------------------------------------------------------------ fake X server behind xrandr
class XServer:
    """Stateful fake of an X server as ``xrandr`` shows it. ``dead`` = mode ids that xrandr accepts but that never
    become current (cable / port bandwidth); ``refused`` = mode ids xrandr rejects."""

    def __init__(self, outs: dict[str, dict], *, dead=(), refused=()):
        self.outputs = outs  # name -> {edid, modes [(id, mode)], current id, x, y, primary, on, connected}
        self.dead, self.refused = set(dead), set(refused)
        self.applied: list[tuple[str, ...]] = []

    @classmethod
    def owner(cls, *, external_edid=KIT_EXTERNAL_EDID, **kw):
        laptop = [(f"0x{0x40 + i:x}", m) for i, m in enumerate(LAPTOP_MODES)]
        external = [(f"0x{0x60 + i:x}", m) for i, m in enumerate(EXTERNAL_MODES)]
        return cls({
            "eDP": {"edid": KIT_LAPTOP_EDID, "modes": laptop, "current": laptop[0][0], "x": 1920, "y": 0,
                    "primary": True, "on": True, "connected": True},
            "HDMI-A-0": {"edid": external_edid, "modes": external, "current": external[0][0], "x": 0, "y": 0,
                         "primary": False, "on": True, "connected": True},
            "DisplayPort-0": {"connected": False},
        }, **kw)

    def attach(self, runner: FakeRunner) -> FakeRunner:
        runner.on(["xrandr"], prefix=True, respond=self.respond)
        runner.programs.setdefault("xrandr", "/usr/bin/xrandr")
        return runner

    def mode(self, name: str):
        o = self.outputs[name]
        return next(m for mid, m in o["modes"] if mid == o["current"])

    def text(self) -> str:
        lines = ["Screen 0: minimum 8 x 8, current 4480 x 1600, maximum 32767 x 32767"]
        for name, o in self.outputs.items():
            if not o["connected"]:
                lines.append(f"{name} disconnected {HEADER_TAIL}")
                continue
            primary = " primary" if o["primary"] else ""
            geo = ""
            if o["on"]:
                cur = self.mode(name)
                geo = f" {cur.width}x{cur.height}+{o['x']}+{o['y']} ({o['current']}) normal"
            lines.append(f"{name} connected{primary}{geo} {HEADER_TAIL} 0mm x 0mm")
            lines.append("\tEDID: ")
            lines += edid_lines(o["edid"]).rstrip("\n").split("\n")
            for mid, m in o["modes"]:
                flags = (" *current" if o["on"] and mid == o["current"] else "") + \
                    (" +preferred" if m.preferred else "")
                lines.append(f"  {m.width}x{m.height} ({mid}) 100.000MHz +HSync +VSync{flags}")
                lines.append("        h: width  1 start 1 end 1 total 1 skew    0 clock  1.00KHz")
                lines.append(f"        v: height 1 start 1 end 1 total 1           clock {m.refresh:.2f}Hz")
        return "\n".join(lines) + "\n"

    def respond(self, argv):
        args = list(argv[1:])
        if args == ["--verbose"]:
            return Result(argv, 0, self.text())
        self.applied.append(tuple(argv))
        groups: list[list[str]] = []
        for token in args:
            if token == "--output":
                groups.append([])
            else:
                groups[-1].append(token)
        for group in groups:
            name, opts = group[0], group[1:]
            o = self.outputs[name]
            if opts == ["--off"]:
                o["on"] = False
                continue
            w, h = (int(v) for v in opts[opts.index("--mode") + 1].rstrip("i").split("x"))
            rate = float(opts[opts.index("--rate") + 1])
            found = [(mid, m) for mid, m in o["modes"] if (m.width, m.height) == (w, h) and abs(m.refresh - rate) < 0.5]
            if not found or found[0][0] in self.refused:
                return Result(argv, 1, "", f"xrandr: Configure crtc 0 failed for {name}")
            if found[0][0] not in self.dead:
                o["current"] = found[0][0]
            x, y = (int(v) for v in opts[opts.index("--pos") + 1].split("x"))
            o.update(x=x, y=y, on=True)
            if "--primary" in opts:
                for other in self.outputs.values():
                    other["primary"] = False
                o["primary"] = True
        return Result(argv, 0, "")


def x11_facts(desktop="xfce", *, monitors=(LAPTOP, EXTERNAL), remote=False, display_server="x11"):
    session = Session(desktop=desktop, session_type="x11", display_server=display_server, dbus=True, remote=remote)
    return SimpleNamespace(session=session, monitors=tuple(monitors), distribution=Distribution(id="arch",
                                                                                                family="arch"))


LAYOUT = ('[display]\n[[display.monitors]]\nvendor = "SAM"\nproduct = 29269\nserial = "HNAW600123"\nx = 0\ny = 0\n'
          '[[display.monitors]]\nvendor = "AUO"\nproduct = 39583\nx = 2560\ny = 0\nprimary = true\n{scale}')


def x_ctx(make_ctx, *, server=None, profile=LAYOUT.format(scale=""), dry_run=False):
    server = server or XServer.owner()
    runner = server.attach(FakeRunner(programs={"sudo": "/usr/bin/sudo"}))
    ctx = make_ctx(runner=runner, profile_text=profile, dry_run=dry_run)
    ctx.facts["system"] = x11_facts()
    return ctx, server


def full_run(module, ctx):
    answers = module.default_answers(ctx)
    assert not [p for p in module.validate(ctx, answers) if p.blocking]
    plan = module.plan(ctx, answers)
    result = module.apply(ctx, plan)
    return plan, result, module.verify(ctx, plan)


# ------------------------------------------------------------------ display.monitors on X11
def test_monitors_on_xfce_match_by_edid_never_by_connector(make_ctx):
    ctx, server = x_ctx(make_ctx)
    module = MonitorsModule()
    assert module.detect(ctx)["backend"] == "xrandr"
    plan, result, checks = full_run(module, ctx)
    assert [a.id for a in plan.actions] == ["display:apply"]  # both identities known: nothing to record
    assert any("X11 keeps no monitor configuration" in n and "no autostart" in n for n in plan.notes)
    assert result.status == "completed", result.messages
    assert checks and all(c.ok for c in checks), [c for c in checks if not c.ok]
    assert not any(c.name == "persistent" for c in checks)  # X11: nothing is kept, nothing is claimed
    best_laptop, best_external = LAPTOP_MODES[1], EXTERNAL_MODES[3]  # resolution first, then refresh
    assert server.mode("eDP").same(best_laptop) and server.mode("HDMI-A-0").same(best_external)
    assert (server.outputs["eDP"]["x"], server.outputs["eDP"]["primary"]) == (2560, True)
    assert len(server.applied) == 1  # ONE xrandr call, no "persistent" second call
    assert not any("eDP-1" in a or "HDMI-A-1" in a for a in server.applied[0])  # X11 names, found by identity
    plan2 = module.plan(ctx, module.default_answers(ctx))
    assert plan2.actions == [] and any("already runs its best mode" in n for n in plan2.notes)  # idempotent


def test_fallback_when_a_mode_does_not_become_active(make_ctx):
    dead = next(mid for mid, m in XServer.owner().outputs["HDMI-A-0"]["modes"] if m.same(EXTERNAL_MODES[3]))
    ctx, server = x_ctx(make_ctx, server=XServer.owner(dead={dead}))
    plan, result, checks = full_run(MonitorsModule(), ctx)
    assert result.status == "completed", result.messages
    assert server.mode("HDMI-A-0").same(EXTERNAL_MODES[1])  # next best: 1920x1080 at its highest refresh
    assert all(c.ok for c in checks)
    assert any("falling back" in m for e in ctx.journal.entries for m in (e.get("messages") or []))


def test_profile_scale_is_reported_never_faked(make_ctx):
    ctx, server = x_ctx(make_ctx, profile=LAYOUT.format(scale="scale = 1.25\n"))
    plan, result, _ = full_run(MonitorsModule(), ctx)
    assert any("scale 1.25 is not offered" in n for n in plan.notes)
    assert result.status == "completed" and not any("--scale" in a for a in server.applied[0])


def test_twin_edids_leave_the_second_output_alone(make_ctx):
    ctx, server = x_ctx(make_ctx, server=XServer.owner(external_edid=KIT_LAPTOP_EDID))
    module = MonitorsModule()
    plan = module.plan(ctx, module.default_answers(ctx))
    assert any("appears twice" in n for n in plan.notes)
    module.apply(ctx, plan)
    assert server.mode("HDMI-A-0").same(EXTERNAL_MODES[0])  # untouched (D13 never guesses)


def test_dry_run_runs_no_xrandr_change(make_ctx):
    ctx, server = x_ctx(make_ctx, dry_run=True)
    module = MonitorsModule()
    module.apply(ctx, module.plan(ctx, module.default_answers(ctx)))
    assert ctx.runner.executed_mutating == [] and server.applied == []


def test_rollback_reapplies_the_previous_layout_by_identity(make_ctx):
    ctx, server = x_ctx(make_ctx)
    module = MonitorsModule()
    full_run(module, ctx)
    result = module.rollback(ctx, ctx.journal.entries)
    assert result.status == "completed", result.messages
    assert server.mode("eDP").same(LAPTOP_MODES[0]) and server.mode("HDMI-A-0").same(EXTERNAL_MODES[0])
    assert (server.outputs["eDP"]["x"], server.outputs["eDP"]["primary"]) == (1920, True)


def test_xrandr_backend_contract():
    backend = X.XrandrBackend()
    assert not backend.persists_itself and any("X11 keeps no monitor configuration" in r for r in backend.recovery)
    assert backend.supports({"system": x11_facts("xfce")}) and backend.supports({"system": x11_facts("mate")})
    for owned in ("gnome", "hyprland", "kde"):
        assert not backend.supports({"system": x11_facts(owned)}), owned
    assert not backend.supports({"system": x11_facts("xfce", remote=True)})  # X forwarded over SSH: never
    assert not backend.supports({"system": x11_facts("xfce", display_server="wayland")})
    assert not backend.supports({})
    assert backend.available(FakeRunner()) and not backend.available(FakeRunner(programs={"xrandr": "/x"}))
    assert "disables every monitor" in backend.apply(FakeRunner(), None, [Target("eDP", None)], persistent=False)
    failing = FakeRunner().on(["xrandr", "--verbose"], returncode=1, stderr="Can't open display")
    with pytest.raises(DisplayError, match="Can't open display"):
        backend.read(failing)
    with pytest.raises(DisplayError, match="no connected output"):
        backend.read(FakeRunner().on(["xrandr", "--verbose"], stdout=f"DP-1 disconnected {HEADER_TAIL}\n"))
