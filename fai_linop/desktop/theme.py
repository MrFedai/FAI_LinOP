"""ArCoN themes carried over to every desktop (DSK-031): dark mode for KDE / XFCE / Hyprland, GTK + Qt.

The source of the look is the owner's ``configs/gno.conf`` ``[org/gnome/desktop/interface]`` (read only, D8):
``gtk-theme='adw-gtk3-dark'``, ``color-scheme='prefer-dark'``, icon / cursor theme, cursor size and fonts.
GNOME applies that file itself (M6a); this module turns the same values into each other desktop's native
settings, without installing a competing theme system (no Kvantum, no qt5ct / qt6ct, no theme installers):

  * KDE Plasma: Breeze Dark colour scheme (``plasma-apply-colorscheme``) + breeze-dark icons + the ArCoN fonts;
    GTK apps follow Plasma through kde-gtk-config, Qt is native;
  * XFCE: xsettings ThemeName / IconThemeName / CursorThemeName / CursorThemeSize / fonts (adw-gtk3-dark when the
    distro packages it, otherwise GTK's built-in Adwaita-dark — reported, D35) + ``color-scheme`` for libadwaita
    apps; Qt picks its gtk3 platform theme by itself on XFCE (Qt's list of GTK-based desktops), so it follows;
  * Hyprland: GTK reads the same ``org.gnome.desktop.interface`` keys (``hyprland_dark_plan``); Qt needs
    ``QT_QPA_PLATFORMTHEME=gtk3`` in the session environment, which only the user's own Hyprland config can set
    (hyprland.conf is never edited, D8) — reported as an instruction. ``desktop.hyprland`` calls
    ``hyprland_dark_plan`` (``desktop/hyprland.py`` ``plan_dark``).

Terminal themes stay where M5 put them (``[terminal] kitty_theme / alacritty_theme``); the Hyprland colours are
``configs/hypr/linop-colors.conf`` (D18). ``CATALOG`` lists every selectable ArCoN theme for reports and the
generic instructions. Wallpapers follow D25 / D18: ``wallpaper.mode = "none"`` = solid black.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fai_linop.core.module import Action, Context
from fai_linop.core.profile import ALACRITTY_THEMES, KITTY_THEMES
from fai_linop.desktop.shortcuts import GNO_CONF, SettingAction, gnome_value, setting_action

MODES = ("dark", "light", "keep")
ADW_PACKAGE = "adw-gtk-theme"  # logical id in data/packages.toml
BUILTIN_GTK = "Adwaita"  # compiled into GTK3: present on every distribution
BUILTIN_GTK_DARK = f"{BUILTIN_GTK}-dark"  # GNOME's gtk-theme when adw-gtk3 cannot be installed (D18 #1, v4.0.1)
INTERFACE = "org/gnome/desktop/interface"
WM_PREFERENCES = "org/gnome/desktop/wm/preferences"
KEYBOARD = "org/gnome/desktop/peripherals/keyboard"
NIGHT_LIGHT = "org/gnome/settings-daemon/plugins/color"
NAUTILUS = "org/gnome/nautilus/preferences"
GSETTINGS_SCHEMA = "org.gnome.desktop.interface"
KDE_SCHEMES = {"dark": ("BreezeDark", "breeze-dark"), "light": ("BreezeLight", "breeze")}
QT_ENV = "QT_QPA_PLATFORMTHEME=gtk3"


@dataclass(frozen=True)
class ArconTheme:
    """The look in gno.conf (values exactly as written there)."""

    gtk_theme: str = "adw-gtk3-dark"
    color_scheme: str = "prefer-dark"
    icon_theme: str = "Adwaita"
    cursor_theme: str = "default"
    cursor_size: int = 24
    font: str = "Adwaita Sans 11"
    monospace_font: str = "JetBrains Mono 11"
    # GNOME habits carried to KDE / Xfce (D40): window buttons + mouse, night light, rendering, Files preferences
    button_layout: str = "appmenu:close"
    titlebar_right_click: str = "minimize"
    mouse_modifier: str = "<Alt>"
    resize_with_right_button: bool = True
    night_light: bool = True
    night_light_temperature: int = 3700
    font_antialiasing: str = "grayscale"
    font_hinting: str = "slight"
    animations: bool = False
    hot_corners: bool = False
    numlock: bool = True
    files_view: str = "icon-view"
    files_thumbnails: str = "always"
    files_item_counts: str = "always"
    files_recursive_search: str = "always"
    files_create_link: bool = False

    @property
    def buttons(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """``"appmenu:close"`` -> (("appmenu",), ("close",)): GNOME's button names left and right of the title."""
        left, _, right = self.button_layout.partition(":")
        return (tuple(b for b in left.split(",") if b.strip()), tuple(b for b in right.split(",") if b.strip()))

    @property
    def modifier(self) -> str:
        """``"<Alt>"`` -> ``"Alt"`` (``"Super"`` for ``<Super>``); '' when gno.conf disables the modifier."""
        return self.mouse_modifier.strip("<>").capitalize()

    def gtk_for(self, mode: str, *, adw_available: bool) -> str:
        """GTK theme name for ``mode``: the ArCoN adw-gtk3 pair when installable, else GTK's built-in Adwaita."""
        base = re.sub(r"-dark$", "", self.gtk_theme) if adw_available else BUILTIN_GTK
        return f"{base}-dark" if mode == "dark" else base

    def color_scheme_for(self, mode: str) -> str:
        return self.color_scheme if mode == "dark" else "default"


