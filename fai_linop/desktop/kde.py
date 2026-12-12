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
  * wallpaper (D25 / D18): ``wallpaper.mode = "file"`` -> ``plasma-apply-wallpaperimage``; solid black has no
    command-line tool in Plasma, so it is an instruction.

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

from fai_linop.core.module import Action, Context, Plan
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


def kwrite(path: Sequence[str], key: str, value: str | None, file: str = SHORTCUTS_FILE) -> list[str]:
    groups = [arg for g in path for arg in ("--group", g)]
    tail = ["--delete"] if value is None else [value]
    return ["kwriteconfig6", "--file", file, *groups, "--key", key, *tail]


def kread_argv(path: Sequence[str], key: str, file: str = SHORTCUTS_FILE) -> list[str]:
    return ["kreadconfig6", "--file", file, *[a for g in path for a in ("--group", g)], "--key", key]


def kread(ctx: Context, path: Sequence[str], key: str, file: str) -> str | None:
    if ctx.runner.which("kreadconfig6") is None:
        return None
    res = ctx.runner.run(kread_argv(path, key, file), mutating=False)
    value = res.stdout.rstrip("\n") if res.ok else ""
    return value or None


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
    mode = ctx.profile.setting("wallpaper", "mode")
    if mode != "file":
        return [], ["wallpaper: solid black (D18) has no Plasma command — right-click the desktop → Configure "
                    "Desktop and Wallpaper → Wallpaper type 'Plain Color' → black"]
    image = Path(os.path.expanduser(str(ctx.profile.setting("wallpaper", "file"))))
    if not image.is_file():
        return [], [f"wallpaper: {image} not found (clone your private wallpaper repo first, D25) — not changed"]
    if ctx.runner.which("plasma-apply-wallpaperimage") is None:
        return [], ["plasma-apply-wallpaperimage not found: wallpaper not changed"]
    return [Action("kde:wallpaper", f"Wallpaper {image}", kind="command", reversible=False,
                   argv=("plasma-apply-wallpaperimage", str(image)),
                   details=["the previous Plasma wallpaper is not recorded: not rolled back"])], []


# ===================================================================== module
class KdeModule(GeneratedDesktop):
    id = "desktop.kde"
    title = "KDE Plasma"
    ask = "Apply your KDE Plasma settings"
    summary = "colour mode, your shortcuts, fonts and icons"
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
        if answers.get("shortcuts", True):
            model, notes = model_for_profile(ctx.profile)
            plan.notes += notes
            keys = plan_shortcuts(ctx, model, replace=bool(answers.get("replace_conflicts")))
            plan.actions += keys.actions
            plan.notes += keys.notes
        if mode != "keep":  # the look sets the fonts: install them (K-2)
            self.plan_fonts(ctx, plan)
        return plan
