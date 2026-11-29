"""D13 mode selection, layout, verify + fall back (DSP-002, DSP-003, DSP-006, DSP-009) and the M6a test kit.

The kit (imported by test_display_*.py, test_gnome*.py, test_hyprland*.py) fakes the compositors behind the
CommandRunner: ``MutterBus`` answers ``busctl … GetCurrentState / ApplyMonitorsConfig`` and ``HyprBus`` answers
``hyprctl``. Nothing here can reach a real D-Bus session or compositor (an earlier bug: a test reached the real Mutter
bus and hung in jeepney) — every call goes through FakeRunner, and the display package imports no D-Bus library.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from fai_linop.core.runner import FakeRunner, Result
from fai_linop.detect.distro import Distribution
from fai_linop.detect.monitor import Monitor, parse_edid
from fai_linop.detect.session import Session
from fai_linop.display import DisplayState, Output, OutputMode, Target, backends, select_backend
from fai_linop.display.select import (
    Choice,
    apply_with_fallback,
    is_active,
    nearest_scale,
    rank_modes,
    restore_targets,
    select,
    snapshot,
)
from sysroot import build_edid, dtd

REPO = Path(__file__).resolve().parents[2]


# ===================================================================== kit: monitors with EDID identity
def edid_monitor(connector: str, vendor: str, product: int, serial: str = "", name: str = "") -> Monitor:
    """A connected monitor as M2 detects it; the EDID lists one 60 Hz mode only (like the real AUO panel whose
    DisplayID extension M2 does not parse) — modes must come from the compositor."""
    blob = build_edid(vendor=vendor, product=product, serial=0, serial_text=serial, name=name,
                      dtds=[dtd(26850, 1920, 160, 1080, 31)])
    return Monitor(connector, parse_edid(blob))


LAPTOP = edid_monitor("eDP-1", "AUO", 0x9A9F, "", "AUO panel")
EXTERNAL = edid_monitor("HDMI-A-1", "SAM", 0x7255, "HNAW600123", "Odyssey")


def facts(desktop: str = "gnome", *, dbus: bool = True, monitors=(LAPTOP, EXTERNAL), family: str = "arch"):
    session = Session(desktop=desktop, session_type="wayland", display_server="wayland", dbus=dbus)
    return SimpleNamespace(session=session, monitors=tuple(monitors),
                           distribution=Distribution(id=family, family=family))


def mode(w: int, h: int, r: float, *, mid: str = "", preferred: bool = False, interlaced: bool = False,
         scales=(1.0, 1.25, 1.5, 2.0)) -> OutputMode:
    return OutputMode(mid or f"{w}x{h}@{r:.3f}", w, h, r, preferred, interlaced, tuple(scales))


# Modes the compositors offer (refresh rates are data, never constants in the product code)
LAPTOP_MODES = [mode(2560, 1600, 60.0, preferred=True), mode(2560, 1600, 165.002), mode(2560, 1600, 120.0),
                mode(1920, 1200, 165.0), mode(1920, 1080, 60.0)]
EXTERNAL_MODES = [mode(1920, 1080, 60.0, preferred=True), mode(1920, 1080, 180.0), mode(1920, 1080, 144.0),
                  mode(2560, 1440, 60.0, scales=(1.0, 1.25)), mode(1920, 1080, 120.0)]


# ===================================================================== kit: fake Mutter (busctl)
def variant(kind: str, value):
    return {"type": kind, "data": value}


class MutterBus:
    """Stateful fake of org.gnome.Mutter.DisplayConfig behind ``busctl``.

    ``dead`` = mode ids that Mutter accepts but that never become current (cable / port bandwidth);
    ``refused`` = mode ids ApplyMonitorsConfig rejects with an error."""

    def __init__(self, outputs: dict[str, dict], *, dead=(), refused=()):
        self.outputs = outputs  # connector -> {vendor, product, serial, modes, current, x, y, scale, primary, on}
        self.dead, self.refused = set(dead), set(refused)
        self.serial = 1
        self.applied: list[dict] = []  # every ApplyMonitorsConfig: {method, serial, logical}

    @classmethod
    def owner(cls, **kw):
        return cls({
            "eDP-1": {"vendor": "AUO", "product": "0x9a9f", "serial": "0x00000000", "modes": LAPTOP_MODES,
                      "current": LAPTOP_MODES[0].id, "x": 1920, "y": 0, "scale": 1.0, "primary": True, "on": True},
            "HDMI-A-1": {"vendor": "SAM", "product": "Odyssey", "serial": "HNAW600123", "modes": EXTERNAL_MODES,
                         "current": EXTERNAL_MODES[0].id, "x": 0, "y": 0, "scale": 1.0, "primary": False, "on": True},
        }, **kw)

    def attach(self, runner: FakeRunner) -> FakeRunner:
        runner.on(["busctl"], prefix=True, respond=self.respond)
        runner.programs.setdefault("busctl", "/usr/bin/busctl")
        return runner

    def state_json(self) -> str:
        monitors, logical = [], []
        for conn, o in self.outputs.items():
            spec = [conn, o["vendor"], o["product"], o["serial"]]
            modes = [[m.id, m.width, m.height, m.refresh, 1.0, list(m.scales),
                      {"is-current": variant("b", m.id == o["current"] and o["on"]),
                       "is-preferred": variant("b", m.preferred)}] for m in o["modes"]]
            monitors.append([spec, modes, {"display-name": variant("s", conn)}])
            if o["on"]:
                logical.append([o["x"], o["y"], o["scale"], 0, o["primary"], [spec], {}])
        return json.dumps({"type": "ua((ssss)a(siiddada{sv})a{sv})a(iiduba(ssss)a{sv})a{sv}",
                           "data": [self.serial, monitors, logical, {"layout-mode": variant("u", 1)}]})

    def respond(self, argv):
        if "GetCurrentState" in argv:
            return Result(argv, 0, self.state_json())
        args = list(argv[argv.index("ApplyMonitorsConfig") + 1:])
        _sig, serial, method, count = args[:4]
        rest, logical = args[4:], []
        for _ in range(int(count)):
            x, y, scale, transform, primary, n, conn, mode_id, nprops = rest[:9]
            assert n == "1" and nprops == "0"
            logical.append({"x": int(x), "y": int(y), "scale": float(scale), "primary": primary == "true",
                            "connector": conn, "mode": mode_id})
            rest = rest[9:]
        assert rest == ["0"]
        self.applied.append({"method": int(method), "serial": int(serial), "logical": logical})
        if int(serial) != self.serial:
            return Result(argv, 1, "", "Call failed: The requested configuration is based on stale information")
        if any(lm["mode"] in self.refused for lm in logical):
            return Result(argv, 1, "", "Call failed: Invalid mode")
        listed = {lm["connector"] for lm in logical}
        for conn, o in self.outputs.items():
            o["on"] = conn in listed
        for lm in logical:
            o = self.outputs[lm["connector"]]
            if lm["mode"] not in self.dead:
                o["current"] = lm["mode"]
            o.update(x=lm["x"], y=lm["y"], scale=lm["scale"], primary=lm["primary"])
        self.serial += 1
        return Result(argv, 0, "")


# ===================================================================== kit: fake Hyprland (hyprctl)
class HyprBus:
    def __init__(self, outputs: dict[str, dict], *, dead=()):
        self.outputs = outputs  # connector -> {description, modes, current (w, h, r), x, y, scale, on}
        self.dead = set(dead)  # "WxH@R" strings that are accepted but never become active
        self.keywords: list[str] = []

    @classmethod
    def owner(cls, **kw):
        return cls({
            "eDP-1": {"description": "AU Optronics 0x9A9F", "modes": LAPTOP_MODES, "current": (2560, 1600, 60.0),
                      "x": 1920, "y": 0, "scale": 1.0, "on": True},
            "HDMI-A-1": {"description": "Samsung Electric Company Odyssey HNAW600123", "modes": EXTERNAL_MODES,
                         "current": (1920, 1080, 60.0), "x": 0, "y": 0, "scale": 1.0, "on": True},
        }, **kw)

    def attach(self, runner: FakeRunner) -> FakeRunner:
        runner.on(["hyprctl"], prefix=True, respond=self.respond)
        runner.programs.setdefault("hyprctl", "/usr/bin/hyprctl")
        return runner

    def respond(self, argv):
        args = list(argv[1:])
        if args[:1] == ["monitors"]:
            items = []
            for conn, o in self.outputs.items():
                w, h, r = o["current"]
                items.append({"name": conn, "description": o["description"], "width": w, "height": h,
                              "refreshRate": r + 0.004, "x": o["x"], "y": o["y"], "scale": o["scale"],
                              "transform": 0, "disabled": not o["on"],
                              "availableModes": [f"{m.width}x{m.height}@{m.refresh:.2f}Hz" for m in o["modes"]]})
            return Result(argv, 0, json.dumps(items))
        assert args[:2] == ["keyword", "monitor"], args
        value = args[2]
        self.keywords.append(value)
        parts = value.split(",")
        o = self.outputs[parts[0]]
        if parts[1] == "disable":
            o["on"] = False
            return Result(argv, 0, "ok")
        w, rest = parts[1].split("x")
        h, r = rest.split("@")
        x, y = parts[2].split("x")
        if parts[1] not in self.dead:
            o["current"] = (int(w), int(h), float(r))
        o.update(x=int(x), y=int(y), scale=float(parts[3]), on=True)
        return Result(argv, 0, "ok")


def output(conn: str, modes, current_index: int = 0, **kw) -> Output:
    return Output(conn, tuple(modes), modes[current_index], **kw)


# ===================================================================== ranking (DSP-002)
def test_resolution_first_picks_the_largest_mode_then_its_highest_refresh():
    ranked = rank_modes(LAPTOP_MODES, "resolution")
    assert [m.text for m in ranked[:3]] == ["2560x1600@165", "2560x1600@120", "2560x1600@60"]
    ext = rank_modes(EXTERNAL_MODES, "resolution")
    assert ext[0].text == "2560x1440@60"  # max resolution and max refresh cannot coexist: resolution wins (D13)


def test_refresh_first_is_the_configurable_tie_break():
    ext = rank_modes(EXTERNAL_MODES, "refresh")
    assert [m.text for m in ext[:3]] == ["1920x1080@180", "1920x1080@144", "1920x1080@120"]
    assert rank_modes(LAPTOP_MODES, "refresh")[0].text == "2560x1600@165"  # both maxima coexist: same answer


def test_duplicates_collapse_and_interlaced_only_as_last_resort():
    modes = [mode(1920, 1080, 60.0), mode(1920, 1080, 59.94, mid="b"), mode(3840, 2160, 60.0, interlaced=True)]
    ranked = rank_modes(modes)
    assert len(ranked) == 1 and ranked[0].text == "1920x1080@60"
    assert rank_modes([mode(1920, 1080, 60.0, interlaced=True)])[0].interlaced
    with pytest.raises(ValueError):
        rank_modes(modes, "fastest")


def test_nearest_supported_scale():
    assert nearest_scale(1.3, (1.0, 1.25, 1.5)) == 1.25
    assert nearest_scale(1.3, ()) == 1.3


# ===================================================================== layout / identity (D13, DSP-006)
def state_of(*outputs: Output) -> DisplayState:
    return DisplayState(tuple(outputs), serial=7)


def test_select_matches_by_identity_never_by_connector():
    # the profile knows the Samsung by identity; today it hangs on DP-3 (connector names change with the driver)
    samsung_on_dp3 = edid_monitor("DP-3", "SAM", 0x7255, "HNAW600123", "Odyssey")
    layout = [{"vendor": "SAM", "product": 0x7255, "serial": "HNAW600123", "x": 2560, "y": 0, "scale": 1.0,
               "primary": False}]
    state = state_of(output("eDP-1", LAPTOP_MODES, x=0, primary=True, vendor="AUO"),
                     output("DP-3", EXTERNAL_MODES, x=0, vendor="SAM"))
    sel = select(state, [LAPTOP, samsung_on_dp3], layout)
    by = {c.connector: c for c in sel.choices}
    assert by["DP-3"].known and (by["DP-3"].x, by["DP-3"].y) == (2560, 0)
    assert by["DP-3"].mode.text == "2560x1440@60"
    assert not by["eDP-1"].known and by["eDP-1"].mode.text == "2560x1600@165"
    assert [e["vendor"] for e in sel.new_entries] == ["AUO"]  # only the unknown identity is recorded
    entry = sel.new_entries[0]
    assert set(entry) == {"vendor", "product", "serial", "name", "x", "y", "scale", "primary", "transform", "enabled"}
    assert "eDP" not in json.dumps(entry) and "@" not in json.dumps(entry)  # no connector, no mode (D13)


def test_unknown_monitor_keeps_its_place_and_profile_layout_wins():
    layout = [{"vendor": "AUO", "product": 0x9A9F, "x": 1920, "y": -260, "scale": 1.25, "primary": True}]
    state = state_of(output("eDP-1", LAPTOP_MODES, x=0, vendor="AUO"),
                     output("HDMI-A-1", EXTERNAL_MODES, x=2560, y=0, vendor="SAM"))
    sel = select(state, [LAPTOP, EXTERNAL], layout)
    by = {c.connector: c for c in sel.choices}
    t = by["eDP-1"].target()
    assert (t.x, t.y, t.scale, t.primary) == (1920, -260, 1.25, True)
    assert by["HDMI-A-1"].target().primary is False  # exactly one primary
    # the Samsung's chosen mode (2560x1440) changes its size: it is moved right of the laptop instead of overlapping
    assert by["HDMI-A-1"].x == 1920 + round(2560 / 1.25)


def test_no_identity_or_vendor_mismatch_is_left_alone():
    no_edid = Monitor("DP-2")
    state = state_of(output("DP-2", EXTERNAL_MODES, primary=True), output("eDP-1", LAPTOP_MODES, vendor="BOE"))
    sel = select(state, [no_edid, LAPTOP], [])
    assert all(c.fixed for c in sel.choices) and not sel.changing and not sel.new_entries
    text = " ".join(sel.notes)
    assert "no usable EDID identity" in text and "vendor BOE but the EDID says AUO" in text


def test_disabled_in_profile_and_not_connected_note():
    layout = [{"vendor": "SAM", "product": 0x7255, "serial": "HNAW600123", "enabled": False},
              {"vendor": "DEL", "product": 1, "name": "office monitor"}]
    state = state_of(output("eDP-1", LAPTOP_MODES, vendor="AUO"), output("HDMI-A-1", EXTERNAL_MODES, vendor="SAM"))
    sel = select(state, [LAPTOP, EXTERNAL], layout)
    ext = next(c for c in sel.choices if c.connector == "HDMI-A-1")
    assert ext.target().mode is None and ext.changes() == ["disable"]
    assert "office monitor: in the profile but not connected" in sel.notes


def test_nothing_changes_when_best_mode_and_layout_are_active():
    state = state_of(output("eDP-1", LAPTOP_MODES, 1, primary=True, vendor="AUO"))
    layout = [{"vendor": "AUO", "product": 0x9A9F, "primary": True}]
    assert select(state, [LAPTOP], layout).changing == []


# ===================================================================== fallback loop (DSP-003)
class Scripted:
    """A minimal back-end over a MutterBus, to drive apply_with_fallback directly."""

    name, title, persists_itself, recovery = "mutter", "fake", True, ()

    def __init__(self, bus: MutterBus, runner: FakeRunner):
        from fai_linop.display.mutter import MutterBackend

        self.real = MutterBackend()
        self.bus, self.runner = bus, bus.attach(runner)

    def read(self, runner):
        return self.real.read(runner)

    def apply(self, runner, state, targets, *, persistent):
        return self.real.apply(runner, state, targets, persistent=persistent)


def choices_for(backend, runner, layout=(), tie_break="resolution"):
    return select(backend.read(runner), [LAPTOP, EXTERNAL], list(layout), tie_break).choices


def test_fallback_to_next_mode_when_a_mode_does_not_become_active():
    bus = MutterBus.owner(dead={EXTERNAL_MODES[3].id, EXTERNAL_MODES[1].id})  # 2560x1440 and 180 Hz never come up
    runner = FakeRunner()
    backend = Scripted(bus, runner)
    choices = choices_for(backend, runner)
    outcome = apply_with_fallback(backend, runner, choices)
    assert outcome.ok and outcome.persisted
    ext = next(c for c in choices if c.connector == "HDMI-A-1")
    assert ext.mode.text == "1920x1080@144"  # resolution first: 2560x1440@60 dead -> 1920x1080@180 dead -> 144
    assert any("2560x1440@60 did not become active" in m for m in outcome.messages)
    assert [a["method"] for a in bus.applied] == [1, 1, 1, 2]  # temporary until verified, then persistent once


def test_refused_configuration_lowers_the_heaviest_output_first():
    bus = MutterBus.owner(refused={LAPTOP_MODES[1].id})
    runner = FakeRunner()
    backend = Scripted(bus, runner)
    choices = choices_for(backend, runner)
    outcome = apply_with_fallback(backend, runner, choices)
    assert outcome.ok
    assert next(c for c in choices if c.connector == "eDP-1").mode.text == "2560x1600@120"
    assert any("refused by the compositor" in m for m in outcome.messages)


def test_nothing_left_to_try_keeps_nothing():
    bus = MutterBus.owner(dead={m.id for m in LAPTOP_MODES})
    bus.outputs["eDP-1"]["current"] = "a mode Mutter no longer lists"  # nothing to keep by accident
    runner = FakeRunner()
    backend = Scripted(bus, runner)
    outcome = apply_with_fallback(backend, runner, choices_for(backend, runner))
    assert not outcome.ok and not outcome.persisted
    assert 2 not in [a["method"] for a in bus.applied]  # never persisted
    assert any("no working configuration found" in m for m in outcome.messages)


def test_dry_run_applies_once_and_verifies_nothing():
    bus = MutterBus.owner()
    runner = FakeRunner(dry_run=True)
    backend = Scripted(bus, runner)
    outcome = apply_with_fallback(backend, runner, choices_for(backend, runner), dry_run=True)
    assert outcome.ok and outcome.attempts == 1 and bus.applied == [] and runner.executed_mutating == []


# ===================================================================== rollback targets (DSP-009)
def test_snapshot_and_restore_by_identity_on_new_connectors():
    before = state_of(output("eDP-1", LAPTOP_MODES, x=1920, primary=True), output("HDMI-A-1", EXTERNAL_MODES))
    snap = snapshot(before, [LAPTOP, EXTERNAL])
    assert snap[0]["identity"] == ["AUO", 0x9A9F, ""] and snap[0]["width"] == 2560
    moved = edid_monitor("DP-1", "SAM", 0x7255, "HNAW600123", "Odyssey")  # Samsung re-plugged elsewhere
    now = state_of(output("eDP-1", LAPTOP_MODES, 1), output("DP-1", EXTERNAL_MODES, 1))
    targets, problems = restore_targets(snap, now, [LAPTOP, moved])
    by = {t.connector: t for t in targets}
    assert problems == [] and by["DP-1"].mode.text == "1920x1080@60" and by["eDP-1"].x == 1920
    gone, problems = restore_targets(snap, state_of(output("eDP-1", LAPTOP_MODES)), [LAPTOP])
    assert "not connected now" in problems[0] and len(gone) == 1


def test_is_active_and_disable():
    st = state_of(output("eDP-1", LAPTOP_MODES, 1))
    assert is_active(st, Target("eDP-1", LAPTOP_MODES[1]))
    assert not is_active(st, Target("eDP-1", LAPTOP_MODES[0]))
    assert is_active(st, Target("DP-9", None))


def test_choice_reports_what_changes():
    was = output("eDP-1", LAPTOP_MODES, x=0, primary=True)
    c = Choice("eDP-1", ("AUO", 1, ""), "AUO panel (eDP-1)", rank_modes(LAPTOP_MODES), was.current, x=10,
               primary=True, was=was)
    assert c.changes() == ["mode 2560x1600@60 → 2560x1600@165", "position 0,0 → 10,0"]


# ===================================================================== back-end registry
def x11(desktop: str, *, dbus: bool = True, remote: bool = False):
    session = Session(desktop=desktop, session_type="x11", display_server="x11", dbus=dbus, remote=remote)
    return {"system": SimpleNamespace(session=session, monitors=(LAPTOP, EXTERNAL))}


def test_backend_selection_is_explicit_and_never_crashes():
    def name(facts_):
        backend = select_backend(facts_)
        return backend.name if backend else None

    assert name({"system": facts("gnome")}) == "mutter" and name(x11("gnome")) == "mutter"
    assert name({"system": facts("hyprland")}) == "hyprland"
    assert name({"system": facts("kde")}) == "kscreen" and name(x11("kde")) == "kscreen"
    assert name(x11("xfce")) == "xrandr" and name(x11("mate")) == "xrandr" and name(x11("")) == "xrandr"
    # a session whose own back-end cannot run is never stolen by xrandr (no fight with monitors.xml / KScreen)
    assert name(x11("gnome", dbus=False)) is None and name(x11("kde", dbus=False)) is None
    assert name({"system": facts("gnome", dbus=False)}) is None
    assert name({"system": facts("sway")}) is None and name({"system": facts("xfce")}) is None  # Wayland, no tool
    assert name(x11("xfce", remote=True)) is None  # X forwarded over SSH
    assert name({"system": SimpleNamespace(session=None)}) is None and name({}) is None
    assert [b.name for b in backends()] == ["mutter", "hyprland", "kscreen", "xrandr"]  # explicit order


# ===================================================================== guards
PRODUCT_DIRS = (REPO / "fai_linop" / "display", REPO / "fai_linop" / "desktop")


@pytest.mark.parametrize("path", sorted(p for d in PRODUCT_DIRS for p in d.rglob("*.py")), ids=lambda p: p.name)
def test_no_hard_coded_refresh_rates(path):
    """D13: the owner's 180 / 165 Hz (and any other rate) are detected, never written in the code."""
    text = path.read_text(encoding="utf-8")
    assert not re.search(r"(?<![\w.])(180|165)(?![\w])", text), path
    assert not re.search(r"\d{3,4}x\d{3,4}@\d", text), path  # no literal WxH@R mode either


@pytest.mark.parametrize("path", sorted((REPO / "fai_linop" / "display").rglob("*.py")), ids=lambda p: p.name)
def test_display_never_opens_a_bus_itself(path):
    """Only the CommandRunner talks to Mutter / Hyprland (busctl, hyprctl); no D-Bus library is imported."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not names & {"jeepney", "dbus", "gi", "dbus_next", "pydbus", "socket"}
