"""KDE Plasma adapter (``desktop.kde``, DSK-026; shortcuts DSK-029 / DSK-030; dark mode DSK-031).

Generated, never copied: the portable shortcut model (``desktop/shortcuts.py``) and the ArCoN look
(``desktop/theme.py``) become Plasma 6 settings, every write through the CommandRunner:

  * shortcuts: ``kwriteconfig6 --file kglobalshortcutsrc --group <component> --key <action> "<active>,<default>,
    <name>"``. ``~/.config/kglobalshortcutsrc`` is read first: a chord that another action already holds is a
    conflict (kept unless the user answered yes); the model's chord is ADDED to the action's existing chords.
    Launchers bind the ``_launch`` key of a ``[services][<app>.desktop]`` group: the default browser / file manager
    (``xdg-settings`` / ``xdg-mime``) or FAI_LinOP's own ``~/.local/share/applications/linop-<id>.desktop`` for a
    fixed command (terminator). kglobalaccel reads the file at login, so new shortcuts work after the next login;
  * look: ``plasma-apply-colorscheme BreezeDark`` (or BreezeLight), breeze-dark icons, the ArCoN fonts in
    kdeglobals; GTK follows through kde-gtk-config, Qt is native — no other theme system is installed;
  * wallpaper (D25 / D18): ``wallpaper.mode = "file"`` -> ``plasma-apply-wallpaperimage``; otherwise a desktop that
    still shows the distribution's default becomes solid black through Plasma's scripting interface (D-Bus
    ``org.kde.PlasmaShell.evaluateScript``, plug-in ``org.kde.color``); a picture the user chose is kept; when the
    current wallpaper cannot be read nothing is changed and the old instruction is printed;
  * GNOME habits (D40, values from gno.conf): close button only (kwinrc ``[org.kde.kdecoration2]``), title-bar
    right-click = minimize and Alt + drag (``[MouseBindings]``), night light from sunset to sunrise (``[NightColor]``), Overview hot corner
    off (``[Effect-overview] BorderActivate=9``), animations off + grayscale / slight font rendering (kdeglobals),
    NumLock on (kcminputrc), then KWin ``reconfigure``; Dolphin preferences (dolphinrc + the global view
    properties). Ctrl+D = trash is not written for Dolphin (kxmlgui XML): reported.

Every setting journals its previous value (rollback restores it, or deletes a key that did not exist). Monitors
are not this module's: ``display.monitors`` is Deferred (D38 e), set them in the desktop's display settings
(GNOME Settings on the primary desktop); the kscreen back-end is kept (``display/kscreen.py``).
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fai_linop.core.log import Note
from fai_linop.core.module import Action, Context, ModuleResult, Plan
from fai_linop.desktop import theme
from fai_linop.desktop.shortcuts import (
    Binding,
    BindingPlan,
    GeneratedDesktop,
    chord_owners,
    conflict_note,
    conflicts_for,
    from_kde,
    model_for_profile,
    setting_action,
    to_kde,
)
from fai_linop.dotfiles.diff import SAME, FileChange, read_bytes
from fai_linop.fonts.manager import file_action
from fai_linop.require.resolver import home_of

SHORTCUTS_FILE = "kglobalshortcutsrc"
GLOBALS_FILE = "kdeglobals"
KWINRC = "kwinrc"
INPUTRC = "kcminputrc"
DOLPHINRC = "dolphinrc"
DOLPHIN_VIEW = Path(".local/share/dolphin/view_properties/global/.directory")  # relative to $HOME
UNSET = "__linop_unset__"  # kreadconfig6 --default: tells a missing key from an empty one
APPS_DIR = Path(".local/share/applications")


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or home_of() / ".config")


# ===================================================================== kglobalshortcutsrc
def unescape(value: str) -> str:
    """KConfig value escapes: ``\\t`` tab, ``\\n``, ``\\s`` space, ``\\\\`` backslash."""
    return re.sub(r"\\(.)", lambda m: {"t": "\t", "n": "\n", "s": " ", "r": "\r", "\\": "\\"}.get(m.group(1),
                                                                                                m.group(0)), value)


def parse_kconfig(text: str) -> dict[tuple[str, ...], dict[str, str]]:
    """``{(group, subgroup…): {key: value}}`` of a KConfig file (``[services][x.desktop]`` = two levels)."""
    out: dict[tuple[str, ...], dict[str, str]] = {}
    current: dict[str, str] | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            current = out.setdefault(tuple(re.findall(r"\[([^\]]*)\]", stripped)), {})
        elif current is not None and "=" in stripped:
            key, _, value = stripped.partition("=")
            current[key.strip()] = unescape(value.strip())
    return out


@dataclass(frozen=True)
class KdeEntry:
    """One kglobalshortcutsrc entry: ``active`` chords (Qt sequences), the default field and the friendly name."""

    path: tuple[str, ...]
    key: str
    active: tuple[str, ...]
    default: str = "none"
    name: str = ""
    raw: str | None = None  # the value as found (None = not in the file)

    @property
    def ref(self) -> str:
        return "/".join((*self.path, self.key))

    @property
    def services(self) -> bool:
        return self.path[:1] == ("services",)

    @property
    def portable(self) -> list[str]:
        return [c for c in (from_kde(s) for s in self.active) if c]

    def value(self, active: Sequence[str]) -> str:
        chords = "\t".join(active) or "none"
        return chords if self.services else f"{chords},{self.default},{self.name}"


def split_value(value: str, services: bool) -> tuple[tuple[str, ...], str, str]:
    """``"Alt+F4\\tAlt+W,Alt+F4,Close Window"`` -> (("Alt+F4", "Alt+W"), "Alt+F4", "Close Window")."""
    if services:
        return tuple(s for s in value.split("\t") if s and s != "none"), "none", ""
    active, _, rest = value.partition(",")
    default, _, name = rest.partition(",")
    return tuple(s for s in active.split("\t") if s and s.casefold() != "none"), default or "none", name


def read_shortcuts(text: str) -> dict[str, KdeEntry]:
    """Every entry of kglobalshortcutsrc by reference (``kwin/Window Close``, ``services/x.desktop/_launch``)."""
    out: dict[str, KdeEntry] = {}
    for path, keys in parse_kconfig(text).items():
        services = path[:1] == ("services",)
        for key, value in keys.items():
            if key.startswith("_k_friendly_name"):
                continue
            active, default, name = split_value(value, services)
            entry = KdeEntry(path, key, active, default, name, value)
            out[entry.ref] = entry
    return out


def kwrite(path: Sequence[str], key: str, value: str | None, file: str = SHORTCUTS_FILE, *,
           notify: bool = False) -> list[str]:
    """``--notify`` tells running Plasma parts (KWin's KConfigWatcher: night light, animation speed) at once."""
    groups = [arg for g in path for arg in ("--group", g)]
    tail = ["--delete"] if value is None else [value]
    return ["kwriteconfig6", "--file", file, *(["--notify"] if notify else []), *groups, "--key", key, *tail]


def kread_argv(path: Sequence[str], key: str, file: str = SHORTCUTS_FILE) -> list[str]:
    return ["kreadconfig6", "--file", file, *[a for g in path for a in ("--group", g)], "--key", key]


def kread(ctx: Context, path: Sequence[str], key: str, file: str) -> str | None:
    if ctx.runner.which("kreadconfig6") is None:
        return None
    res = ctx.runner.run(kread_argv(path, key, file), mutating=False)
    value = res.stdout.rstrip("\n") if res.ok else ""
    return value or None


def kget(ctx: Context, path: Sequence[str], key: str, file: str) -> str | None:
    """The stored value ('' = stored empty), None when the key is missing or kreadconfig6 cannot answer."""
    if ctx.runner.which("kreadconfig6") is None:
        return None
    res = ctx.runner.run([*kread_argv(path, key, file), "--default", UNSET], mutating=False)
    value = res.stdout.rstrip("\n") if res.ok else UNSET
    return None if value == UNSET else value


# ===================================================================== shortcuts
def launcher_desktop(binding: Binding) -> tuple[str, bytes]:
    """FAI_LinOP's own .desktop file for a fixed-command launcher (hidden from menus)."""
    name = f"linop-{binding.id}.desktop"
    body = ("[Desktop Entry]\nType=Application\n"
            f"Name={binding.label.capitalize()} (FAI_LinOP shortcut)\n"
            f"Exec={binding.command}\nNoDisplay=true\nX-KDE-GlobalAccel-CommandShortcut=true\n")
    return name, body.encode()


def default_app(ctx: Context, role: str) -> str:
    """Desktop id of the default browser / file manager ('' when it cannot be read)."""
    argv = (["xdg-settings", "get", "default-web-browser"] if role == "browser"
            else ["xdg-mime", "query", "default", "inode/directory"])
    if ctx.runner.which(argv[0]) is None:
        return ""
    res = ctx.runner.run(argv, mutating=False)
    out = res.stdout.strip().splitlines()[0].strip() if res.ok and res.stdout.strip() else ""
    return out if out.endswith(".desktop") else ""


def plan_shortcuts(ctx: Context, model: Sequence[Binding], *, replace: bool,
                   entries: dict[str, KdeEntry] | None = None) -> BindingPlan:
    """Shortcut actions for Plasma, conflicts first (DSK-030). Pure apart from read-only queries."""
    out = BindingPlan()
    if entries is None:
        entries = read_shortcuts((read_bytes(config_home() / SHORTCUTS_FILE) or b"").decode("utf-8", "replace"))
    # the model's own KDE actions that are not written yet still hold their KDE default chords
    for b in model:
        ref = f"{b.kde.group}/{b.kde.key}" if b.kde is not None else ""
        if b.kde is not None and ref not in entries:
            active, default, name = split_value(f"{b.kde.default},{b.kde.default},{b.kde.name}", False)
            entries[ref] = KdeEntry((b.kde.group,), b.kde.key, active, default, name)
    owners = chord_owners({ref: e.portable for ref, e in entries.items()})
    apps = home_of() / APPS_DIR

    for b in model:
        if b.launcher:
            if b.command:
                desktop_id, body = launcher_desktop(b)
                target = apps / desktop_id
                change = FileChange(desktop_id, target, body, read_bytes(target), f"live:~/{APPS_DIR / desktop_id}",
                                    "generated:KDE launcher (portable shortcut model)")
                if change.status != SAME:
                    out.actions.append(file_action(change, f"Write the launcher ~/{APPS_DIR / desktop_id}"))
            else:
                desktop_id = default_app(ctx, b.role)
                if not desktop_id:
                    out.notes.append(f"shortcut {b.id}: the default {b.role} could not be read (xdg-settings / "
                                     "xdg-mime) — not bound")
                    continue
            entry = entries.get(f"services/{desktop_id}/_launch") or KdeEntry(("services", desktop_id), "_launch", ())
        elif b.kde is not None:
            entry = entries[f"{b.kde.group}/{b.kde.key}"]
        else:
            out.notes.append(f"shortcut {b.id}: no KDE Plasma equivalent — not bound")
            continue
        if b.keys in entry.portable:
            continue  # already bound (idempotent)
        conflicts = conflicts_for(b, entry.ref, owners)
        if conflicts and not replace:
            out.conflicts += conflicts
            out.notes += [conflict_note(c) for c in conflicts]
            continue
        for c in conflicts:
            other = entries[c.owner]
            kept = [s for s in other.active if from_kde(s) != c.chord]
            out.actions.append(_write(other, kept, f"kde:unbind:{other.ref}",
                                      f"Remove {c.chord} from {other.name or other.ref} (replaced, you confirmed)"))
            entries[c.owner] = KdeEntry(other.path, other.key, tuple(kept), other.default, other.name, other.raw)
            owners[c.chord] = [r for r in owners.get(c.chord, []) if r != c.owner]
        active = [*entry.active, to_kde(b.keys)]
        out.actions.append(_write(entry, active, f"kde:shortcut:{b.id}",
                                  f"Shortcut {b.keys} -> {b.label} ({entry.name or entry.ref})"))
        owners.setdefault(b.keys, []).append(entry.ref)
    if any(a.id.startswith("kde:shortcut:") for a in out.actions):
        out.notes.append("KDE reads kglobalshortcutsrc at login: the new shortcuts work after you log out and in")
    return out


def _write(entry: KdeEntry, active: Sequence[str], aid: str, description: str) -> Action:
    value = entry.value(active)
    return setting_action(aid, description, kwrite(entry.path, entry.key, value),
                          kwrite(entry.path, entry.key, entry.raw), previous=entry.raw,
                          target=f"{SHORTCUTS_FILE} [{']['.join(entry.path)}] {entry.key}",
                          check=kread_argv(entry.path, entry.key), expect=value)



# ===================================================================== GNOME habits (D40)
KDE_BUTTONS = {"close": "X", "minimize": "I", "maximize": "A"}  # kwin src/decorations/settings.cpp letters
DECORATION = ("org.kde.kdecoration2",)  # kwinrc group, unchanged in Plasma 6 (decorationbridge.cpp)
TITLEBAR_ACTIONS = {"minimize": "Minimize", "menu": "Operations menu", "lower": "Lower", "none": "Nothing",
                    "toggle-maximize": "Maximize"}  # GNOME action-right-click-titlebar -> kwin MouseBindings
NIGHT_COLOR = ("NightColor",)
OVERVIEW = ("Effect-overview",)
ELECTRIC_NONE = "9"  # kwin effect/globals.h ElectricBorder: ElectricNone (Overview's default is ElectricTopLeft)
DOLPHIN_SIZE = {"always": "ContentCount", "local-only": "ContentCount", "never": "None"}


@dataclass(frozen=True)
class Want:
    """One KConfig value the GNOME habit needs; ``default`` = Plasma's own value when the key is missing."""

    file: str
    path: tuple[str, ...]
    key: str
    value: str
    label: str
    default: str | None = None
    notify: bool = True


def kde_buttons(arcon: theme.ArconTheme) -> tuple[str, str]:
    """gno.conf ``button-layout`` -> (ButtonsOnLeft, ButtonsOnRight): ``appmenu:close`` -> ('', 'X')."""
    left, right = arcon.buttons
    return "".join(KDE_BUTTONS.get(b, "") for b in left), "".join(KDE_BUTTONS.get(b, "") for b in right)


def kconfig_steps(ctx: Context, wanted: Sequence[Want], group: str) -> list[Action]:
    """One journaled kwriteconfig6 step per value that differs (idempotent; a missing key counts as Plasma's default).
    Rollback writes the previous value back, or deletes a key that did not exist."""
    actions: list[Action] = []
    for w in wanted:
        old = kget(ctx, w.path, w.key, w.file)
        if old == w.value or (old is None and w.default == w.value):
            continue
        name = w.file if not w.file.startswith("/") else Path(w.file).name
        actions.append(setting_action(
            f"kde:{group}:{name}:{'/'.join(w.path)}:{w.key}", w.label,
            kwrite(w.path, w.key, w.value, w.file, notify=w.notify),
            kwrite(w.path, w.key, old, w.file, notify=w.notify), previous=old,
            target=f"{name} [{']['.join(w.path)}] {w.key}", check=kread_argv(w.path, w.key, w.file), expect=w.value))
    return actions


def plan_habits(ctx: Context) -> tuple[list[Action], list[str]]:
    """gno.conf's window buttons, title-bar right-click, Alt + drag, night light, hot corner, animations, font
    rendering and NumLock as Plasma 6 settings (D40). Keys checked in the kwin / plasma-workspace sources."""
    arcon = theme.arcon_theme()
    left, right = kde_buttons(arcon)
    wanted = [Want(KWINRC, DECORATION, "ButtonsOnLeft", left, "Window buttons left: none" if not left
                   else f"Window buttons left: {left}", "MS"),
              Want(KWINRC, DECORATION, "ButtonsOnRight", right, "Window buttons right: close" if right == "X"
                   else f"Window buttons right: {right}", "HIAX")]
    action = TITLEBAR_ACTIONS.get(arcon.titlebar_right_click)
    if action:
        wanted += [Want(KWINRC, ("MouseBindings",), f"Command{state}Titlebar3", action,
                        f"Title-bar right-click: {action.lower()} ({state.lower()} windows)", "Operations menu")
                   for state in ("Active", "Inactive")]
    if arcon.modifier in ("Alt", "Super"):  # kwin reads anything but "Meta" as Alt
        key = "Meta" if arcon.modifier == "Super" else "Alt"
        wanted.append(Want(KWINRC, ("MouseBindings",), "CommandAllKey", key, f"{arcon.modifier} + drag moves windows",
                           "Meta"))
        wanted.append(Want(KWINRC, ("MouseBindings",), "CommandAll1", "Move", "Modifier + left drag moves", "Move"))
        if arcon.resize_with_right_button:
            wanted.append(Want(KWINRC, ("MouseBindings",), "CommandAll3", "Resize", "Modifier + right drag resizes",
                               "Resize"))
    if arcon.night_light:
        wanted += [Want(KWINRC, NIGHT_COLOR, "Active", "true", "Night light on", "false"),
                   # owner 2026-12-13: sunset -> sunrise (KWin's own default mode, "Automatic"), not always on
                   Want(KWINRC, NIGHT_COLOR, "Mode", "Automatic", "Night light from sunset to sunrise", "Automatic"),
                   Want(KWINRC, NIGHT_COLOR, "NightTemperature", str(arcon.night_light_temperature),
                        f"Night light {arcon.night_light_temperature} K", "4500")]
    if not arcon.hot_corners:
        wanted.append(Want(KWINRC, OVERVIEW, "BorderActivate", ELECTRIC_NONE, "Hot corner off (Overview)"))
    if not arcon.animations:
        wanted.append(Want(GLOBALS_FILE, ("KDE",), "AnimationDurationFactor", "0", "Animations off", "1"))
    grayscale = arcon.font_antialiasing == "grayscale"
    wanted += [Want(GLOBALS_FILE, ("General",), "XftAntialias", "false" if arcon.font_antialiasing == "none"
                    else "true", "Font smoothing on"),
               Want(GLOBALS_FILE, ("General",), "XftSubPixel", "none" if grayscale else "rgb",
                    f"Font smoothing {arcon.font_antialiasing}"),
               Want(GLOBALS_FILE, ("General",), "XftHintStyle", f"hint{arcon.font_hinting}",
                    f"Font hinting {arcon.font_hinting}")]
    if arcon.numlock:  # kwin xkb.cpp: 0 = on, 1 = off, 2 = leave (read at login)
        wanted.append(Want(INPUTRC, ("Keyboard",), "NumLock", "0", "NumLock on at login", "2", notify=False))
    actions = kconfig_steps(ctx, wanted, "habit")
    notes = ["font smoothing and NumLock: Plasma applies them at the next login"]
    if arcon.night_light:  # kwin nightlightmanager.cpp: Automatic uses LatitudeAuto / LongitudeAuto (default 0 / 0)
        notes.append("night light: sunset / sunrise come from Plasma's location service; without a location KWin "
                     "counts them for latitude 0 / longitude 0 (about 18:00 / 06:00 UTC)")
    if any(a.argv[2] == KWINRC for a in actions):
        reload = kwin_reconfigure(ctx)
        if reload is None:
            notes.append("no D-Bus tool (qdbus6 / qdbus / gdbus): KWin takes the window settings at the next login")
        else:
            actions.append(Action("kde:kwin-reconfigure", "Reload KWin's settings", kind="command", argv=tuple(reload),
                                  reversible=True))
    return actions, notes


# ---------------------------------------------------------------- D-Bus (KWin reload, Plasma scripting)
DBUS_TOOLS = ("qdbus6", "qdbus", "gdbus")


def dbus_tool(ctx: Context) -> str:
    return next((t for t in DBUS_TOOLS if ctx.runner.which(t) is not None), "")


def dbus_call(tool: str, service: str, path: str, method: str, *args: str) -> list[str]:
    """One D-Bus method call with qdbus6 / qdbus (``service path interface.method``) or gdbus."""
    if tool == "gdbus":
        return ["gdbus", "call", "--session", "--dest", service, "--object-path", path, "--method", method, *args]
    return [tool, service, path, method, *args]


def dbus_text(tool: str, stdout: str) -> str:
    """The returned string: qdbus prints it as it is, gdbus as a GVariant tuple ``('…',)``."""
    if tool != "gdbus":
        return stdout
    m = re.fullmatch(r"\(['\"](.*)['\"],\)", stdout.strip(), re.S)
    raw = m.group(1) if m else ""
    return re.sub(r"\\(.)", lambda e: {"n": "\n", "t": "\t"}.get(e.group(1), e.group(1)), raw)


def kwin_reconfigure(ctx: Context) -> list[str] | None:
    tool = dbus_tool(ctx)
    return dbus_call(tool, "org.kde.KWin", "/KWin", "org.kde.KWin.reconfigure") if tool else None


PLASMA = ("org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell.evaluateScript")
COLOR_PLUGIN = "org.kde.color"
IMAGE_PLUGIN = "org.kde.image"
BLACK = "0,0,0"  # KConfig colour "r,g,b"
READ_WALLPAPERS = (
    'var ds = desktops();'
    'for (var i = 0; i < ds.length; i++) {'
    ' var d = ds[i];'
    ' d.currentConfigGroup = ["Wallpaper", "org.kde.image", "General"];'
    ' var image = d.readConfig("Image", "");'
    ' d.currentConfigGroup = ["Wallpaper", "org.kde.color", "General"];'
    ' print("linop|" + d.id + "|" + d.wallpaperPlugin + "|" + image + "|" + d.readConfig("Color", "") + "\\n");'
    '}')


def wallpaper_script(desktop_id: str, plugin: str, color: str = "") -> str:
    body = f'd.wallpaperPlugin = "{plugin}";'
    if color:
        body += f' d.currentConfigGroup = ["Wallpaper", "{plugin}", "General"]; d.writeConfig("Color", "{color}");'
    return (f'var ds = desktops(); for (var i = 0; i < ds.length; i++) {{ var d = ds[i]; '
            f'if (d.id == {desktop_id}) {{ {body} }} }}')


def plugin_script(desktop_id: str) -> str:
    return (f'var ds = desktops(); for (var i = 0; i < ds.length; i++) {{ '
            f'if (ds[i].id == {desktop_id}) print(ds[i].wallpaperPlugin); }}')


def is_black(color: str) -> bool:
    c = color.strip().casefold()
    return c in ("0,0,0", "#000000", "#ff000000") or re.fullmatch(r"0,0,0(,255)?", c) is not None


def read_wallpapers(ctx: Context, tool: str) -> list[tuple[str, str, str, str]] | None:
    """[(desktop id, plugin, image, colour)] of every Plasma desktop; None when plasmashell cannot answer."""
    res = ctx.runner.run(dbus_call(tool, *PLASMA, READ_WALLPAPERS), mutating=False)
    if not res.ok:
        return None
    rows = []
    for line in dbus_text(tool, res.stdout).splitlines():
        parts = line.strip().split("|")
        if len(parts) == 5 and parts[0] == "linop" and parts[1].isdigit():
            rows.append((parts[1], parts[2], parts[3], parts[4]))
    return rows or None

# ===================================================================== look
def plan_look(ctx: Context, mode: str) -> tuple[list[Action], list[str]]:
    if mode == "keep":
        return [], []
    arcon = theme.arcon_theme()
    scheme, icons = theme.KDE_SCHEMES[mode]
    actions: list[Action] = []
    notes = [theme.qt_note("kde")]
    current = kread(ctx, ("General",), "ColorScheme", GLOBALS_FILE)
    if ctx.runner.which("plasma-apply-colorscheme") is None:
        notes.append("plasma-apply-colorscheme not found: the colour scheme is not changed")
    elif current != scheme:
        actions.append(setting_action(
            "kde:colorscheme", f"Colour scheme {scheme} (plasma-apply-colorscheme)",
            ["plasma-apply-colorscheme", scheme], ["plasma-apply-colorscheme", current or "BreezeLight"],
            previous=current, target=f"{GLOBALS_FILE} [General] ColorScheme",
            check=kread_argv(("General",), "ColorScheme", GLOBALS_FILE), expect=scheme))
    for path, key, value, label in ((("Icons",), "Theme", icons, f"Icon theme {icons}"),
                                    (("General",), "font", theme.qt_font(arcon.font), f"Font {arcon.font}"),
                                    (("General",), "fixed", theme.qt_font(arcon.monospace_font),
                                     f"Fixed-width font {arcon.monospace_font}")):
        old = kread(ctx, path, key, GLOBALS_FILE)
        if old == value:
            continue
        actions.append(setting_action(
            f"kde:{GLOBALS_FILE}:{key}", label, kwrite(path, key, value, GLOBALS_FILE),
            kwrite(path, key, old, GLOBALS_FILE), previous=old, target=f"{GLOBALS_FILE} [{path[0]}] {key}",
            check=kread_argv(path, key, GLOBALS_FILE), expect=value))
    notes.append("fonts: a family that is not installed falls back through FAI_LinOP's fontconfig chain (D34e)")
    return actions, notes


def plan_wallpaper(ctx: Context) -> tuple[list[Action], list[str]]:
    """D18 on Plasma: ``mode = "file"`` sets that image; otherwise only a desktop that still shows the distribution's
    default (image plug-in, no Image chosen) becomes solid black — a picture or colour the user chose is kept."""
    mode = ctx.profile.setting("wallpaper", "mode")
    if mode == "file":
        image = Path(os.path.expanduser(str(ctx.profile.setting("wallpaper", "file"))))
        if not image.is_file():
            return [], [f"wallpaper: {image} not found (clone your private wallpaper repo first, D25) — not changed"]
        if ctx.runner.which("plasma-apply-wallpaperimage") is None:
            return [], ["plasma-apply-wallpaperimage not found: wallpaper not changed"]
        return [Action("kde:wallpaper", f"Wallpaper {image}", kind="command", reversible=False,
                       argv=("plasma-apply-wallpaperimage", str(image)),
                       details=["the previous Plasma wallpaper is not recorded: not rolled back"])], []
    manual = ("right-click the desktop → Configure Desktop and Wallpaper → Wallpaper type 'Plain Color' → black")
    tool = dbus_tool(ctx)
    rows = read_wallpapers(ctx, tool) if tool else None
    if rows is None:  # without the current wallpaper a user's own picture cannot be told apart: never guess (D18)
        why = "no D-Bus tool (qdbus6 / qdbus / gdbus)" if not tool else "plasmashell could not be read"
        return [], [Note(f"wallpaper: {why}, so it is not changed — for solid black: {manual}",
                         "wallpaper: could not read Plasma's wallpaper — not changed")]
    actions: list[Action] = []
    notes: list[str] = []
    for desktop_id, plugin, image, color in rows:
        if plugin == COLOR_PLUGIN and is_black(color):
            continue  # already solid black (idempotent)
        if plugin != IMAGE_PLUGIN or image:
            notes.append(f"wallpaper desktop {desktop_id}: your own wallpaper ({plugin}) is kept (D18)")
            continue
        actions.append(setting_action(
            f"kde:wallpaper:{desktop_id}", f"Wallpaper solid black (desktop {desktop_id}, D18)",
            dbus_call(tool, *PLASMA, wallpaper_script(desktop_id, COLOR_PLUGIN, BLACK)),
            dbus_call(tool, *PLASMA, wallpaper_script(desktop_id, IMAGE_PLUGIN)), previous=f"{plugin} (default image)",
            target=f"Plasma desktop {desktop_id} wallpaper",
            check=dbus_call(tool, *PLASMA, plugin_script(desktop_id)) if tool != "gdbus" else (),
            expect=COLOR_PLUGIN))
    return actions, notes


# ---------------------------------------------------------------- Dolphin (the Plasma Files, D40)
def plan_dolphin(ctx: Context, *, shortcuts: bool) -> tuple[list[Action], list[str]]:
    """gno.conf's Files preferences as Dolphin settings; Nautilus is not installed. Ctrl+D = trash is NOT written:
    Dolphin keeps its shortcuts in a kxmlgui XML file that FAI_LinOP does not edit — reported instead."""
    if ctx.runner.which("dolphin") is None:
        return [], ["Files preferences: Dolphin is absent, nothing to set"]
    arcon = theme.arcon_theme()
    view = str(home_of() / DOLPHIN_VIEW)
    wanted = []
    if arcon.files_view in ("icon-view", "list-view"):
        mode = "0" if arcon.files_view == "icon-view" else "1"
        wanted.append(Want(view, ("Dolphin",), "ViewMode", mode, "Dolphin: icon view" if mode == "0"
                           else "Dolphin: details view", "0", notify=False))
    if arcon.files_thumbnails in ("always", "never"):
        shown = "true" if arcon.files_thumbnails == "always" else "false"
        wanted.append(Want(view, ("Dolphin",), "PreviewsShown", shown, f"Dolphin: previews {arcon.files_thumbnails}",
                           "true", notify=False))
    if arcon.files_item_counts in DOLPHIN_SIZE:
        wanted.append(Want(DOLPHINRC, ("ContentDisplay",), "DirectorySizeMode", DOLPHIN_SIZE[arcon.files_item_counts],
                           f"Dolphin: folder item counts {arcon.files_item_counts}", "ContentCount", notify=False))
    actions = kconfig_steps(ctx, wanted, "files")
    notes = ["Files preferences recursive-search / show-create-link: Dolphin has no such setting, not mapped",
             "Dolphin keeps folder view settings per folder: the global view applies where none is saved yet"]
    if shortcuts:
        notes.append(Note("Dolphin: Ctrl+D = move to trash is skipped (Dolphin keeps its shortcuts in an XML file "
                          "FAI_LinOP does not edit) — set it in Dolphin → Settings → Configure Keyboard Shortcuts",
                          "Dolphin Ctrl+D to trash: skipped — set it in Dolphin's shortcut settings"))
    return actions, notes


# ===================================================================== module
class KdeModule(GeneratedDesktop):
    id = "desktop.kde"
    title = "KDE Plasma"
    ask = "Apply your KDE Plasma settings"
    summary = "your GNOME look, habits and shortcuts"
    features = ("DSK-026", "DSK-029", "DSK-030", "DSK-031")
    order = 420
    desktop = "kde"
    tool = "kwriteconfig6"

    def detect(self, ctx: Context) -> dict[str, Any]:
        return {"kglobalshortcutsrc": (config_home() / SHORTCUTS_FILE).is_file(),
                "plasma_apply": ctx.runner.which("plasma-apply-colorscheme") is not None}

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        mode = theme.theme_mode(answers, ctx)
        look, notes = plan_look(ctx, mode)
        plan.actions += look
        plan.notes += notes
        wall, notes = plan_wallpaper(ctx)
        plan.actions += wall
        plan.notes += notes
        dolphin, notes = plan_dolphin(ctx, shortcuts=bool(answers.get("shortcuts", True)))
        plan.actions += dolphin
        plan.notes += notes
        habits, notes = plan_habits(ctx)  # D40: not colours, so the "keep" colour mode does not hold them back
        plan.actions += habits  # last: the KWin reload follows every kwinrc write
        plan.notes += notes
        if answers.get("shortcuts", True):
            model, notes = model_for_profile(ctx.profile)
            plan.notes += notes
            keys = plan_shortcuts(ctx, model, replace=bool(answers.get("replace_conflicts")))
            plan.actions += keys.actions
            plan.notes += keys.notes
        if mode != "keep":  # the look sets the fonts: install them (K-2)
            self.plan_fonts(ctx, plan)
        return plan

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        """Restore every setting, then let a running KWin re-read kwinrc (window buttons, mouse, hot corner)."""
        result = super().rollback(ctx, entries)
        if any(str(e.get("target", "")).startswith(f"{KWINRC} ") and e.get("module") == self.id
               for e in entries) and not ctx.dry_run:
            reload = kwin_reconfigure(ctx)
            if reload is not None:
                ctx.runner.run(reload)
        return result
