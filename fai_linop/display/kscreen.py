"""KDE Plasma monitor back-end: kscreen-doctor (DSP-007; D13).

Contract (the display module wires it after M6a; this module selects nothing):

  * ``query_argv()`` (``kscreen-doctor -j``, read only) and ``parse_json(text, identities)`` -> ``Output`` states
    (shared with ``display/xrandr.py``): name, kscreen id, connected / enabled / primary (Plasma 6 ``priority`` 1,
    Plasma 5 ``primary``), position, scale, rotation, modes with the current / preferred flags. kscreen-doctor
    does not print the EDID, so the caller passes ``identities`` = ``{connector: (vendor, product, serial)}``
    from ``detect.monitor`` (sysfs EDID; on Wayland KWin names outputs after the DRM connector). Matching is
    still by identity only (D13): ``xrandr.match`` pairs each ``Target`` with the output whose EDID identity is
    the same; the connector is just the address kscreen-doctor needs;
  * ``build_apply(targets, outputs, priority=True)`` -> (argv of ONE ``kscreen-doctor`` call, notes):
    ``output.<name>.enable|disable``, ``.mode.<mode id>`` (the exact kscreen mode of the requested size and
    refresh), ``.position.<x>,<y>``, ``.scale.<s>``, ``.rotation.<r>`` and ``.priority.1`` (Plasma 6) or
    ``.primary`` (Plasma 5). KScreen persists the configuration itself;
  * ``verify(targets, outputs)`` is ``xrandr.verify`` on a fresh ``parse_json`` (mode, position, primary),
    plus the scale.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from fai_linop.core.module import Check
from fai_linop.display import xrandr
from fai_linop.display.xrandr import Identity, Output, OutputMode, Target

# KScreen::Output::Rotation flags -> kscreen-doctor rotation words (flipped = mirrored)
ROTATION_FLAGS = {1: "normal", 2: "left", 4: "inverted", 8: "right", 16: "flipped", 32: "flipped90",
                  64: "flipped180", 128: "flipped270"}
# profile / Wayland transform 0-7 -> kscreen-doctor rotation word
TRANSFORMS = {0: "normal", 1: "left", 2: "inverted", 3: "right", 4: "flipped", 5: "flipped90", 6: "flipped180",
              7: "flipped270"}


def query_argv() -> list[str]:
    return ["kscreen-doctor", "-j"]


def parse_json(text: str, identities: Mapping[str, Identity] | None = None) -> tuple[list[Output], bool]:
    """(outputs, uses_priority). Raises ValueError for output that is not kscreen-doctor JSON."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"kscreen-doctor -j: not JSON ({exc})") from exc
    if not isinstance(data, dict) or not isinstance(data.get("outputs"), list):
        raise ValueError("kscreen-doctor -j: no 'outputs' list")
    identities = identities or {}
    outputs: list[Output] = []
    uses_priority = False
    for raw in data["outputs"]:
        out = _output(raw, identities)
        uses_priority = uses_priority or "priority" in raw
        outputs.append(out)
    return outputs, uses_priority


def _output(raw: Mapping[str, Any], identities: Mapping[str, Identity]) -> Output:
    name = str(raw.get("name", ""))
    current_id = str(raw.get("currentModeId", ""))
    preferred = {str(m) for m in raw.get("preferredModes", []) or []}
    modes = []
    for m in raw.get("modes", []) or []:
        size = m.get("size", {}) or {}
        mid = str(m.get("id", ""))
        modes.append(OutputMode(int(size.get("width", 0)), int(size.get("height", 0)),
                                round(float(m.get("refreshRate", 0.0)), 2), mid, current=mid == current_id,
                                preferred=mid in preferred))
    pos = raw.get("pos", {}) or {}
    primary = bool(raw.get("primary", False)) or raw.get("priority") == 1
    out = Output(name, connected=bool(raw.get("connected", False)), enabled=bool(raw.get("enabled", False)),
                 primary=primary, x=int(pos.get("x", 0)), y=int(pos.get("y", 0)),
                 rotation=ROTATION_FLAGS.get(int(raw.get("rotation", 1) or 1), "normal"),
                 scale=float(raw.get("scale", 1.0) or 1.0), modes=modes, identity=identities.get(name),
                 id=str(raw.get("id", "")))
    cur = out.current
    if cur is not None:
        out.width, out.height = cur.width, cur.height
    return out


def _scale(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


def build_apply(targets: Sequence[Target], outputs: Sequence[Output], *, priority: bool = True
                ) -> tuple[list[str], list[str]]:
    """(argv, notes); argv is empty when nothing can be applied."""
    pairs, notes = xrandr.match(targets, outputs)
    argv = ["kscreen-doctor"]
    for target, output in pairs:
        prefix = f"output.{output.name}"
        if not target.enabled:
            argv.append(f"{prefix}.disable")
            continue
        mode = output.find_mode(target.width, target.height, target.refresh)
        if mode is None or not mode.id:
            notes.append(f"{target.label}: {target.width}x{target.height}@{target.refresh:g} is not offered on "
                         f"{output.name} — skipped (the display module picks the next mode)")
            continue
        argv += [f"{prefix}.enable", f"{prefix}.mode.{mode.id}", f"{prefix}.position.{target.x},{target.y}",
                 f"{prefix}.scale.{_scale(target.scale)}",
                 f"{prefix}.rotation.{TRANSFORMS.get(target.transform, 'normal')}"]
        if target.primary:
            argv.append(f"{prefix}.priority.1" if priority else f"{prefix}.primary")
    return (argv if len(argv) > 1 else []), notes


def verify(targets: Sequence[Target], outputs: Sequence[Output]) -> list[Check]:
    checks = xrandr.verify(targets, outputs)
    pairs, _ = xrandr.match(targets, outputs)
    for target, output in pairs:
        if target.enabled:
            checks.append(Check(f"monitor:{target.label}:scale", abs(output.scale - target.scale) < 0.01,
                                f"{output.scale:g} (wanted {target.scale:g})"))
    return checks