def arcon_theme(path: Path = GNO_CONF) -> ArconTheme:
    """Read the interface keys from gno.conf; a missing key keeps the documented default."""
    text = path.read_text(encoding="utf-8")
    default = ArconTheme()

    def value(key: str, fallback: str, section: str = INTERFACE) -> str:
        return gnome_value(text, f"{section}:{key}") or fallback

    def flag(key: str, fallback: bool, section: str = INTERFACE) -> bool:
        raw = gnome_value(text, f"{section}:{key}")
        return raw == "true" if raw in ("true", "false") else fallback

    def number(key: str, fallback: int, section: str = INTERFACE) -> int:
        m = re.search(r"(\d+)$", gnome_value(text, f"{section}:{key}"))  # "uint32 3700" -> 3700
        return int(m.group(1)) if m else fallback

    return ArconTheme(
        gtk_theme=value("gtk-theme", default.gtk_theme),
        color_scheme=value("color-scheme", default.color_scheme),
        icon_theme=value("icon-theme", default.icon_theme),
        cursor_theme=value("cursor-theme", default.cursor_theme),
        cursor_size=number("cursor-size", default.cursor_size),
        font=value("font-name", default.font),
        monospace_font=value("monospace-font-name", default.monospace_font),
        button_layout=value("button-layout", default.button_layout, WM_PREFERENCES),
        titlebar_right_click=value("action-right-click-titlebar", default.titlebar_right_click, WM_PREFERENCES),
        mouse_modifier=value("mouse-button-modifier", default.mouse_modifier, WM_PREFERENCES),
        resize_with_right_button=flag("resize-with-right-button", default.resize_with_right_button, WM_PREFERENCES),
        night_light=flag("night-light-enabled", default.night_light, NIGHT_LIGHT),
        night_light_temperature=number("night-light-temperature", default.night_light_temperature, NIGHT_LIGHT),
        font_antialiasing=value("font-antialiasing", default.font_antialiasing),
        font_hinting=value("font-hinting", default.font_hinting),
        animations=flag("enable-animations", default.animations),
        hot_corners=flag("enable-hot-corners", default.hot_corners),
        numlock=flag("numlock-state", default.numlock, KEYBOARD),
        files_view=value("default-folder-viewer", default.files_view, NAUTILUS),
        files_thumbnails=value("show-image-thumbnails", default.files_thumbnails, NAUTILUS),
        files_item_counts=value("show-directory-item-counts", default.files_item_counts, NAUTILUS),
        files_recursive_search=value("recursive-search", default.files_recursive_search, NAUTILUS),
        files_create_link=flag("show-create-link", default.files_create_link, NAUTILUS),
    )


def split_font(spec: str) -> tuple[str, int]:
    """``"Adwaita Sans 11"`` -> ``("Adwaita Sans", 11)`` (Pango font description: family then size)."""
    m = re.fullmatch(r"(.+?)\s+(\d+)", spec.strip())
    return (m.group(1), int(m.group(2))) if m else (spec.strip(), 11)


def qt_font(spec: str) -> str:
    """Pango description -> the Qt 6 font string KDE stores in kdeglobals (family, point size, weight 400)."""
    family, size = split_font(spec)
    return f"{family},{size},-1,5,400,0,0,0,0,0,0,0,0,0,0,1"


@dataclass(frozen=True)
class CatalogEntry:
    kind: str
    name: str
    where: str


def catalog() -> list[CatalogEntry]:
    """Every selectable ArCoN theme and where it is set (DSK-031: carried over, selectable)."""
    arcon = arcon_theme()
    rows = [
        CatalogEntry("gtk", arcon.gtk_theme, "GNOME: configs/gno.conf (D8) · XFCE / Hyprland: generated · KDE: Breeze"),
        CatalogEntry("colour scheme", "Breeze Dark", "KDE Plasma ([theme] mode)"),
        CatalogEntry("hyprland colours", "linop-colors.conf", "configs/hypr/linop-colors.conf (D18)"),
        CatalogEntry("wallpaper", "solid black / private repo", "[wallpaper] mode / repo (D18, D25)"),
    ]
    rows += [CatalogEntry("kitty", t, "[terminal] kitty_theme") for t in KITTY_THEMES if t != "none"]
    rows += [CatalogEntry("alacritty", t, "[terminal] alacritty_theme") for t in ALACRITTY_THEMES if t != "none"]
    return rows


