"""kscreen back-end (DSP-007): ``kscreen-doctor -j`` parser (Plasma 6 priority / Plasma 5 primary), identities
from detect.monitor (sysfs EDID), identity matching (D13), apply command, verify. Fixtures only."""

from __future__ import annotations

import json

import pytest

from fai_linop.detect.monitor import Monitor, parse_edid
from fai_linop.display import kscreen as K
from fai_linop.display.xrandr import Target
from sysroot import build_edid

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
    """The caller builds the map from detect.monitor (connector -> EDID identity)."""
    monitors = [Monitor("eDP-1", parse_edid(build_edid(vendor="BOE", product=0x0A1B, serial=0, serial_text=""))),
                Monitor("HDMI-A-1", parse_edid(build_edid())), Monitor("DP-2", None)]
    return {m.connector: m.identity for m in monitors if m.identity}


def parsed(**kw):
    outs, priority = K.parse_json(doc(**kw), identities())
    return {o.name: o for o in outs}, priority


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


def test_build_apply_plasma6():
    out, priority = parsed()
    targets = [Target(SCREEN_ID, 1920, 1080, 180.0, x=0, y=260, primary=True),
               Target(LAPTOP_ID, 2560, 1600, 165.0, x=1920, y=0, scale=1.25, transform=1)]
    argv, notes = K.build_apply(targets, list(out.values()), priority=priority)
    assert argv == ["kscreen-doctor",
                    "output.HDMI-A-1.enable", "output.HDMI-A-1.mode.1", "output.HDMI-A-1.position.0,260",
                    "output.HDMI-A-1.scale.1", "output.HDMI-A-1.rotation.normal", "output.HDMI-A-1.priority.1",
                    "output.eDP-1.enable", "output.eDP-1.mode.1", "output.eDP-1.position.1920,0",
                    "output.eDP-1.scale.1.25", "output.eDP-1.rotation.left"]
    assert notes == []


def test_build_apply_plasma5_disable_and_missing_mode():
    out, _ = parsed(plasma6=False)
    argv, _ = K.build_apply([Target(SCREEN_ID, 1920, 1080, 60.0, primary=True), Target(LAPTOP_ID, enabled=False)],
                            list(out.values()), priority=False)
    assert "output.HDMI-A-1.primary" in argv and "output.HDMI-A-1.mode.2" in argv and argv[-1] == "output.eDP-1.disable"
    argv, notes = K.build_apply([Target(SCREEN_ID, 3840, 2160, 60.0)], list(out.values()))
    assert argv == [] and "not offered" in notes[0]


def test_identity_not_connector_decides():
    """Same JSON, but the kernel now calls the screen HDMI-A-1 and the identity map says so: a profile written for
    another connector still lands on the right monitor; an unknown identity is a note."""
    out, _ = parsed()
    argv, notes = K.build_apply([Target(("SAM", 0x7255, ""), 2560, 1440, 144.0, name="Odyssey")], list(out.values()))
    assert argv == [] and "Odyssey: not connected" in notes[0]


def test_verify_mode_position_primary_scale():
    targets = [Target(SCREEN_ID, 1920, 1080, 180.0, x=0, y=260, scale=1.0)]
    good, _ = parsed(screen_mode="1")
    assert all(c.ok for c in K.verify(targets, list(good.values())))
    bad, _ = parsed(screen_mode="2", screen_scale=1.5)
    failed = {c.name.rsplit(":", 1)[-1] for c in K.verify(targets, list(bad.values())) if not c.ok}
    assert failed == {"mode", "scale"}
