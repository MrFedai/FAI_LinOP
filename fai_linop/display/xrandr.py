"""X11 monitor back-end of ``display.monitors``: xrandr (DSP-008; D13).

    read    ``xrandr --verbose`` (read-only) -> ``parse_verbose`` (connector, connected / enabled / primary,
            geometry, rotation / reflection, modes with the current / preferred flags, and the EDID identity from
            the EDID block xrandr prints, parsed by ``detect.monitor.parse_edid``) -> ``to_state`` (display's
            ``DisplayState``; connected outputs only, each with ``Output.identity`` set)
    apply   ONE ``xrandr`` call for every output (``apply_argv``): ``--mode`` + ``--rate``, ``--pos``, ``--rotate`` /
            ``--reflect`` from the Wayland-style transform, ``--primary``, ``--off`` for a disabled monitor

Identity: X11 names its outputs differently from the kernel (``HDMI-1`` / ``HDMI-A-0`` here is ``HDMI-A-1`` in
sysfs), so the identity comes from the EDID xrandr prints and ``display/select.py`` matches by it — never by
connector name (D13); the connector is only the address xrandr needs at the moment of the call. Mode choice,
verification and fall-back are ``display/select.py`` (no second algorithm here).

Scale: X11 has no per-monitor fractional scale, so every mode offers scale 1 only — ``select`` reports a profile
scale other than 1 and uses 1; it is never faked with ``--scale``.

Persistence: X11 keeps no monitor configuration. ``persists_itself`` is False and nothing is written: the layout
lasts until the X session ends (log out / reboot) — the plan's recovery text says so. No autostart file is invented.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from fai_linop.core.runner import CommandRunner
from fai_linop.detect.monitor import parse_edid
from fai_linop.display import DisplayError, DisplayState, Identity, Target
from fai_linop.display import Output as StateOutput
from fai_linop.display import OutputMode as StateMode

ROTATIONS = ("normal", "left", "inverted", "right")
# Wayland / profile transform 0-7 -> (xrandr rotation, reflection)
TRANSFORMS: dict[int, tuple[str, str]] = {
    0: ("normal", "normal"), 1: ("left", "normal"), 2: ("inverted", "normal"), 3: ("right", "normal"),
    4: ("normal", "x"), 5: ("left", "x"), 6: ("inverted", "x"), 7: ("right", "x"),
}
TIMEOUT = 20.0


@dataclass(frozen=True)
class OutputMode:
    """One mode as the parser found it (``to_state`` turns it into display's ``OutputMode``)."""

    width: int
    height: int
    refresh: float
    id: str = ""  # xrandr mode id (0x47) / kscreen mode id
    current: bool = False
    preferred: bool = False
    interlaced: bool = False

    @property
    def text(self) -> str:
        return f"{self.width}x{self.height}@{self.refresh:.2f}"


@dataclass
class Output:
    """One connector as the parser found it, connected or not (state only, no decisions; ``to_state`` turns the
    connected ones into display's ``Output``). Shared with ``display/kscreen.py``."""

    name: str
    connected: bool = False
    enabled: bool = False
    primary: bool = False
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    rotation: str = "normal"
    reflection: str = "normal"
    scale: float = 1.0
    modes: list[OutputMode] = field(default_factory=list)
    identity: Identity | None = None
    id: str = ""  # kscreen output id

    @property
    def current(self) -> OutputMode | None:
        return next((m for m in self.modes if m.current), None)


def identity_from_edid(hex_text: str) -> Identity | None:
    try:
        edid = parse_edid(bytes.fromhex(re.sub(r"\s+", "", hex_text)))
    except ValueError:
        return None
    return edid.vendor, edid.product_code, edid.serial


# ===================================================================== parse
_HEADER = re.compile(r"^(?P<name>\S+) (?P<state>connected|disconnected|unknown connection)(?P<rest>.*)$")
_GEOMETRY = re.compile(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)")
_MODE = re.compile(r"^\s+(?P<w>\d+)x(?P<h>\d+)(?P<i>i?)\s+\((?P<id>0x[0-9a-f]+)\)\s+[\d.]+MHz(?P<flags>.*)$")
_VCLOCK = re.compile(r"^\s+v:.*clock\s+(?P<hz>[\d.]+)Hz")
_SIMPLE_MODE = re.compile(r"^\s{3}(?P<w>\d+)x(?P<h>\d+)(?P<i>i?)\s+(?P<rates>.+)$")


def query_argv() -> list[str]:
    return ["xrandr", "--verbose"]


def parse_verbose(text: str) -> list[Output]:
    """Parse ``xrandr --verbose`` (and, as a fallback, plain ``xrandr`` mode lines without EDID)."""
    outputs: list[Output] = []
    out: Output | None = None
    edid: list[str] | None = None
    pending: dict[str, object] | None = None
    for line in text.splitlines():
        head = _HEADER.match(line)
        if head:
            out = Output(head.group("name"), connected=head.group("state") == "connected")
            outputs.append(out)
            rest = head.group("rest")
            out.primary = " primary" in rest
            geo = _GEOMETRY.search(rest)
            if geo:
                out.width, out.height, out.x, out.y = (int(v) for v in geo.groups())
                out.enabled = True
                after = rest[geo.end():]
                after = re.sub(r"^\s*\(0x[0-9a-f]+\)", "", after)  # verbose: current mode id
                words = after.split("(")[0].split()
                out.rotation = next((w for w in words if w in ROTATIONS), "normal")
                if "X" in words and "Y" in words:
                    out.reflection = "xy"
                elif "X" in words:
                    out.reflection = "x"
                elif "Y" in words:
                    out.reflection = "y"
            edid = pending = None
            continue
        if out is None:
            continue
        if line.strip() == "EDID:":
            edid = []
            continue
        if edid is not None:
            if re.fullmatch(r"\s+[0-9a-f]{32}", line):
                edid.append(line.strip())
                continue
            out.identity = identity_from_edid("".join(edid))
            edid = None
        mode = _MODE.match(line)
        if mode:
            pending = {"w": int(mode.group("w")), "h": int(mode.group("h")), "id": mode.group("id"),
                       "i": bool(mode.group("i")), "flags": mode.group("flags")}
            continue
        clock = _VCLOCK.match(line)
        if clock and pending is not None:
            flags = str(pending["flags"])
            out.modes.append(OutputMode(int(pending["w"]), int(pending["h"]),  # type: ignore[call-overload]
                                        round(float(clock.group("hz")), 2), str(pending["id"]),
                                        current="*current" in flags, preferred="+preferred" in flags,
                                        interlaced=bool(pending["i"])))
            pending = None
            continue
        simple = _SIMPLE_MODE.match(line)
        if simple and pending is None:
            for token in simple.group("rates").split():
                m = re.fullmatch(r"([\d.]+)(\*?)(\+?)", token)
                if re.fullmatch(r"\*?\+?", token) and out.modes:  # "60.00 +": the flags after a space
                    last = out.modes[-1]
                    out.modes[-1] = OutputMode(last.width, last.height, last.refresh, last.id,
                                               current=last.current or "*" in token,
                                               preferred=last.preferred or "+" in token, interlaced=last.interlaced)
                elif m:
                    out.modes.append(OutputMode(int(simple.group("w")), int(simple.group("h")),
                                                round(float(m.group(1)), 2), current=bool(m.group(2)),
                                                preferred=bool(m.group(3)), interlaced=bool(simple.group("i"))))
    if edid is not None and out is not None:
        out.identity = identity_from_edid("".join(edid))
    return outputs




# ===================================================================== DisplayState
def transform_of(rotation: str, reflection: str) -> int:
    """xrandr rotation + reflection -> the Wayland-style transform 0-7 (inverse of ``TRANSFORMS``); a Y or XY
    reflection is the same picture as a half turn plus an X reflection / a half turn."""
    turn = ROTATIONS.index(rotation) if rotation in ROTATIONS else 0
    if reflection in ("y", "xy"):
        turn = (turn + 2) % 4
        reflection = "x" if reflection == "y" else "normal"
    return turn + (4 if reflection == "x" else 0)


def to_state(outputs: Sequence[Output]) -> DisplayState:
    """Connected outputs as display's ``DisplayState``. Every mode offers scale 1 only (X11 has no per-monitor
    fractional scale), so ``select`` keeps scale 1 and says so."""
    states: list[StateOutput] = []
    for out in outputs:
        if not out.connected:
            continue
        modes = tuple(StateMode(m.id or m.text, m.width, m.height, m.refresh, m.preferred, m.interlaced, (1.0,))
                      for m in out.modes)
        current = next((s for s, m in zip(modes, out.modes) if m.current), None) if out.enabled else None
        states.append(StateOutput(out.name, modes, current, enabled=out.enabled, x=out.x, y=out.y, scale=1.0,
                                  transform=transform_of(out.rotation, out.reflection), primary=out.primary,
                                  identity=out.identity))
    return DisplayState(tuple(states))


# ===================================================================== apply
def apply_argv(state: DisplayState, targets: Sequence[Target]) -> tuple[list[str], str]:
    """(argv of ONE xrandr call for every target, error). The mode is pinned by size + ``--rate`` (the mode the
    compositor listed, chosen by ``select``); a target whose output is gone is an error, nothing is guessed."""
    argv = ["xrandr"]
    for t in sorted(targets, key=lambda t: t.mode is None):  # enable first, disable last
        if state.output(t.connector) is None:
            return [], f"{t.connector}: no longer connected"
        argv += ["--output", t.connector]
        if t.mode is None:
            argv.append("--off")
            continue
        m = t.mode
        rotation, reflection = TRANSFORMS.get(t.transform, ("normal", "normal"))
        argv += ["--mode", f"{m.width}x{m.height}{'i' if m.interlaced else ''}", "--rate", f"{m.refresh:.2f}",
                 "--pos", f"{t.x}x{t.y}", "--rotate", rotation, "--reflect", reflection]
        if t.primary:
            argv.append("--primary")
    return (argv if len(argv) > 1 else []), ""


class XrandrBackend:
    name = "xrandr"
    title = "X11 (xrandr)"
    persists_itself = False  # X11 keeps no monitor configuration; FAI_LinOP writes none either
    recovery = (
        "X11 keeps no monitor configuration: the new layout lasts until you log out — run `linop` again after the "
        "next login, or save it in your desktop's own display settings (XFCE: Settings → Display); no autostart "
        "file is written",
        "every change is applied with ONE xrandr call and read back; a mode that does not come up falls back to the "
        "next best one, a refused one lowers the heaviest output first",
        "screen dark or wrong: wait for the fallback, else log out and back in (X11 forgets the layout) or switch to "
        "a text console (Ctrl+Alt+F3); FAI_LinOP's rollback re-applies the journaled previous layout with xrandr",
    )

    def supports(self, facts: dict[str, Any]) -> bool:
        """A local X11 session that no earlier back-end owns (never GNOME / Hyprland / KDE, never over SSH)."""
        session = getattr(facts.get("system"), "session", None)
        return session is not None and session.display_server == "x11" and not session.remote and \
            session.desktop not in ("gnome", "hyprland", "kde")

    def available(self, runner: CommandRunner) -> str:
        return "" if runner.which("xrandr") else "xrandr is not on PATH (install xorg-xrandr / x11-xserver-utils)"

    def read(self, runner: CommandRunner) -> DisplayState:
        res = runner.run(query_argv(), mutating=False, timeout=TIMEOUT)
        if not res.ok:
            raise DisplayError(f"xrandr --verbose failed (exit code {res.returncode}): {res.stderr.strip()[:200]}")
        state = to_state(parse_verbose(res.stdout))
        if not state.outputs:
            raise DisplayError("xrandr --verbose lists no connected output")
        return state

    def apply(self, runner: CommandRunner, state: DisplayState, targets: Sequence[Target], *,
              persistent: bool) -> str:
        """``persistent`` changes nothing: X11 has no saved configuration (``persists_itself`` is False, so the
        display module never asks for it)."""
        if not any(t.mode is not None for t in targets):
            return "refusing a configuration that disables every monitor"
        argv, err = apply_argv(state, targets)
        if err or not argv:
            return err
        res = runner.run(argv, timeout=TIMEOUT)
        return "" if res.ok else (res.stderr.strip()[:200] or f"xrandr failed (exit code {res.returncode})")
