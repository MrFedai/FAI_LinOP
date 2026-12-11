"""Generic adapter for a desktop FAI_LinOP has no adapter for (``desktop.generic``, DSK-028, D34g).

An unknown desktop gets correct manual instructions instead of guessed changes, and never a crash: the plan is
a list of read-only "manual" steps (the portable shortcuts, the ArCoN look, Qt, monitors, wallpaper) plus where
that desktop keeps those settings when it is a known one. Applying the plan only prints the steps; nothing on
the system changes, so there is nothing to roll back.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fai_linop.core.module import Action, Context, Module, ModuleResult, Plan, Problem
from fai_linop.core.state import COMPLETED
from fai_linop.desktop import theme
from fai_linop.desktop.shortcuts import Binding, model_for_profile, session_of

ADAPTED = ("gnome", "hyprland", "kde", "xfce")  # desktops with their own module

# where a known desktop keeps keyboard shortcuts / appearance (settings tools, verified names)
WHERE: Mapping[str, tuple[str, str]] = {
    "cinnamon": ("System Settings → Keyboard → Shortcuts", "System Settings → Themes"),
    "mate": ("Control Center → Keyboard Shortcuts (mate-keybinding-properties)",
             "Control Center → Appearance (mate-appearance-properties)"),
    "budgie": ("GNOME Settings → Keyboard → Keyboard Shortcuts", "Budgie Desktop Settings → Style"),
    "lxqt": ("LXQt Configuration Center → Shortcut Keys (lxqt-config-globalkeyshortcuts)",
             "LXQt Configuration Center → Appearance (lxqt-config-appearance)"),
    "lxde": ("the <keyboard> section of ~/.config/openbox/lxde-rc.xml", "Customize Look and Feel (lxappearance)"),
    "cosmic": ("COSMIC Settings → Input Devices → Keyboard → Keyboard Shortcuts",
               "COSMIC Settings → Desktop → Appearance"),
    "sway": ("bindsym lines in ~/.config/sway/config", "gsettings org.gnome.desktop.interface (GTK) in the config"),
    "pantheon": ("System Settings → Keyboard → Shortcuts", "System Settings → Desktop → Appearance"),
    "deepin": ("Control Center → Keyboard and Language → Shortcuts", "Control Center → Personalization"),
    "unity": ("System Settings → Keyboard → Shortcuts", "System Settings → Appearance"),
}


def manual(aid: str, text: str) -> Action:
    return Action(aid, text, kind="manual", mutating=False)


def shortcut_line(b: Binding) -> str:
    what = f"start {b.command}" if b.command else (f"open the default {b.role}" if b.role else b.label)
    return f"Shortcut {b.keys}: {what}"


def instructions(ctx: Context, desktop: str, name: str) -> tuple[list[Action], list[str]]:
    keys_at, look_at = WHERE.get(desktop, ("your desktop's keyboard-shortcut settings",
                                           "your desktop's appearance settings"))
    model, notes = model_for_profile(ctx.profile)
    arcon = theme.arcon_theme()
    mode = ctx.profile.setting("theme", "mode")
    actions = [manual("manual:intro", f"{name}: no FAI_LinOP adapter — set these by hand (nothing is changed)")]
    actions += [manual(f"manual:shortcut:{b.id}", f"{shortcut_line(b)} — in {keys_at}") for b in model]
    gtk = arcon.gtk_for(mode, adw_available=True) if mode != "keep" else ""
    if gtk:
        actions.append(manual("manual:theme", f"{mode.capitalize()} mode in {look_at}: GTK theme {gtk} (GTK's "
                              f"built-in Adwaita{'-dark' if mode == 'dark' else ''} when adw-gtk3 is not installed), "
                              f"icons {arcon.icon_theme}, cursor {arcon.cursor_theme} size {arcon.cursor_size}, "
                              f"fonts {arcon.font} / {arcon.monospace_font}"))
        actions.append(manual("manual:qt", "Qt apps: set QT_QPA_PLATFORMTHEME=gtk3 in your session environment so Qt "
                              "follows the GTK theme (no Kvantum / qt5ct needed)"))
    actions.append(manual("manual:monitors", "Monitors: use your desktop's display settings; your layout is the "
                          "[display] monitors list in the profile, matched by EDID identity (vendor / product / "
                          "serial), never by connector name (D13)"))
    if ctx.profile.setting("wallpaper", "mode") == "file":
        actions.append(manual("manual:wallpaper", f"Wallpaper: {ctx.profile.setting('wallpaper', 'file')}"))
    else:
        actions.append(manual("manual:wallpaper", "Wallpaper: none — solid black (D18)"))
    return actions, notes


class GenericDesktopModule(Module):
    id = "desktop.generic"
    title = "Other desktop (manual instructions)"
    ask = "Show the desktop setup steps"
    summary = "how to set theme, fonts and shortcuts by hand here; nothing is changed"
    features = ("DSK-028",)
    reversible = True  # nothing is changed
    order = 440
    menu = "desktop"

    def skip_reason(self, ctx: Context) -> str:
        problems = self.validate(ctx, {})
        return problems[0].message if problems else ""

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        desktop = getattr(session_of(ctx), "desktop", "") or ""
        if not desktop:
            return [Problem("no desktop session found (console / SSH): nothing to describe")]
        if desktop in ADAPTED:
            return [Problem(f"{session_of(ctx).desktop_name} has its own module (desktop.{desktop})")]
        return []

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        session = session_of(ctx)
        desktop = getattr(session, "desktop", "") or "unknown"
        actions, notes = instructions(ctx, desktop, getattr(session, "desktop_name", desktop) or desktop)
        return Plan(self.id, actions, notes)

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        result = ModuleResult(self.id)
        for action in plan.actions:
            ctx.log.info(action.description)
            ctx.journal.record(self.id, action.id, COMPLETED, kind="manual", phase="apply", mutating=False)
            result.done.append(action.id)
        result.messages.append("manual steps only: nothing on the system was changed")
        return result
