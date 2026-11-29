"""X11 monitor back-end: xrandr (DSP-008; D13).

Contract (the display module wires it after M6a; this module selects nothing):

  * ``query_argv()`` is the read-only command; ``parse_verbose(text)`` turns ``xrandr --verbose`` output into
    ``Output`` states: connector, connected / enabled / primary, geometry, rotation, the available modes with the
    current / preferred flags, and the EDID identity read from the EDID block xrandr prints (``Monitor``-style
    ``(vendor, product, serial)``, parsed by ``detect.monitor.parse_edid``);
  * ``Target`` is the input: what M6a's ``display/select.py`` decided per monitor — EDID identity, mode
    (width / height / refresh, already the maximum supported one, D13), position, scale, transform, primary,
    enabled. ``match(targets, outputs)`` pairs them BY IDENTITY ONLY, never by connector name (``HDMI-1`` here is
    ``HDMI-A-1`` in the kernel); the connector is only the address xrandr needs at the moment of the call;
  * ``build_apply(targets, outputs)`` -> (argv of ONE ``xrandr`` call for every output, notes): the mode is pinned
    with ``--mode`` + ``--rate``, position with ``--pos``, ``--rotate`` / ``--reflect`` from the Wayland-style
    transform, ``--primary``, ``--off`` for a disabled monitor. X11 has no per-monitor fractional scale: a scale
    other than 1 is reported, not faked with ``--scale``;
  * ``verify(targets, outputs)`` -> ``Check`` per target on a fresh query: the active mode, position and primary
    flag must be the requested ones. A failed mode check is the trigger for M6a's fallback to the next mode.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from fai_linop.core.module import Check
from fai_linop.detect.monitor import parse_edid

Identity = tuple[str, int, str]  # (EDID vendor PNP id, product code, serial) — D13

ROTATIONS = ("normal", "left", "inverted", "right")
# Wayland / profile transform 0-7 -> (xrandr rotation, reflection)
TRANSFORMS: dict[int, tuple[str, str]] = {
    0: ("normal", "normal"), 1: ("left", "normal"), 2: ("inverted", "normal"), 3: ("right", "normal"),
    4: ("normal", "x"), 5: ("left", "x"), 6: ("inverted", "x"), 7: ("right", "x"),
}
REFRESH_TOLERANCE = 0.5  # Hz


@dataclass(frozen=True)
class OutputMode:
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
    """One connector as the back-end reports it (state only, no decisions)."""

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

    def find_mode(self, width: int, height: int, refresh: float) -> OutputMode | None:
        """The mode closest to ``refresh`` with exactly this size (within the tolerance), else None."""
        same = [m for m in self.modes if (m.width, m.height) == (width, height) and not m.interlaced]
        same = [m for m in same if abs(m.refresh - refresh) <= REFRESH_TOLERANCE]
        return min(same, key=lambda m: abs(m.refresh - refresh)) if same else None


@dataclass(frozen=True)
class Target:
    """What the display module asks for one monitor (decided by M6a's selection, D13)."""

    identity: Identity
    width: int = 0
    height: int = 0
    refresh: float = 0.0
    x: int = 0
    y: int = 0
    scale: float = 1.0
    transform: int = 0
    primary: bool = False
    enabled: bool = True
    name: str = ""  # label for reports

    @property
    def label(self) -> str:
        vendor, product, serial = self.identity
        return self.name or f"{vendor} {product:04x}" + (f" #{serial}" if serial else "")


def identity_from_edid(hex_text: str) -> Identity | None:
    try:
        edid = parse_edid(bytes.fromhex(re.sub(r"\s+", "", hex_text)))
    except ValueError:
        return None
    return edid.vendor, edid.product_code, edid.serial


def match(targets: Sequence[Target], outputs: Sequence[Output]) -> tuple[list[tuple[Target, Output]], list[str]]:
    """Pair each target with the connected output of the same EDID identity. Unmatched targets and ambiguous
    identities (two outputs report the same one) are notes — never a guess by connector name (D13)."""
    pairs: list[tuple[Target, Output]] = []
    notes: list[str] = []
    for target in targets:
        found = [o for o in outputs if o.connected and o.identity == target.identity]
        if not found:
            notes.append(f"{target.label}: not connected (no output with this EDID identity) — skipped")
        elif len(found) > 1:
            notes.append(f"{target.label}: {len(found)} outputs report the same EDID identity "
                         f"({', '.join(o.name for o in found)}) — skipped, set it in the display settings")
        else:
            pairs.append((target, found[0]))
    return pairs, notes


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


# ===================================================================== apply
def build_apply(targets: Sequence[Target], outputs: Sequence[Output]) -> tuple[list[str], list[str]]:
    """(argv, notes). ``argv`` is empty when nothing can be applied."""
    pairs, notes = match(targets, outputs)
    argv = ["xrandr"]
    for target, output in pairs:
        argv += ["--output", output.name]
        if not target.enabled:
            argv.append("--off")
            continue
        mode = output.find_mode(target.width, target.height, target.refresh)
        if mode is None:
            notes.append(f"{target.label}: {target.width}x{target.height}@{target.refresh:g} is not offered on "
                         f"{output.name} — skipped (the display module picks the next mode)")
            argv = argv[:-2]
            continue
        rotation, reflection = TRANSFORMS.get(target.transform, ("normal", "normal"))
        argv += ["--mode", f"{mode.width}x{mode.height}", "--rate", f"{mode.refresh:.2f}",
                 "--pos", f"{target.x}x{target.y}", "--rotate", rotation, "--reflect", reflection]
        if target.primary:
            argv.append("--primary")
        if abs(target.scale - 1.0) > 1e-6:
            notes.append(f"{target.label}: scale {target.scale:g} — X11 has no per-monitor fractional scale; not "
                         "applied (use the desktop's DPI / scaling setting)")
    return (argv if len(argv) > 1 else []), notes


def verify(targets: Sequence[Target], outputs: Sequence[Output]) -> list[Check]:
    pairs, notes = match(targets, outputs)
    checks = [Check(f"monitor:{t.label}", False, note) for t, note in zip(_unmatched(targets, pairs), notes)]
    for target, output in pairs:
        name = f"monitor:{target.label}"
        if not target.enabled:
            checks.append(Check(name, not output.enabled, f"{output.name} {'on' if output.enabled else 'off'}"))
            continue
        cur = output.current
        ok_mode = cur is not None and (cur.width, cur.height) == (target.width, target.height) and \
            abs(cur.refresh - target.refresh) <= REFRESH_TOLERANCE
        checks.append(Check(f"{name}:mode", ok_mode, f"{output.name} {cur.text if cur else 'off'} (wanted "
                            f"{target.width}x{target.height}@{target.refresh:g})"))
        checks.append(Check(f"{name}:position", (output.x, output.y) == (target.x, target.y),
                            f"{output.x},{output.y} (wanted {target.x},{target.y})"))
        if target.primary:
            checks.append(Check(f"{name}:primary", output.primary, output.name))
    return checks


def _unmatched(targets: Sequence[Target], pairs: Sequence[tuple[Target, Output]]) -> list[Target]:
    done = {id(t) for t, _ in pairs}
    return [t for t in targets if id(t) not in done]
