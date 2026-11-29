"""Desktop and session detection (SYS-009).

Inputs are the environment variables of the user's session (passed in, never read from a global in tests):
``HYPRLAND_INSTANCE_SIGNATURE`` (Hyprland, wins), ``XDG_CURRENT_DESKTOP`` (colon list, e.g. ``ubuntu:GNOME``),
``XDG_SESSION_DESKTOP`` / ``DESKTOP_SESSION``, ``XDG_SESSION_TYPE``, ``WAYLAND_DISPLAY`` / ``DISPLAY``,
``SSH_CONNECTION`` / ``SSH_TTY``, ``DBUS_SESSION_BUS_ADDRESS``. The D-Bus session matters because dconf and
Mutter need it (M6a). Gaming, terminal, shell and security only read these facts (D12, D34g).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

SessionType = Literal["wayland", "x11", "tty", "ssh"]

# token (lower case) -> FAI_LinOP desktop key
DESKTOPS: Mapping[str, str] = {
    "gnome": "gnome", "gnome-classic": "gnome", "gnome-flashback": "gnome",
    "hyprland": "hyprland",
    "kde": "kde", "plasma": "kde", "plasmawayland": "kde",
    "xfce": "xfce", "xfce4": "xfce",
    "x-cinnamon": "cinnamon", "cinnamon": "cinnamon", "mate": "mate", "lxqt": "lxqt", "lxde": "lxde",
    "budgie": "budgie", "budgie-desktop": "budgie", "cosmic": "cosmic", "sway": "sway", "unity": "unity",
    "deepin": "deepin", "pantheon": "pantheon",
}
# D12 / D34g: what FAI_LinOP does for the desktop it finds
DESKTOP_SUPPORT: Mapping[str, str] = {"gnome": "primary", "hyprland": "optional", "kde": "supported",
                                      "xfce": "supported"}
DISPLAY_NAMES: Mapping[str, str] = {"gnome": "GNOME", "hyprland": "Hyprland", "kde": "KDE Plasma", "xfce": "Xfce"}


@dataclass(frozen=True)
class Session:
    desktop: str = ""  # gnome | hyprland | kde | xfce | other key | "" (none found)
    desktop_raw: str = ""  # XDG_CURRENT_DESKTOP as found
    session_desktop: str = ""  # XDG_SESSION_DESKTOP / DESKTOP_SESSION as found
    session_type: SessionType = "tty"
    display_server: str = ""  # wayland | x11 | "" (none)
    remote: bool = False  # logged in over SSH
    dbus: bool = False  # a D-Bus session bus address is set

    @property
    def desktop_name(self) -> str:
        if not self.desktop:
            return "none"
        return DISPLAY_NAMES.get(self.desktop, self.desktop_raw.split(":")[-1] or self.desktop)

    @property
    def desktop_support(self) -> str:
        """primary | optional | supported | manual (unknown desktop: manual instructions, D34g) | none."""
        if not self.desktop:
            return "none"
        return DESKTOP_SUPPORT.get(self.desktop, "manual")


def _desktop_key(value: str) -> str:
    tokens = [t.strip().lower() for t in value.split(":") if t.strip()]
    for token in tokens:
        if token in DESKTOPS:
            return DESKTOPS[token]
    return tokens[-1] if tokens else ""


def detect_session(env: Mapping[str, str]) -> Session:
    raw = env.get("XDG_CURRENT_DESKTOP", "").strip()
    session_desktop = (env.get("XDG_SESSION_DESKTOP") or env.get("DESKTOP_SESSION") or "").strip()
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        desktop = "hyprland"
    else:
        desktop = _desktop_key(raw) or _desktop_key(session_desktop)

    if env.get("WAYLAND_DISPLAY"):
        display_server = "wayland"
    elif env.get("DISPLAY"):
        display_server = "x11"
    else:
        display_server = ""
    remote = bool(env.get("SSH_CONNECTION") or env.get("SSH_TTY") or env.get("SSH_CLIENT"))

    declared = env.get("XDG_SESSION_TYPE", "").strip().lower()
    session_type: SessionType
    if declared in ("wayland", "x11"):
        session_type = declared  # type: ignore[assignment]
    elif display_server:
        session_type = display_server  # type: ignore[assignment]
    elif remote:
        session_type = "ssh"
    else:
        session_type = "tty"
    if session_type in ("wayland", "x11") and not display_server:
        display_server = session_type
    return Session(desktop=desktop, desktop_raw=raw, session_desktop=session_desktop, session_type=session_type,
                   display_server=display_server, remote=remote, dbus=bool(env.get("DBUS_SESSION_BUS_ADDRESS")))
