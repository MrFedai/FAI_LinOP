"""XFCE adapter (``desktop.xfce``, DSK-027; shortcuts DSK-029 / DSK-030; dark mode DSK-031).

Everything goes through ``xfconf-query`` (the CommandRunner), read first, written only when it differs:

  * shortcuts (channel ``xfce4-keyboard-shortcuts``): window-manager actions as ``/xfwm4/custom/<accel> =
    <action>``, launchers / commands as ``/commands/custom/<accel> = <command>``. The whole channel is read first
    (``-l -v``): a chord that something else holds is a conflict, kept unless the user answered yes (then the old
    value is journaled and replaced). A tree XFCE has not initialised yet (no ``…/custom/override``) is left alone:
    writing into it would hide every XFCE default. Volume / brightness keys stay with the XFCE panel plugin /
    power manager (``native:`` in the model); actions xfwm4 lacks are reported (``none:``);
  * look (channel ``xsettings``): ThemeName (adw-gtk3-dark when the distro packages it, installed first; else
    GTK's built-in Adwaita-dark, reported — D35), IconThemeName, CursorThemeName / Size and the fonts from gno.conf,
    plus ``color-scheme`` through gsettings for libadwaita apps; Qt follows GTK by itself on XFCE;
  * wallpaper (channel ``xfce4-desktop``, D25 / D18): ``mode = "none"`` -> solid black on every backdrop xfdesktop
    knows, ``mode = "file"`` -> that image (zoomed);
  * GNOME habits (D40, values from gno.conf): xfwm4 ``button_layout`` ``|C`` + GTK ``Gtk/DecorationLayout``, Alt +
    drag (``easy_click``; Alt + right drag resizes by itself), Xft grayscale / slight, ``Gtk/EnableAnimations``
    off, NumLock (channel ``keyboards``); Thunar preferences (channel ``thunar``) and Ctrl+D = move to trash in its
    ``accels.scm`` (conflicts per DSK-030). Xfce has no title-bar right-click action and no night light: reported.

Every write journals the previous value (rollback restores it or removes a property that did not exist).
Monitors are not this module's: ``display.monitors`` is Deferred (D38 e), set them in the desktop's display
settings (GNOME Settings on the primary desktop); the xrandr back-end is kept (``display/xrandr.py``).
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fai_linop.core.errors import LinopError
from fai_linop.core.log import Note
from fai_linop.core.module import Action, Context, Plan
from fai_linop.desktop import theme
from fai_linop.desktop.shortcuts import (
    Binding,
    BindingPlan,
    Conflict,
    GeneratedDesktop,
    conflict_note,
    from_xfce,
    model_for_profile,
    setting_action,
    to_xfce,
)
from fai_linop.dotfiles.diff import SAME, FileChange, read_bytes
from fai_linop.fonts.manager import file_action, package_manager
from fai_linop.require.resolver import home_of

SHORTCUTS = "xfce4-keyboard-shortcuts"
XSETTINGS = "xsettings"
DESKTOP = "xfce4-desktop"
XFWM4 = "xfwm4"
KEYBOARDS = "keyboards"
THUNAR = "thunar"
TREES = ("xfwm4", "commands")


def xfconf_set(channel: str, prop: str, value: str, kind: str = "string") -> list[str]:
    return ["xfconf-query", "-c", channel, "-p", prop, "-n", "-t", kind, "-s", value]


def xfconf_reset(channel: str, prop: str) -> list[str]:
    return ["xfconf-query", "-c", channel, "-p", prop, "-r"]


def xfconf_read_argv(channel: str, prop: str) -> list[str]:
    return ["xfconf-query", "-c", channel, "-p", prop]


def xfconf_get(ctx: Context, channel: str, prop: str) -> str | None:
    res = ctx.runner.run(xfconf_read_argv(channel, prop), mutating=False)
    return res.stdout.rstrip("\n") if res.ok else None


def xfconf_list(ctx: Context, channel: str, *, values: bool = False) -> list[str] | None:
    res = ctx.runner.run(["xfconf-query", "-c", channel, "-l", *(["-v"] if values else [])], mutating=False)
    return res.stdout.splitlines() if res.ok else None


def setting(aid: str, description: str, channel: str, prop: str, value: str, previous: str | None, *,
            kind: str = "string", check: bool = True) -> Action:
    restore = xfconf_reset(channel, prop) if previous is None else xfconf_set(channel, prop, previous, kind)
    return setting_action(aid, description, xfconf_set(channel, prop, value, kind), restore, previous=previous,
                          target=f"{channel} {prop}", check=xfconf_read_argv(channel, prop) if check else (),
                          expect=value)


# ===================================================================== shortcuts
def parse_shortcuts(lines: Sequence[str]) -> dict[str, str]:
    """``xfconf-query -l -v`` lines -> ``{property: value}``."""
    out: dict[str, str] = {}
    for line in lines:
        m = re.match(r"^(/\S+)\s*(.*)$", line.rstrip())
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def bound_chords(props: dict[str, str]) -> dict[str, list[tuple[str, str, str]]]:
    """``{portable chord: [(property, tree, value)]}`` for the custom trees."""
    out: dict[str, list[tuple[str, str, str]]] = {}
    for prop, value in props.items():
        m = re.fullmatch(r"/(xfwm4|commands)/custom/(.+)", prop)
        if not m or m.group(2) == "override":
            continue
        chord = from_xfce(m.group(2))
        if chord:
            out.setdefault(chord, []).append((prop, m.group(1), value))
    return out


def target_of(b: Binding) -> tuple[str, str] | None:
    """(tree, value) of a binding on XFCE, None for native / none."""
    if b.xfce_kind == "xfwm4":
        return "xfwm4", b.xfce_value
    if b.xfce_kind == "command":
        return "commands", b.command if b.command and not b.role else b.xfce_value
    return None


def plan_shortcuts(model: Sequence[Binding], props: dict[str, str] | None, *, replace: bool) -> BindingPlan:
    out = BindingPlan()
    if props is None:
        out.notes.append(f"xfconf channel {SHORTCUTS} not readable: shortcuts not changed")
        return out
    ready = {tree for tree in TREES if f"/{tree}/custom/override" in props}
    for tree in TREES:
        if tree not in ready:
            out.notes.append(f"XFCE has not initialised its {tree} shortcuts yet (no /{tree}/custom/override): open "
                             "Settings → Keyboard / Window Manager once, then run again — not changed")
    bound = bound_chords(props)
    for b in model:
        target = target_of(b)
        if target is None:
            reason = b.xfce_value or "no XFCE equivalent"
            out.notes.append(f"shortcut {b.id}: {reason} — not bound by FAI_LinOP")
            continue
        tree, value = target
        if tree not in ready:
            continue
        existing = bound.get(b.keys, [])
        if any(t == tree and v == value for _, t, v in existing):
            continue  # already bound (idempotent)
        others = [(p, t, v) for p, t, v in existing if not (t == tree and v == value)]
        if others and not replace:
            for _, t, v in others:
                c = Conflict(b.id, b.keys, f"{t} '{v}'")
                out.conflicts.append(c)
                out.notes.append(conflict_note(c))
            continue
        prop, previous = f"/{tree}/custom/{to_xfce(b.keys)}", None
        for p, t, v in others:
            if t == tree:
                prop, previous = p, v  # the same property is overwritten below (old value journaled)
            else:
                out.actions.append(setting_action(
                    f"xfce:unbind:{p}", f"Remove {b.keys} from {t} '{v}' (replaced, you confirmed)",
                    xfconf_reset(SHORTCUTS, p), xfconf_set(SHORTCUTS, p, v), previous=v, target=f"{SHORTCUTS} {p}"))
        out.actions.append(setting(f"xfce:shortcut:{b.id}", f"Shortcut {b.keys} -> {b.label} ({value})", SHORTCUTS,
                                   prop, value, previous))
        bound[b.keys] = [(prop, tree, value)]
    return out


# ===================================================================== look
def plan_look(ctx: Context, mode: str) -> tuple[list[Action], list[str]]:
    if mode == "keep":
        return [], []
    arcon = theme.arcon_theme()
    notes: list[str] = []
    actions: list[Action] = []
    try:
        adw, packages, pkg_notes = theme.adw_status(ctx, package_manager(ctx))
    except LinopError as exc:
        adw, packages, pkg_notes = False, [], [f"adw-gtk3 theme: {exc} — GTK's built-in Adwaita is used"]
    actions += packages
    notes += pkg_notes
    wanted = (("/Net/ThemeName", arcon.gtk_for(mode, adw_available=adw), "string", "GTK theme"),
              ("/Net/IconThemeName", arcon.icon_theme, "string", "Icon theme"),
              ("/Gtk/CursorThemeName", arcon.cursor_theme, "string", "Cursor theme"),
              ("/Gtk/CursorThemeSize", str(arcon.cursor_size), "int", "Cursor size"),
              ("/Gtk/FontName", arcon.font, "string", "Font"),
              ("/Gtk/MonospaceFontName", arcon.monospace_font, "string", "Monospace font"))
    for prop, value, kind, label in wanted:
        old = xfconf_get(ctx, XSETTINGS, prop)
        if old != value:
            actions.append(setting(f"xfce:xsettings:{prop}", f"{label} {value}", XSETTINGS, prop, value, old,
                                   kind=kind))
    step = theme.gsettings_step(ctx, "color-scheme", arcon.color_scheme_for(mode))
    if step is not None:
        actions.append(step)
    notes.append(theme.qt_note("xfce"))
    return actions, notes


def parse_rgba(text: str | None) -> list[str] | None:
    """``xfconf-query`` array output -> the item values (None when unset / not an array)."""
    if not text or "array" not in text:
        return None
    return [line.strip() for line in text.splitlines()[1:] if re.fullmatch(r"-?\d+(\.\d+)?", line.strip())]


def rgba_argv(prop: str, values: Sequence[str]) -> list[str]:
    return ["xfconf-query", "-c", DESKTOP, "-p", prop, "-n", *[a for v in values for a in ("-t", "double", "-s", v)]]


def own_picture(image: str | None, home: Path) -> bool:
    """D18 on XFCE (owner 2026-12-13): a picture inside the user's home directory is the user's own choice and is
    kept. xfdesktop writes the distribution's default picture into the same property, so "set" cannot mean "chosen"
    as it does in dconf: a picture that ships with the system (outside the home directory), or none, counts as the
    distribution default."""
    return bool(image) and Path(image).is_absolute() and Path(image).is_relative_to(home)


def own_colour(style: str | None, rgba: Sequence[str] | None) -> bool:
    """A backdrop without a picture (``image-style`` 0) whose colour the user set to something other than black is
    the user's own choice too (as on Plasma). No colour set = xfdesktop's default colour, not a choice."""
    return style == "0" and bool(rgba) and any(float(v) != 0.0 for v in list(rgba)[:3])


def plan_wallpaper(ctx: Context) -> tuple[list[Action], list[str]]:
    props = xfconf_list(ctx, DESKTOP)
    bases = sorted(p[: -len("/last-image")] for p in props or [] if p.endswith("/last-image"))
    if not bases:
        return [], ["xfdesktop has not written backdrop settings yet: wallpaper not changed (run again after the "
                    "first XFCE login)"]
    mode = ctx.profile.setting("wallpaper", "mode")
    actions: list[Action] = []
    if mode == "file":
        image = Path(os.path.expanduser(str(ctx.profile.setting("wallpaper", "file"))))
        if not image.is_file():
            return [], [f"wallpaper: {image} not found (clone your private wallpaper repo first, D25) — not changed"]
        for base in bases:
            for key, value, kind in (("last-image", str(image), "string"), ("image-style", "5", "int")):
                old = xfconf_get(ctx, DESKTOP, f"{base}/{key}")
                if old != value:
                    actions.append(setting(f"xfce:wallpaper:{base}/{key}", f"Wallpaper {key} = {value} ({base})",
                                           DESKTOP, f"{base}/{key}", value, old, kind=kind))
        return actions, []
    black = ["0.000000", "0.000000", "0.000000", "1.000000"]
    home = home_of()
    kept = [base for base in bases
            if own_picture(xfconf_get(ctx, DESKTOP, f"{base}/last-image"), home)
            or own_colour(xfconf_get(ctx, DESKTOP, f"{base}/image-style"),
                          parse_rgba(xfconf_get(ctx, DESKTOP, f"{base}/rgba1")))]
    for base in bases:
        if base in kept:
            continue
        for key in ("image-style", "color-style"):
            old = xfconf_get(ctx, DESKTOP, f"{base}/{key}")
            if old != "0":
                actions.append(setting(f"xfce:wallpaper:{base}/{key}", f"Wallpaper {key} = 0 (solid colour, D18)",
                                       DESKTOP, f"{base}/{key}", "0", old, kind="int"))
        prop = f"{base}/rgba1"
        old_rgba = parse_rgba(xfconf_get(ctx, DESKTOP, prop))
        if old_rgba is None or [float(v) for v in old_rgba] != [float(v) for v in black]:
            restore = xfconf_reset(DESKTOP, prop) if not old_rgba else rgba_argv(prop, old_rgba)
            actions.append(setting_action(f"xfce:wallpaper:{prop}", f"Wallpaper colour black ({base}, D18)",
                                          rgba_argv(prop, black), restore,
                                          previous=" ".join(old_rgba) if old_rgba else None,
                                          target=f"{DESKTOP} {prop}"))
    if not kept:
        return actions, []
    if len(kept) == len(bases):
        return actions, ["wallpaper: kept (yours)"]
    return actions, [f"wallpaper: kept (yours) on {len(kept)} of {len(bases)} backdrops — your own wallpaper stays (D18)"]



# ===================================================================== GNOME habits (D40)
XFWM_BUTTONS = {"close": "C", "minimize": "H", "maximize": "M"}  # xfwm4 src/frame.c getButtonFromLetter
GTK_BUTTONS = ("icon", "menu", "minimize", "maximize", "close")  # names GTK's decoration-layout knows
XFT_HINTSTYLE = {"none": "hintnone", "slight": "hintslight", "medium": "hintmedium", "full": "hintfull"}
THUNAR_VIEWS = {"icon-view": "ThunarIconView", "list-view": "ThunarDetailsView"}
THUNAR_WHEN = {"always": "ALWAYS", "local-only": "ONLY_LOCAL", "never": "NEVER"}
THUNAR_SEARCH = {"always": "ALWAYS", "local-only": "LOCAL", "never": "NEVER"}
THUNAR_ACCELS = Path(".config/Thunar/accels.scm")  # relative to $HOME (thunar-application.c ACCEL_MAP_PATH)
THUNAR_TRASH = "<Actions>/ThunarActionManager/move-to-trash"  # default "" (the Delete key is trash-delete)
TRASH_CHORD = "Ctrl+D"
# Thunar 4.18 / 4.20 default owners of Ctrl+D (thunar-action-manager.c): "Add Bookmark"
THUNAR_DEFAULTS = {"<Actions>/ThunarShortcutsPane/sendto-shortcuts": "<Primary>D"}
_ACCEL_LINE = re.compile(r'^\s*(;\s*)?\(gtk_accel_path\s+"([^"]*)"\s+"([^"]*)"\)\s*$')


def xfwm_layout(arcon: theme.ArconTheme) -> str:
    """gno.conf ``button-layout`` -> xfwm4 ``button_layout`` (``appmenu:close`` -> ``|C``; '|' = the title)."""
    left, right = arcon.buttons
    return "".join(XFWM_BUTTONS.get(b, "") for b in left) + "|" + "".join(XFWM_BUTTONS.get(b, "") for b in right)


def gtk_layout(arcon: theme.ArconTheme) -> str:
    """The same layout for GTK's client-side title bars (``Gtk/DecorationLayout``): GNOME's ``appmenu`` is not a
    GTK button name, so ``appmenu:close`` -> ``:close``."""
    left, right = arcon.buttons
    return ",".join(b for b in left if b in GTK_BUTTONS) + ":" + ",".join(b for b in right if b in GTK_BUTTONS)


def plan_habits(ctx: Context) -> tuple[list[Action], list[str]]:
    """gno.conf's window buttons, mouse, rendering, animations and NumLock as xfconf settings (D40)."""
    arcon = theme.arcon_theme()
    grayscale = arcon.font_antialiasing == "grayscale"
    wanted: list[tuple[str, str, str, str, str]] = [
        (XFWM4, "/general/button_layout", xfwm_layout(arcon), "string", "Window buttons: close only, on the right"),
        (XSETTINGS, "/Gtk/DecorationLayout", gtk_layout(arcon), "string", "GTK title bars: the same buttons"),
        (XSETTINGS, "/Xft/Antialias", "0" if arcon.font_antialiasing == "none" else "1", "int", "Font smoothing on"),
        (XSETTINGS, "/Xft/RGBA", "none" if grayscale else "rgb", "string", f"Font smoothing {arcon.font_antialiasing}"),
        (XSETTINGS, "/Xft/Hinting", "0" if arcon.font_hinting == "none" else "1", "int", "Font hinting on"),
        (XSETTINGS, "/Xft/HintStyle", XFT_HINTSTYLE.get(arcon.font_hinting, "hintslight"), "string",
         f"Font hinting {arcon.font_hinting}"),
        (XSETTINGS, "/Gtk/EnableAnimations", "true" if arcon.animations else "false", "bool",
         f"Animations {'on' if arcon.animations else 'off'}"),
    ]
    if arcon.modifier:  # xfwm4 easy_click: modifier + left drag moves, + right drag resizes (built in)
        wanted.append((XFWM4, "/general/easy_click", arcon.modifier, "string", f"{arcon.modifier} + drag moves windows"))
    if arcon.numlock:  # xfsettingsd applies Numlock at login while RestoreNumlock is true
        wanted += [(KEYBOARDS, "/Default/Numlock", "true", "bool", "NumLock on at login"),
                   (KEYBOARDS, "/Default/RestoreNumlock", "true", "bool", "NumLock restored at login")]
    actions = xfconf_steps(ctx, wanted, "habit")
    notes: list[str] = []
    if arcon.titlebar_right_click != "menu":
        notes.append(Note(f"Xfce cannot {arcon.titlebar_right_click} on a title-bar right-click (xfwm4 opens the "
                          "window menu): that GNOME habit is not carried over",
                          "title-bar right-click: Xfce cannot minimize — not carried over"))
    if arcon.night_light:
        notes.append(Note(f"Xfce has no night light: GNOME's night light ({arcon.night_light_temperature} K) is not "
                          "available here — FAI_LinOP installs no redshift",
                          "night light: not available on Xfce — not carried over"))
    if not arcon.hot_corners:
        notes.append("hot corners: xfwm4 has none, nothing to turn off")
    return actions, notes


