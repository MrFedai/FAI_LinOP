"""xrandr back-end (DSP-008): ``xrandr --verbose`` parser with EDID identities, identity matching (never the
connector name, D13), apply command, verify. Fixtures only — no X server is touched."""

from __future__ import annotations

from fai_linop.display import xrandr as X
from sysroot import build_edid

LAPTOP = build_edid(vendor="BOE", product=0x0A1B, serial=0, serial_text="", name="BOE 2K")
SCREEN = build_edid(vendor="GSM", product=0x5BBF, serial=123456, serial_text="203NTABC1234", name="LG ULTRAGEAR")
LAPTOP_ID = ("BOE", 0x0A1B, "")
SCREEN_ID = ("GSM", 0x5BBF, "203NTABC1234")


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
        f"eDP-1 connected{lp} 2560x1600+{laptop_pos} (0x48) {rotation} (normal left inverted right x axis y axis) "
        "345mm x 215mm\n"
        "\tIdentifier: 0x42\n\tTimestamp:  12345\n\tEDID: \n" + edid_lines(LAPTOP) +
        "\tBrightness: 1.0\n"
        "  2560x1600 (0x48) 552.750MHz +HSync -VSync *current +preferred\n"
        "        h: width  2560 start 2608 end 2640 total 2720 skew    0 clock 203.22KHz\n"
        "        v: height 1600 start 1603 end 1609 total 1694           clock 165.00Hz\n"
        "  2560x1600 (0x49) 268.500MHz +HSync -VSync\n"
        "        h: width  2560 start 2608 end 2640 total 2720 skew    0 clock  98.71KHz\n"
        "        v: height 1600 start 1603 end 1609 total 1646           clock  59.97Hz\n"
        f"HDMI-1 connected{sp} 1920x1080+0+260 ({screen_mode[0]}) normal (normal left inverted right x axis y axis) "
        "527mm x 296mm\n"
        "\tEDID: \n" + edid_lines(SCREEN) +
        f"  1920x1080 (0x50) 148.500MHz +HSync +VSync{current_60}\n"
        "        h: width  1920 start 2008 end 2052 total 2200 skew    0 clock  67.50KHz\n"
        "        v: height 1080 start 1084 end 1089 total 1125           clock  60.00Hz\n"
        f"  1920x1080 (0x51) 445.500MHz +HSync +VSync{current_180} +preferred\n"
        "        h: width  1920 start 1968 end 2000 total 2200 skew    0 clock 202.50KHz\n"
        "        v: height 1080 start 1083 end 1088 total 1125           clock 180.00Hz\n"
        "  1920x1080i (0x52) 74.250MHz +HSync +VSync Interlace\n"
        "        h: width  1920 start 2008 end 2052 total 2200 skew    0 clock  33.75KHz\n"
        "        v: height 1080 start 1084 end 1094 total 1125           clock  60.00Hz\n"
        "DP-1 disconnected (normal left inverted right x axis y axis)\n"
        "\tIdentifier: 0x44\n"
    )


def outputs(**kw):
    return {o.name: o for o in X.parse_verbose(verbose(**kw))}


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


def test_match_uses_the_edid_identity_not_the_connector():
    """The profile may have been written when the screen was on another port: identity still finds it."""
    swapped = verbose().replace("eDP-1", "eDP-2").replace("HDMI-1", "HDMI-A-2")
    targets = [X.Target(SCREEN_ID, 1920, 1080, 180.0), X.Target(LAPTOP_ID, 2560, 1600, 165.0)]
    pairs, notes = X.match(targets, X.parse_verbose(swapped))
    assert [(t.identity, o.name) for t, o in pairs] == [(SCREEN_ID, "HDMI-A-2"), (LAPTOP_ID, "eDP-2")]
    assert notes == []


def test_unknown_and_ambiguous_identities_are_notes():
    out = list(outputs().values())
    pairs, notes = X.match([X.Target(("SAM", 1, ""), name="Odyssey")], out)
    assert pairs == [] and "Odyssey: not connected" in notes[0]
    twins = X.parse_verbose(verbose().replace(edid_lines(LAPTOP), edid_lines(SCREEN)))
    pairs, notes = X.match([X.Target(SCREEN_ID)], twins)
    assert pairs == [] and "2 outputs report the same EDID identity" in notes[0]


def test_build_apply_one_call_for_every_output():
    targets = [X.Target(SCREEN_ID, 1920, 1080, 180.0, x=0, y=260),
               X.Target(LAPTOP_ID, 2560, 1600, 165.0, x=1920, y=0, primary=True)]
    argv, notes = X.build_apply(targets, list(outputs().values()))
    assert argv == ["xrandr",
                    "--output", "HDMI-1", "--mode", "1920x1080", "--rate", "180.00", "--pos", "0x260",
                    "--rotate", "normal", "--reflect", "normal",
                    "--output", "eDP-1", "--mode", "2560x1600", "--rate", "165.00", "--pos", "1920x0",
                    "--rotate", "normal", "--reflect", "normal", "--primary"]
    assert notes == []


def test_build_apply_transform_off_scale_and_missing_mode():
    targets = [X.Target(SCREEN_ID, enabled=False),
               X.Target(LAPTOP_ID, 2560, 1600, 165.0, scale=1.25, transform=5)]
    argv, notes = X.build_apply(targets, list(outputs().values()))
    assert argv[:4] == ["xrandr", "--output", "HDMI-1", "--off"]
    assert argv[argv.index("--rotate") + 1] == "left" and argv[argv.index("--reflect") + 1] == "x"
    assert any("no per-monitor fractional scale" in n for n in notes) and "--scale" not in argv
    argv, notes = X.build_apply([X.Target(LAPTOP_ID, 3840, 2400, 60.0)], list(outputs().values()))
    assert argv == [] and "not offered" in notes[0]


def test_find_mode_skips_interlaced_and_respects_tolerance():
    screen = outputs()["HDMI-1"]
    assert screen.find_mode(1920, 1080, 59.94).id == "0x50"
    assert screen.find_mode(1920, 1080, 179.6).id == "0x51"
    assert screen.find_mode(1920, 1080, 144.0) is None


def test_verify_reports_mode_position_primary():
    targets = [X.Target(SCREEN_ID, 1920, 1080, 180.0, x=0, y=260, primary=True)]
    ok = X.verify(targets, list(outputs(screen_mode=("0x51", "180.00"), primary="HDMI-1").values()))
    assert ok and all(c.ok for c in ok)
    bad = {c.name: c for c in X.verify(targets, list(outputs().values()))}
    assert not bad[f"monitor:{targets[0].label}:mode"].ok  # still 60 Hz: M6a falls back / reports
    assert not bad[f"monitor:{targets[0].label}:primary"].ok
    missing = X.verify([X.Target(("SAM", 1, ""))], list(outputs().values()))
    assert [c.ok for c in missing] == [False]
