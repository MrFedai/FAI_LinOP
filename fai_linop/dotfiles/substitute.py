"""D18 substitutions — the CLOSED table of what may differ between a repo dotfile and the deployed file (D8).

    gno        USER_PLACEHOLDER -> user name; picture-uri / picture-uri-dark / picture-options in
               [org/gnome/desktop/background] and [org/gnome/desktop/screensaver] driven by the profile
               `wallpaper` (default none -> solid black: '' / '' / 'none'; primary-color is already black);
               Ubuntu with Yaru installed: gtk-theme / icon-theme in [org/gnome/desktop/interface] -> the
               distribution's dark Yaru (owner 2026-11-30: adw-gtk3 is not packaged there, Yaru looks right);
               elsewhere, adw-gtk3 neither installed nor installable: gtk-theme alone -> GTK's built-in
               Adwaita-dark (owner 2026-11-30, v4.0.1); Yaru wins when both apply;
               wallpaper "keep" (owner 2026-12-11, v4.1.1: no profile picture and the user chose one in dconf): the
               wallpaper keys of both sections are left out, so `dconf load` leaves the user's picture alone;
               BlackArch not selected: the [.../folders/blackArch] section and 'blackArch' in folder-children are left
               out ('system', the K-6 folder, is gno.conf content and stays); only the Flatpak Chrome installed:
               'google-chrome.desktop' in favorite-apps -> its desktop name
    hyprland  every `monitor=` line (active or commented) -> ONE generated block between the markers,
               placed where the first monitor line was; every other line untouched
    hyprlock   Ax-Shell absent: the Ax-Shell colours `source` line -> ~/.config/hypr/linop-colors.conf
    verbatim   byte-identical (terminator/config, hypridle.conf, linop-colors.conf)

Any other change is a D8 violation: ``check()`` lists every byte that differs for another reason, and the
deployer refuses to write a rendering that fails it. Files are handled as bytes (UTF-8 with surrogateescape),
line endings included, so a deployed file differs from the repo only on the substituted lines.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PLACEHOLDER = "USER_PLACEHOLDER"
WALLPAPER_SECTIONS = ("org/gnome/desktop/background", "org/gnome/desktop/screensaver")
WALLPAPER_KEYS = ("picture-uri", "picture-uri-dark", "picture-options")
THEME_SECTION = "org/gnome/desktop/interface"
THEME_KEYS = ("gtk-theme", "icon-theme")
FOLDERS_SECTION = "org/gnome/desktop/app-folders"
FOLDERS_KEY = "folder-children"
BLACKARCH_FOLDER = "blackArch"
BLACKARCH_SECTION = f"{FOLDERS_SECTION}/folders/{BLACKARCH_FOLDER}"
FAVORITES_SECTION = "org/gnome/shell"
FAVORITES_KEY = "favorite-apps"
CHROME_DESKTOP = "google-chrome.desktop"  # gno.conf's favourite (native Chrome)

MONITOR_BEGIN = "# >>> FAI_LinOP monitors (generated) >>>"
MONITOR_END = "# <<< FAI_LinOP monitors <<<"
MONITOR_LINE = re.compile(r"^\s*#?\s*monitor\s*=")

AXSHELL_SOURCE = "source = ~/.config/Ax-Shell/config/hypr/colors.conf"
LINOP_SOURCE = "source = ~/.config/hypr/linop-colors.conf"
AXSHELL_COLORS = ".config/Ax-Shell/config/hypr/colors.conf"  # relative to $HOME: present = Ax-Shell installed


class SubstitutionError(ValueError):
    """The inputs cannot be rendered without breaking D8 (e.g. a quote in a wallpaper path)."""


@dataclass(frozen=True)
class Wallpaper:
    mode: str = "none"  # none | file | keep (the user's own picture: the wallpaper keys are left out)
    file: str = ""
    options: str = "zoom"


@dataclass(frozen=True)
class Inputs:
    """Everything a substitution may depend on — nothing else can change a dotfile."""

    user: str
    home: Path
    wallpaper: Wallpaper = field(default_factory=Wallpaper)
    monitor_block: tuple[str, ...] = ()  # lines between the markers, without line endings
    axshell: bool = False  # Ax-Shell installed (its colors.conf exists)
    distro_theme: str = ""  # gno.conf: gtk-theme + icon-theme replaced by this (Ubuntu: "Yaru-blue-dark"); "" = keep
    gtk_theme: str = ""  # gno.conf: gtk-theme alone replaced by this (adw-gtk3 not installable: "Adwaita-dark")
    blackarch: bool = False  # gno.conf: the blackArch app folder is written only when BlackArch is selected
    chrome_desktop: str = ""  # gno.conf favorite-apps: google-chrome.desktop -> this ("" = keep gno.conf's name)

    @property
    def wallpaper_kept(self) -> bool:
        return self.wallpaper.mode == "keep"


# ------------------------------------------------------------------ helpers
def _decode(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def _encode(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


def _ending(line: str) -> str:
    return line[len(line.rstrip("\r\n")):]


def _section(line: str) -> str | None:
    head = line.strip()
    return head[1:-1] if head.startswith("[") and head.endswith("]") else None


def _key(line: str) -> str | None:
    head = line.strip()
    if head.startswith("#") or "=" not in head:
        return None
    return head.split("=", 1)[0].strip()


def wallpaper_values(inputs: Inputs) -> dict[str, str]:
    """GVariant values of the three wallpaper keys (D18 #1)."""
    wp = inputs.wallpaper
    if wp.mode == "keep":  # the keys are left out of the rendering (render_gno)
        return {}
    if wp.mode == "none":
        return {"picture-uri": "''", "picture-uri-dark": "''", "picture-options": "'none'"}
    if wp.mode != "file" or not wp.file:
        raise SubstitutionError(f"wallpaper mode {wp.mode!r} needs a file")
    path = Path(wp.file)
    if wp.file.startswith("~/"):
        path = inputs.home / wp.file[2:]
    if not path.is_absolute():
        raise SubstitutionError(f"wallpaper file {wp.file!r} must be absolute or start with ~/")
    uri = path.as_uri()
    if "'" in uri or "\\" in uri:
        raise SubstitutionError(f"wallpaper path {wp.file!r} cannot be written as a dconf string")
    return {"picture-uri": f"'{uri}'", "picture-uri-dark": f"'{uri}'", "picture-options": f"'{wp.options}'"}


def theme_value(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise SubstitutionError(f"theme name {name!r} cannot be written as a dconf string")
    return f"'{name}'"


def theme_for(section: str | None, key: str | None, distro_theme: str, gtk_theme: str) -> str:
    """The theme name D18 #1 puts on this gno.conf line ("" = the line keeps its own value)."""
    if section != THEME_SECTION or key not in THEME_KEYS:
        return ""
    if distro_theme:
        return distro_theme
    return gtk_theme if key == "gtk-theme" else ""


def gno_dropped(section: str | None, key: str | None, blackarch: bool, wallpaper_kept: bool) -> bool:
    """A gno.conf line D18 #1 leaves out: the blackArch folder (BlackArch not selected), the wallpaper keys (kept)."""
    if section == BLACKARCH_SECTION:
        return not blackarch
    return wallpaper_kept and section in WALLPAPER_SECTIONS and key in WALLPAPER_KEYS


def without_blackarch(line: str) -> str:
    """The folder-children line without its 'blackArch' item (separator and spacing of the rest untouched)."""
    item = f"'{BLACKARCH_FOLDER}'"
    for pattern in (rf"{item}\s*,\s*", rf"\s*,\s*{item}", item):
        new = re.sub(pattern, "", line, count=1)
        if new != line:
            return new
    return line


def gno_line(section: str | None, key: str | None, line: str, blackarch: bool, chrome: str) -> str:
    """folder-children / favorite-apps after D18 #1 (blackArch item, Chrome desktop name); other lines unchanged."""
    if not blackarch and section == FOLDERS_SECTION and key == FOLDERS_KEY:
        return without_blackarch(line)
    if chrome and section == FAVORITES_SECTION and key == FAVORITES_KEY:
        return line.replace(f"'{CHROME_DESKTOP}'", theme_value(chrome), 1)
    return line


# ------------------------------------------------------------------ renderers (D18 #1-#3)
def render_gno(source: bytes, inputs: Inputs) -> bytes:
    values = wallpaper_values(inputs)
    out: list[str] = []
    section = None
    for line in _decode(source).splitlines(keepends=True):
        section = _section(line) or section
        key = _key(line)
        if gno_dropped(section, key, inputs.blackarch, inputs.wallpaper_kept):
            continue
        line = gno_line(section, key, line, inputs.blackarch, inputs.chrome_desktop)
        if section in WALLPAPER_SECTIONS and key in WALLPAPER_KEYS:
            out.append(f"{key}={values[key]}{_ending(line)}")
            continue
        theme = theme_for(section, key, inputs.distro_theme, inputs.gtk_theme)
        if theme:
            out.append(f"{key}={theme_value(theme)}{_ending(line)}")
            continue
        out.append(line.replace(PLACEHOLDER, inputs.user))
    return _encode("".join(out))


def render_hyprland(source: bytes, inputs: Inputs) -> bytes:
    lines = _decode(source).splitlines(keepends=True)
    eol = next((_ending(line) for line in lines if _ending(line)), "\n")
    block = "".join(f"{text}{eol}" for text in (MONITOR_BEGIN, *inputs.monitor_block, MONITOR_END))
    out: list[str] = []
    inserted = inside = False
    for line in lines:
        text = line.rstrip("\r\n")
        if text == MONITOR_BEGIN:  # an already generated block is regenerated in place
            inside = True
        if inside or MONITOR_LINE.match(line):
            if not inserted:
                out.append(block)
                inserted = True
            if text == MONITOR_END:
                inside = False
            continue
        out.append(line)
    if not inserted:
        out.append(block)
    return _encode("".join(out))


def render_hyprlock(source: bytes, inputs: Inputs) -> bytes:
    if inputs.axshell:
        return source
    out: list[str] = []
    done = False
    for line in _decode(source).splitlines(keepends=True):
        if not done and line.strip() == AXSHELL_SOURCE:
            out.append(f"{LINOP_SOURCE}{_ending(line)}")
            done = True
            continue
        out.append(line)
    return _encode("".join(out))


def render_verbatim(source: bytes, inputs: Inputs) -> bytes:
    return source


RULES: Mapping[str, Callable[[bytes, Inputs], bytes]] = {
    "gno": render_gno,
    "hyprland": render_hyprland,
    "hyprlock": render_hyprlock,
    "verbatim": render_verbatim,
}


def render(rule: str, source: bytes, inputs: Inputs) -> bytes:
    try:
        renderer = RULES[rule]
    except KeyError:
        raise SubstitutionError(f"unknown substitution rule {rule!r} (D18 allows only: {', '.join(RULES)})") from None
    return renderer(source, inputs)


# ------------------------------------------------------------------ acceptance check (D8)
def _compare(expected: Sequence[str], got: Sequence[str], label: str) -> list[str]:
    if len(expected) != len(got):
        return [f"{label}: line count {len(got)} != {len(expected)}"]
    return [f"{label}:{i}: expected {e!r}, got {g!r}" for i, (e, g) in enumerate(zip(expected, got), 1) if e != g]


def _check_gno(src: list[str], dep: list[str], user: str, theme: str = "", gtk_theme: str = "", *,
               blackarch: bool = False, chrome: str = "", wallpaper_kept: bool = False) -> list[str]:
    kept: list[tuple[int, str | None, str]] = []  # (line number, section, line) of the source lines D18 keeps
    section = None
    for i, s in enumerate(src, 1):
        section = _section(s) or section
        if not gno_dropped(section, _key(s), blackarch, wallpaper_kept):
            kept.append((i, section, s))
    if len(kept) != len(dep):
        return [f"gno: line count {len(dep)} != {len(kept)} (D18 leaves out {len(src) - len(kept)} of {len(src)})"]
    problems: list[str] = []
    for (i, section, s), d in zip(kept, dep):
        key = _key(s)
        if section in WALLPAPER_SECTIONS and key in WALLPAPER_KEYS:
            if _key(d) != key or _ending(d) != _ending(s):
                problems.append(f"gno:{i}: wallpaper key {key} renamed or removed: {d!r}")
            continue
        allowed = theme_for(section, key, theme, gtk_theme)
        if allowed:  # only the given name, on exactly that key
            want = f"{key}={theme_value(allowed)}{_ending(s)}"
            if want != d:
                problems.append(f"gno:{i}: expected {want!r}, got {d!r}")
            continue
        want = gno_line(section, key, s, blackarch, chrome).replace(PLACEHOLDER, user)
        if want != d:
            problems.append(f"gno:{i}: expected {want!r}, got {d!r}")
    return problems


def _check_hyprland(src: list[str], dep: list[str]) -> list[str]:
    problems: list[str] = []
    kept, blocks, inside = [], 0, False
    for line in dep:
        text = line.rstrip("\r\n")
        if text == MONITOR_BEGIN:
            inside, blocks = True, blocks + 1
            continue
        if text == MONITOR_END:
            inside = False
            continue
        if not inside:
            kept.append(line)
    if blocks != 1:
        problems.append(f"hyprland: expected exactly one generated monitor block, found {blocks}")
    if inside:
        problems.append("hyprland: monitor block not closed")
    stray = [line for line in kept if MONITOR_LINE.match(line)]
    if stray:
        problems.append(f"hyprland: monitor lines outside the generated block: {stray}")
    return problems + _compare([line for line in src if not MONITOR_LINE.match(line)], kept, "hyprland")


def _check_hyprlock(src: list[str], dep: list[str]) -> list[str]:
    if len(src) != len(dep):
        return [f"hyprlock: line count {len(dep)} != {len(src)}"]
    problems: list[str] = []
    for i, (s, d) in enumerate(zip(src, dep), 1):
        if s.strip() == AXSHELL_SOURCE and d.strip() == LINOP_SOURCE and _ending(s) == _ending(d):
            continue
        if s != d:
            problems.append(f"hyprlock:{i}: expected {s!r}, got {d!r}")
    return problems


def check(rule: str, source: bytes, deployed: bytes, user: str = "", theme: str = "", gtk_theme: str = "", *,
          inputs: Inputs | None = None) -> list[str]:
    """Every difference between ``source`` and ``deployed`` that D18 does not allow ([] = D8 holds).

    ``inputs`` (the rendering's own inputs) supplies user, themes, BlackArch, Chrome and the kept wallpaper at once;
    without it BlackArch counts as not selected, Chrome keeps gno.conf's name and the wallpaper keys must be there.
    """
    src = _decode(source).splitlines(keepends=True)
    dep = _decode(deployed).splitlines(keepends=True)
    if rule == "gno":
        if inputs is None:
            return _check_gno(src, dep, user, theme, gtk_theme)
        return _check_gno(src, dep, inputs.user, inputs.distro_theme, inputs.gtk_theme, blackarch=inputs.blackarch,
                          chrome=inputs.chrome_desktop, wallpaper_kept=inputs.wallpaper_kept)
    if rule == "hyprland":
        return _check_hyprland(src, dep)
    if rule == "hyprlock":
        return _check_hyprlock(src, dep)
    if rule == "verbatim":
        return [] if source == deployed else ["verbatim file differs from the repo"]
    raise SubstitutionError(f"unknown substitution rule {rule!r}")


# ------------------------------------------------------------------ hyprland monitor block content (M4)
def monitor_block(layout: Sequence[Mapping[str, Any]], monitors: Sequence[Any]) -> tuple[str, ...]:
    """Lines of the generated block from the profile layout (D13: matched by EDID identity, never connector).

    ``monitors`` are detected ``detect.monitor.Monitor`` objects (connector + identity). A layout entry whose
    monitor is connected becomes ``monitor=<connector>,preferred,<x>x<y>,<scale>``; the connector name is only
    the one detected NOW for that identity. The mode stays ``preferred`` here: choosing the maximum mode and
    verifying it is the display module's job (M6a, D13). Any other monitor: preferred mode, placed automatically.
    """
    by_identity = {m.identity: m for m in monitors if getattr(m, "identity", None) is not None}
    lines = ["# layout from the FAI_LinOP profile, matched by EDID identity (D13)"]
    for entry in layout:
        ident = (entry.get("vendor"), entry.get("product"), entry.get("serial", ""))
        label = entry.get("name") or f"{ident[0]} {int(ident[1] or 0):04x}" + (f" #{ident[2]}" if ident[2] else "")
        mon = by_identity.get(ident)
        if mon is None:
            lines.append(f"# {label}: not connected")
            continue
        if not entry.get("enabled", True):
            lines.append(f"monitor={mon.connector},disable")
            continue
        scale = entry.get("scale", 1.0)
        line = f"monitor={mon.connector},preferred,{int(entry.get('x', 0))}x{int(entry.get('y', 0))},{scale:g}"
        transform = int(entry.get("transform", 0))
        lines.append(line + (f",transform,{transform}" if transform else ""))
    lines.append("# any other monitor: preferred mode, placed automatically")
    lines.append("monitor=,preferred,auto,1")
    return tuple(lines)