def xfconf_steps(ctx: Context, wanted: Sequence[tuple[str, str, str, str, str]], group: str) -> list[Action]:
    """One journaled ``xfconf-query`` step per property that differs (idempotent)."""
    actions: list[Action] = []
    for channel, prop, value, kind, label in wanted:
        old = xfconf_get(ctx, channel, prop)
        if old != value:
            actions.append(setting(f"xfce:{group}:{channel}{prop}", label, channel, prop, value, old, kind=kind))
    return actions


def plan_thunar(ctx: Context, *, shortcuts: bool, replace: bool) -> tuple[list[Action], list[str]]:
    """Thunar = the Xfce Files (Nautilus is not installed): gno.conf's Files preferences as the ``thunar`` channel,
    Ctrl+D = move to trash in Thunar's own ``accels.scm`` (D40)."""
    if ctx.runner.which("thunar") is None:
        return [], ["Files preferences: Thunar is absent, nothing to set"]
    arcon = theme.arcon_theme()
    wanted = []
    if arcon.files_view in THUNAR_VIEWS:
        wanted.append((THUNAR, "/default-view", THUNAR_VIEWS[arcon.files_view], "string", "Thunar: icon view"
                       if arcon.files_view == "icon-view" else "Thunar: list view"))
    if arcon.files_thumbnails in THUNAR_WHEN:
        wanted.append((THUNAR, "/misc-thumbnail-mode", f"THUNAR_THUMBNAIL_MODE_{THUNAR_WHEN[arcon.files_thumbnails]}",
                       "string", f"Thunar: thumbnails {arcon.files_thumbnails}"))
    if arcon.files_item_counts in THUNAR_WHEN:
        wanted.append((THUNAR, "/misc-folder-item-count",
                       f"THUNAR_FOLDER_ITEM_COUNT_{THUNAR_WHEN[arcon.files_item_counts]}", "string",
                       f"Thunar: folder item counts {arcon.files_item_counts}"))
    if arcon.files_recursive_search in THUNAR_SEARCH:
        wanted.append((THUNAR, "/misc-recursive-search",
                       f"THUNAR_RECURSIVE_SEARCH_{THUNAR_SEARCH[arcon.files_recursive_search]}", "string",
                       f"Thunar: recursive search {arcon.files_recursive_search}"))
    actions = xfconf_steps(ctx, wanted, "files")
    notes = ["Files preference show-create-link: Thunar has no such setting, not mapped"]
    if shortcuts:
        trash, trash_notes = plan_thunar_trash(ctx, replace=replace)
        actions += trash
        notes += trash_notes
    return actions, notes


