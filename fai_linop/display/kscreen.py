"""KDE Plasma monitor back-end of ``display.monitors``: kscreen-doctor (DSP-007; D13).

    read    ``kscreen-doctor -j`` (read-only) -> ``parse_json`` (name, kscreen id, connected / enabled / primary —
            Plasma 6 ``priority`` 1, Plasma 5 ``primary`` —, position, scale, rotation, modes with the current /
            preferred flags) -> ``to_state`` (display's ``DisplayState``, connected outputs only; mode ids are
            kscreen's own, ``extra["priority"]`` says which primary syntax this Plasma speaks)
    apply   ONE ``kscreen-doctor`` call (``apply_argv``): ``output.<name>.enable|disable``, ``.mode.<kscreen mode
            id>``, ``.position.<x>,<y>``, ``.scale.<s>``, ``.rotation.<r>`` and ``.priority.1`` (Plasma 6) or
            ``.primary`` (Plasma 5)

Identity: kscreen-doctor does not print the EDID. On Wayland KWin names outputs after the DRM connector, so
``display/select.py`` finds each output's EDID identity in the M2 monitors (sysfs) by that name and matches the
profile by identity only (D13). On a Plasma X11 session the names are X11's (``HDMI-1``) and usually match no
kernel connector: such an output has no identity and is left exactly as it is (reported, never guessed).
Mode choice, verification and fall-back are ``display/select.py`` (no second algorithm here).

Persistence: kscreen-doctor has no temporary mode — KScreen / KWin save every applied configuration themselves
(Plasma 6: ``~/.config/kwinoutputconfig.json``, Plasma 5: ``~/.local/share/kscreen/``). ``persists_itself`` is True;
``apply(persistent=True)`` therefore sends nothing more: the configuration that was verified is already saved.
A fallback attempt is saved too until the next one replaces it — the recovery text says so.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from fai_linop.core.runner import CommandRunner
from fai_linop.display import DisplayError, DisplayState, Identity, Target
from fai_linop.display import Output as StateOutput
from fai_linop.display import OutputMode as StateMode
from fai_linop.display.xrandr import Output, OutputMode

# KScreen::Output::Rotation flags -> kscreen-doctor rotation words (flipped = mirrored)
ROTATION_FLAGS = {1: "normal", 2: "left", 4: "inverted", 8: "right", 16: "flipped", 32: "flipped90",
                  64: "flipped180", 128: "flipped270"}
# profile / Wayland transform 0-7 -> kscreen-doctor rotation word
TRANSFORMS = {0: "normal", 1: "left", 2: "inverted", 3: "right", 4: "flipped", 5: "flipped90", 6: "flipped180",
              7: "flipped270"}
ROTATION_TRANSFORM = {word: transform for transform, word in TRANSFORMS.items()}
TIMEOUT = 30.0


def query_argv() -> list[str]:
    return ["kscreen-doctor", "-j"]


def parse_json(text: str, identities: Mapping[str, Identity] | None = None) -> tuple[list[Output], bool]:
    """(outputs, uses_priority). Raises ValueError for output that is not kscreen-doctor JSON. ``identities``
    (connector -> EDID identity) is optional: the display module leaves the lookup to ``select``."""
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


def to_state(outputs: Sequence[Output], uses_priority: bool) -> DisplayState:
    """Connected outputs as display's ``DisplayState`` (kscreen accepts any scale, so no scale list)."""
    states: list[StateOutput] = []
    for out in outputs:
        if not out.connected:
            continue
        modes = tuple(StateMode(m.id, m.width, m.height, m.refresh, m.preferred, m.interlaced) for m in out.modes)
        current = next((s for s, m in zip(modes, out.modes) if m.current), None) if out.enabled else None
        states.append(StateOutput(out.name, modes, current, enabled=out.enabled, x=out.x, y=out.y, scale=out.scale,
                                  transform=ROTATION_TRANSFORM.get(out.rotation, 0), primary=out.primary,
                                  identity=out.identity))
    return DisplayState(tuple(states), extra={"priority": uses_priority})


def _scale(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


def apply_argv(state: DisplayState, targets: Sequence[Target]) -> tuple[list[str], str]:
    """(argv of ONE kscreen-doctor call, error). The mode is kscreen's own id of the mode ``select`` chose from this
    state; a target whose output or mode id is gone is an error, nothing is guessed."""
    priority = bool(state.extra.get("priority", True))
    argv = ["kscreen-doctor"]
    for t in sorted(targets, key=lambda t: t.mode is None):  # enable first, disable last
        out = state.output(t.connector)
        if out is None:
            return [], f"{t.connector}: no longer connected"
        prefix = f"output.{t.connector}"
        if t.mode is None:
            argv.append(f"{prefix}.disable")
            continue
        if not t.mode.id or not any(m.id == t.mode.id for m in out.modes):
            return [], f"{t.connector}: mode {t.mode.text} has no kscreen mode id"
        argv += [f"{prefix}.enable", f"{prefix}.mode.{t.mode.id}", f"{prefix}.position.{t.x},{t.y}",
                 f"{prefix}.scale.{_scale(t.scale)}", f"{prefix}.rotation.{TRANSFORMS.get(t.transform, 'normal')}"]
        if t.primary:
            argv.append(f"{prefix}.priority.1" if priority else f"{prefix}.primary")
    return (argv if len(argv) > 1 else []), ""


class KScreenBackend:
    name = "kscreen"
    title = "KDE Plasma (kscreen-doctor)"
    persists_itself = True  # KScreen / KWin save every applied configuration themselves (no temporary mode)
    recovery = (
        "kscreen-doctor has no temporary mode: KScreen saves every attempt at once; each one is read back and a "
        "mode that does not come up is replaced by the next best one automatically",
        "screen dark or wrong: switch to a text console (Ctrl+Alt+F3) and run `kscreen-doctor output.<name>.mode."
        "<id>` from your session, or remove ~/.config/kwinoutputconfig.json (Plasma 6) / ~/.local/share/kscreen "
        "(Plasma 5) and log in again",
        "the previous layout is journaled: FAI_LinOP's rollback re-applies it with kscreen-doctor",
    )

    def supports(self, facts: dict[str, Any]) -> bool:
        session = getattr(facts.get("system"), "session", None)
        return session is not None and session.desktop == "kde" and bool(session.dbus)

    def available(self, runner: CommandRunner) -> str:
        return "" if runner.which("kscreen-doctor") else "kscreen-doctor is not on PATH (install kscreen)"

    def read(self, runner: CommandRunner) -> DisplayState:
        res = runner.run(query_argv(), mutating=False, timeout=TIMEOUT)
        if not res.ok:
            raise DisplayError(f"kscreen-doctor -j failed (exit code {res.returncode}): {res.stderr.strip()[:200]}")
        try:
            outputs, uses_priority = parse_json(res.stdout)
        except (ValueError, TypeError, AttributeError) as exc:
            raise DisplayError(f"unexpected answer from kscreen-doctor -j: {exc}") from None
        return to_state(outputs, uses_priority)

    def apply(self, runner: CommandRunner, state: DisplayState, targets: Sequence[Target], *,
              persistent: bool) -> str:
        if not any(t.mode is not None for t in targets):
            return "refusing a configuration that disables every monitor"
        if persistent:  # the verified configuration was saved by KScreen when it was applied
            return ""
        argv, err = apply_argv(state, targets)
        if err or not argv:
            return err
        res = runner.run(argv, timeout=TIMEOUT)
        return "" if res.ok else (res.stderr.strip()[:200] or f"kscreen-doctor failed (exit code {res.returncode})")
