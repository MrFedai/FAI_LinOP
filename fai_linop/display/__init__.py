"""Display back-ends (D13, DSP-002…DSP-006, DSP-009, ARCHITECTURE §10).

The ``display.monitors`` module (``display/monitors.py``) is back-end neutral: it asks the selected back-end for the
current state, chooses the modes and the layout (``display/select.py``), applies them through the back-end, verifies
the result, falls back to the next best mode when one does not become active, and reports.

Back-end contract — a back-end is a plain object with:

    name: str                                   short label ("mutter", "hyprland", "kscreen", "xrandr")
    title: str                                  what the summary shows ("GNOME (Mutter DisplayConfig)")
    supports(facts) -> bool                     facts = ``ctx.facts``; ``facts["system"]`` is the M2 SystemInfo
                                                (session desktop / type / D-Bus, monitors with EDID identity)
    available(runner) -> str                    "" when its tools are usable, else the reason (validate())
    read(runner) -> DisplayState                current state, READ-ONLY (``mutating=False``): every connected
                                                output with its connector, current mode, the modes the
                                                compositor offers and its place in the layout (x, y, scale,
                                                transform, primary, enabled). Raises ``DisplayError``.
    apply(runner, state, targets, *, persistent) -> str
                                                apply ``targets`` (one ``Target`` per output; ``mode=None``
                                                disables it) on top of ``state`` (Mutter needs its serial);
                                                ``persistent=False`` = try it (Mutter: temporary config, not
                                                written to monitors.xml), ``persistent=True`` = keep it.
                                                Returns "" on success, else the error text. Mutating calls only.
    persists_itself: bool                       True when ``apply(persistent=True)`` makes it permanent
                                                (Mutter writes ~/.config/monitors.xml; KScreen saves every change
                                                itself); False when permanence is a config file FAI_LinOP writes
                                                (Hyprland: the D18 #2 monitor block) or does not exist (X11)
    recovery: tuple[str, ...]                   what the user does when the screen stays dark and how long the
                                                layout lasts (shown in the plan)

Verification is generic: after ``apply`` the module calls ``read`` again and compares each output's current mode
with the target (``select.is_active``). Modes come from the COMPOSITOR (Mutter state, ``hyprctl monitors``), never
from the EDID: the M2 EDID parser does not read DisplayID extensions (a real AUO panel listed only its 60 Hz mode).
The EDID gives the identity only (vendor / product / serial, D13); connectors are the live link, never stored.
A back-end that reads the EDID itself (xrandr prints it) sets ``Output.identity``; otherwise ``select`` looks the
identity up in the M2 monitors by connector (Mutter, Hyprland and KWin name outputs after the DRM connector).

Adding a back-end is ONE line in ``_backends`` below; the first back-end whose ``supports(facts)`` is true is used
(explicit order, no import magic). Each ``supports`` checks the session desktop itself, so the order is a second
guard: GNOME -> mutter, Hyprland -> hyprland, KDE Plasma -> kscreen, any other local X11 session -> xrandr;
everything else (other Wayland compositors, no graphical session) has no back-end and is reported as unsupported.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from fai_linop.core.errors import LinopError
from fai_linop.core.runner import CommandRunner

Identity = tuple[str, int, str]  # (EDID PNP vendor, product code, serial) — D13 match key


class DisplayError(LinopError):
    """A back-end could not read or parse the compositor's state."""


@dataclass(frozen=True)
class OutputMode:
    """One mode the compositor offers for an output. ``id`` is the back-end's own handle (Mutter mode id,
    Hyprland ``WxH@R``)."""

    id: str
    width: int
    height: int
    refresh: float  # Hz
    preferred: bool = False
    interlaced: bool = False
    scales: tuple[float, ...] = ()  # Mutter: supported scales of this mode

    @property
    def text(self) -> str:
        return f"{self.width}x{self.height}{'i' if self.interlaced else ''}@{self.refresh:.2f}".rstrip("0").rstrip(".")

    @property
    def pixels(self) -> int:
        return self.width * self.height

    def same(self, other: OutputMode | None) -> bool:
        """Same size and refresh (±0.5 Hz: compositors round differently)."""
        return other is not None and (self.width, self.height, self.interlaced) == \
            (other.width, other.height, other.interlaced) and abs(self.refresh - other.refresh) < 0.5


@dataclass(frozen=True)
class Output:
    """A connected output as the compositor sees it now."""

    connector: str  # live link only, never stored (D13)
    modes: tuple[OutputMode, ...] = ()
    current: OutputMode | None = None
    enabled: bool = True
    x: int = 0
    y: int = 0
    scale: float = 1.0
    transform: int = 0
    primary: bool | None = False  # None = the compositor has no primary monitor (Hyprland)
    vendor: str = ""  # what the compositor reports (Mutter: PNP id) — a cross-check of the EDID identity
    description: str = ""  # Hyprland "desc:" string / Mutter display name, reports only
    identity: Identity | None = None  # EDID identity read by the back-end itself (xrandr --verbose); else from M2


@dataclass(frozen=True)
class DisplayState:
    outputs: tuple[Output, ...] = ()
    serial: int = 0  # Mutter configuration serial (ApplyMonitorsConfig needs the latest one)
    extra: dict[str, Any] = field(default_factory=dict)

    def output(self, connector: str) -> Output | None:
        return next((o for o in self.outputs if o.connector == connector), None)


@dataclass(frozen=True)
class Target:
    """What one output should become. ``mode=None`` disables the output."""

    connector: str
    mode: OutputMode | None
    x: int = 0
    y: int = 0
    scale: float = 1.0
    transform: int = 0
    primary: bool = False


class Backend(Protocol):
    name: str
    title: str
    persists_itself: bool
    recovery: tuple[str, ...]

    def supports(self, facts: dict[str, Any]) -> bool: ...

    def available(self, runner: CommandRunner) -> str: ...

    def read(self, runner: CommandRunner) -> DisplayState: ...

    def apply(self, runner: CommandRunner, state: DisplayState, targets: Sequence[Target], *,
              persistent: bool) -> str: ...


def _backends() -> tuple[Callable[[], Backend], ...]:
    from fai_linop.display.hyprland import HyprlandBackend
    from fai_linop.display.kscreen import KScreenBackend
    from fai_linop.display.mutter import MutterBackend
    from fai_linop.display.xrandr import XrandrBackend

    # One line per back-end, in priority order; xrandr is last and never claims a GNOME / Hyprland / KDE session.
    return (
        MutterBackend,  # GNOME: Mutter DisplayConfig D-Bus (DSP-004)
        HyprlandBackend,  # Hyprland: hyprctl live + generated monitor block (DSP-005)
        KScreenBackend,  # KDE Plasma (Wayland or X11): kscreen-doctor (DSP-007)
        XrandrBackend,  # any other local X11 session (XFCE, ...): xrandr (DSP-008)
    )


def backends() -> list[Backend]:
    return [factory() for factory in _backends()]


def select_backend(facts: dict[str, Any], candidates: Sequence[Backend] | None = None) -> Backend | None:
    """The first back-end that supports this session, or None (reported as unsupported, never a crash)."""
    for backend in candidates if candidates is not None else backends():
        if backend.supports(facts):
            return backend
    return None