def parse_accels(text: str) -> dict[str, tuple[str, bool]]:
    """``accels.scm`` -> ``{accel path: (accelerator, changed)}``; a ``;`` line is Thunar's unchanged default."""
    out: dict[str, tuple[str, bool]] = {}
    for line in text.splitlines():
        m = _ACCEL_LINE.match(line)
        if m:
            out[m.group(2)] = (m.group(3), not m.group(1))
    return out


def set_accels(text: str, values: dict[str, str]) -> str:
    """Set (uncomment) the lines of ``values``; every other line stays as it is; missing paths are appended."""
    lines, done = [], set()
    for line in text.splitlines():
        m = _ACCEL_LINE.match(line)
        if m and m.group(2) in values:
            lines.append(f'(gtk_accel_path "{m.group(2)}" "{values[m.group(2)]}")')
            done.add(m.group(2))
        else:
            lines.append(line)
    lines += [f'(gtk_accel_path "{path}" "{accel}")' for path, accel in values.items() if path not in done]
    return "\n".join(lines) + "\n"


def plan_thunar_trash(ctx: Context, *, replace: bool) -> tuple[list[Action], list[str]]:
    """Ctrl+D moves the selection to the trash in Thunar, as in GNOME Files (never a permanent delete). A chord that
    another Thunar action holds (by default "Add Bookmark") is a conflict: kept unless confirmed (DSK-030)."""
    target = home_of() / THUNAR_ACCELS
    old = read_bytes(target)
    text = (old or b"").decode("utf-8", "replace")
    current = {path: (accel, False) for path, accel in THUNAR_DEFAULTS.items()}
    current.update(parse_accels(text))
    holders = [p for p, (accel, _) in current.items() if p != THUNAR_TRASH and from_xfce(accel) == TRASH_CHORD]
    mine = current.get(THUNAR_TRASH, ("", False))
    if from_xfce(mine[0]) == TRASH_CHORD and mine[1] and not holders:
        return [], []  # already bound (idempotent)
    if holders and not replace:
        return [], [conflict_note(Conflict("files-trash", TRASH_CHORD, f"Thunar {h.rsplit('/', 1)[-1]}"))
                    for h in holders]
    values = {THUNAR_TRASH: to_xfce(TRASH_CHORD), **{h: "" for h in holders}}
    change = FileChange("Thunar-accels.scm", target, set_accels(text, values).encode(), old,
                        f"live:~/{THUNAR_ACCELS}", "generated:Ctrl+D = move to trash (Files habit)")
    if change.status == SAME:
        return [], []
    actions: list[Action] = []
    notes = ["Thunar reads its shortcuts when it starts: the new Ctrl+D works in the next Thunar window"]
    if ctx.runner.which("pgrep") is not None and ctx.runner.run(["pgrep", "-x", "thunar"], mutating=False).ok:
        # a running Thunar writes its shortcut map back when it quits: quit it first, or the line is lost
        actions.append(Action("xfce:thunar-quit", "Quit Thunar so it reads the new shortcut", kind="command",
                              argv=("thunar", "-q"), reversible=True))
    actions.append(file_action(change, f"Ctrl+D = move to trash in Thunar (~/{THUNAR_ACCELS})"))
    return actions, notes

