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
    knows, ``mode = "file"`` -> that image (zoomed).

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
from fai_linop.fonts.manager import package_manager

SHORTCUTS = "xfce4-keyboard-shortcuts"
XSETTINGS = "xsettings"
DESKTOP = "xfce4-desktop"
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
    for base in bases:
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
    return actions, []


# ===================================================================== module
class XfceModule(GeneratedDesktop):
    id = "desktop.xfce"
    title = "Xfce"
    ask = "Apply your Xfce settings"
    summary = "colour mode, your shortcuts, fonts and icons"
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
        if answers.get("shortcuts", True):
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