def theme_mode(answers: dict[str, Any], ctx: Context) -> str:
    mode = str(answers.get("theme", ctx.profile.setting("theme", "mode")))
    return mode if mode in MODES else "dark"


# ===================================================================== GTK via gsettings (XFCE, Hyprland)
def gsettings_get(ctx: Context, key: str) -> str | None:
    """Current ``org.gnome.desktop.interface <key>`` without quotes; None when gsettings cannot answer."""
    if ctx.runner.which("gsettings") is None:
        return None
    res = ctx.runner.run(["gsettings", "get", GSETTINGS_SCHEMA, key], mutating=False)
    if not res.ok:
        return None
    return res.stdout.strip().strip("'")


def gsettings_step(ctx: Context, key: str, value: str) -> SettingAction | None:
    """One ``gsettings set`` when the key differs (idempotent); restore = the previous value."""
    current = gsettings_get(ctx, key)
    if current is None or current == value:
        return None
    action = setting_action(
        f"gsettings:{key}", f"Set {key} = '{value}' (GTK / libadwaita apps)",
        ["gsettings", "set", GSETTINGS_SCHEMA, key, value],
        ["gsettings", "set", GSETTINGS_SCHEMA, key, current] if current else ["gsettings", "reset", GSETTINGS_SCHEMA,
                                                                              key],
        previous=current, target=f"gsettings {GSETTINGS_SCHEMA} {key}",
        check=["gsettings", "get", GSETTINGS_SCHEMA, key], expect=f"'{value}'")
    return action


def hyprland_dark_plan(ctx: Context, mode: str, *, adw_available: bool) -> tuple[list[Action], list[str]]:
    """Dark / light mode for a Hyprland session: GTK + libadwaita through gsettings, Qt as an instruction.

    Contract (``desktop/hyprland.py`` ``plan_dark``): call it with the answered mode and whether the adw-gtk3 theme is (or
    will be) installed; append the actions (``SettingAction``: run with ``shortcuts.setting_handler``, roll back
    with ``shortcuts.rollback_settings``) and the notes to its plan. hyprland.conf is not touched (D8)."""
    if mode == "keep":
        return [], []
    arcon = arcon_theme()
    notes: list[str] = []
    if ctx.runner.which("gsettings") is None:
        notes.append("gsettings not found: GTK dark mode on Hyprland cannot be set (install glib2 / libglib2.0-bin)")
    actions = [a for a in (gsettings_step(ctx, "color-scheme", arcon.color_scheme_for(mode)),
                           gsettings_step(ctx, "gtk-theme", arcon.gtk_for(mode, adw_available=adw_available)))
               if a is not None]
    notes.append(qt_note("hyprland"))
    return list(actions), notes


def qt_note(desktop: str) -> str:
    if desktop == "kde":
        return "Qt apps: native on Plasma (Breeze); GTK apps follow Plasma through kde-gtk-config"
    if desktop == "xfce":
        return ("Qt apps: Qt uses its gtk3 platform theme on XFCE by itself and follows the GTK theme (on Debian / "
                "Ubuntu it is the qt6-gtk-platformtheme package) — no Kvantum / qt5ct installed")
    return (f"Qt apps: add `env = {QT_ENV.replace('=', ',')}` to your own Hyprland config so Qt follows the GTK "
            "theme — FAI_LinOP does not edit hyprland.conf (D8) and installs no Qt theme engine")


def adw_status(ctx: Context, pm: Any) -> tuple[bool, list[Action], list[str]]:
    """(adw-gtk3 usable, package actions, notes): installs the ArCoN GTK theme when the distro packages it (D35:
    native package first); otherwise GTK's built-in Adwaita is used and the summary says so."""
    resolution = pm.resolve([ADW_PACKAGE])[0]
    if resolution.method not in ("repo", "aur", "copr", "ppa"):
        return False, [], [f"adw-gtk3 theme not packaged here ({resolution.reason or resolution.method}): "
                           "GTK's built-in Adwaita is used instead (D35, reported)"]
    plan = pm.plan_install([ADW_PACKAGE])
    report = plan.report
    if report.unavailable or report.unknown or report.needs_repo or report.flatpak:
        return False, [], [*plan.notes, "GTK's built-in Adwaita is used instead of adw-gtk3 (D35, reported)"]
    return True, list(plan.actions), list(plan.notes)