# ===================================================================== module
class XfceModule(GeneratedDesktop):
    id = "desktop.xfce"
    title = "Xfce"
    ask = "Apply your Xfce settings"
    summary = "your GNOME look, habits and shortcuts"
    features = ("DSK-027", "DSK-029", "DSK-030", "DSK-031")
    order = 430
    desktop = "xfce"
    tool = "xfconf-query"

    def detect(self, ctx: Context) -> dict[str, Any]:
        return {"xfconf": ctx.runner.which("xfconf-query") is not None}

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        mode = theme.theme_mode(answers, ctx)
        look, notes = plan_look(ctx, mode)
        plan.actions += look
        plan.notes += notes
        wall, notes = plan_wallpaper(ctx)
        plan.actions += wall
        plan.notes += notes
        habits, notes = plan_habits(ctx)  # D40: not colours, so the "keep" colour mode does not hold them back
        plan.actions += habits
        plan.notes += notes
        shortcuts, replace = bool(answers.get("shortcuts", True)), bool(answers.get("replace_conflicts"))
        files, notes = plan_thunar(ctx, shortcuts=shortcuts, replace=replace)
        plan.actions += files
        plan.notes += notes
        if shortcuts:
            model, notes = model_for_profile(ctx.profile)
            plan.notes += notes
            lines = xfconf_list(ctx, SHORTCUTS, values=True)
            keys = plan_shortcuts(model, parse_shortcuts(lines) if lines is not None else None,
                                  replace=bool(answers.get("replace_conflicts")))
            plan.actions += keys.actions
            plan.notes += keys.notes
        if mode != "keep":  # the look sets the fonts: install them (K-2)
            self.plan_fonts(ctx, plan)
        return plan
