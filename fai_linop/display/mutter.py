"""GNOME back-end: Mutter's ``org.gnome.Mutter.DisplayConfig`` D-Bus interface (D13, DSP-004).

Every call goes through the CommandRunner as a ``busctl --user`` command (systemd's D-Bus client, present on every
target distribution); FAI_LinOP never opens the bus itself, so unit tests (FakeRunner) can never reach a live
session bus.

    read   GetCurrentState  (``busctl --json=short``, read-only)  -> serial, monitors + modes, logical monitors
    apply  ApplyMonitorsConfig(serial, method, logical monitors, {})  method 1 = temporary (not saved),
           method 2 = persistent: Mutter itself writes ~/.config/monitors.xml (D13: no hand-written XML)

The module tries the temporary configuration, reads it back, falls back where a mode is not active and only then
applies the same configuration persistently (display/select.py). One output = one logical monitor (no mirroring).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from fai_linop.core.runner import CommandRunner
from fai_linop.display import DisplayError, DisplayState, Output, OutputMode, Target

DEST = "org.gnome.Mutter.DisplayConfig"
OBJECT = "/org/gnome/Mutter/DisplayConfig"
IFACE = "org.gnome.Mutter.DisplayConfig"
APPLY_SIGNATURE = "uua(iiduba(ssa{sv}))a{sv}"
TEMPORARY, PERSISTENT = 1, 2
TIMEOUT = 30.0


def _busctl(*args: str, json_out: bool = False) -> list[str]:
    # "--" ends busctl's options: negative positions such as "-260" must not be read as options
    return ["busctl", "--user", *(["--json=short"] if json_out else []), "call", "--", DEST, OBJECT, IFACE, *args]


READ_ARGV = tuple(_busctl("GetCurrentState", json_out=True))


def _value(props: Any, key: str, default: Any = None) -> Any:
    """A value of an ``a{sv}`` dict as busctl prints it: ``{"key": {"type": "b", "data": true}}``."""
    if not isinstance(props, dict) or key not in props:
        return default
    item = props[key]
    return item.get("data", default) if isinstance(item, dict) and "type" in item else item


def parse_state(text: str) -> DisplayState:
    """Parse ``busctl --json=short call … GetCurrentState``. Raises DisplayError on anything unexpected."""
    try:
        payload = json.loads(text)["data"]
        serial, monitors, logical, props = payload
        placed: dict[str, list[Any]] = {}
        for lm in logical:
            x, y, scale, transform, primary, specs, _ = lm
            for spec in specs:
                placed[str(spec[0])] = [int(x), int(y), float(scale), int(transform), bool(primary)]
        outputs: list[Output] = []
        for mon in monitors:
            spec, modes, mprops = mon
            connector, vendor = str(spec[0]), str(spec[1])
            parsed: list[OutputMode] = []
            current: OutputMode | None = None
            for m in modes:
                mode_id, width, height, refresh, _pref, scales, flags = m
                mode = OutputMode(str(mode_id), int(width), int(height), float(refresh),
                                  preferred=bool(_value(flags, "is-preferred", False)),
                                  interlaced=bool(_value(flags, "is-interlaced", False)),
                                  scales=tuple(float(s) for s in scales))
                parsed.append(mode)
                if _value(flags, "is-current", False):
                    current = mode
            where = placed.get(connector)
            outputs.append(Output(
                connector, tuple(parsed), current if where else None, enabled=where is not None,
                x=where[0] if where else 0, y=where[1] if where else 0, scale=where[2] if where else 1.0,
                transform=where[3] if where else 0, primary=where[4] if where else False, vendor=vendor,
                description=str(_value(mprops, "display-name", "")),
            ))
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise DisplayError(f"unexpected answer from Mutter GetCurrentState: {type(exc).__name__}: {exc}") from None
    return DisplayState(tuple(outputs), int(serial), {"layout-mode": _value(props, "layout-mode")})


def apply_argv(serial: int, targets: Sequence[Target], method: int) -> list[str]:
    """``busctl`` arguments of ApplyMonitorsConfig: arrays are written as a count followed by the items."""
    logical = [t for t in targets if t.mode is not None]
    args: list[str] = [APPLY_SIGNATURE, str(serial), str(method), str(len(logical))]
    for t in logical:
        assert t.mode is not None
        args += [str(t.x), str(t.y), repr(float(t.scale)), str(t.transform), "true" if t.primary else "false",
                 "1", t.connector, t.mode.id, "0"]
    args.append("0")  # properties a{sv}: none
    return _busctl("ApplyMonitorsConfig", *args)


class MutterBackend:
    name = "mutter"
    title = "GNOME (Mutter DisplayConfig over D-Bus)"
    persists_itself = True  # method 2 makes Mutter write ~/.config/monitors.xml
    recovery = (
        "the new layout is first applied TEMPORARILY (not saved) and kept only after every monitor reads back with "
        "its new mode; a mode that does not come up falls back to the next best one",
        "screen dark or wrong after it was kept: switch to a text console (Ctrl+Alt+F3), log in and remove "
        "~/.config/monitors.xml (a copy is in this run's backup folder), then log in to GNOME again",
        "the previous layout is journaled: FAI_LinOP's rollback re-applies it through Mutter",
    )

    def supports(self, facts: dict[str, Any]) -> bool:
        session = getattr(facts.get("system"), "session", None)
        return session is not None and session.desktop == "gnome" and bool(session.dbus)

    def available(self, runner: CommandRunner) -> str:
        return "" if runner.which("busctl") else "busctl (systemd's D-Bus client) is not on PATH"

    def read(self, runner: CommandRunner) -> DisplayState:
        res = runner.run(READ_ARGV, mutating=False, timeout=TIMEOUT)
        if not res.ok:
            raise DisplayError(f"Mutter DisplayConfig is not reachable on the session bus "
                               f"(exit code {res.returncode}): {res.stderr.strip()[:200]}")
        return parse_state(res.stdout)

    def apply(self, runner: CommandRunner, state: DisplayState, targets: Sequence[Target], *,
              persistent: bool) -> str:
        if not any(t.mode is not None for t in targets):
            return "refusing a configuration that disables every monitor"
        res = runner.run(apply_argv(state.serial, targets, PERSISTENT if persistent else TEMPORARY),
                         timeout=TIMEOUT)
        return "" if res.ok else (res.stderr.strip() or f"ApplyMonitorsConfig failed (exit code {res.returncode})")
