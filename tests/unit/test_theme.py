"""ArCoN themes carried over (DSK-031): values read from gno.conf, GTK name choice with the D35 fallback,
Hyprland GTK + Qt dark mode (library for M6a), Qt notes, catalog."""

from __future__ import annotations

from fai_linop.core.runner import Result
from fai_linop.desktop import theme
from m5kit import context, runner_for


def test_arcon_theme_comes_from_gno_conf():
    arcon = theme.arcon_theme()
    assert arcon.gtk_theme == "adw-gtk3-dark" and arcon.color_scheme == "prefer-dark"
    assert (arcon.icon_theme, arcon.cursor_theme, arcon.cursor_size) == ("Adwaita", "default", 24)
    assert (arcon.font, arcon.monospace_font) == ("Adwaita Sans 11", "JetBrains Mono 11")


def test_missing_keys_keep_defaults(tmp_path):
    conf = tmp_path / "gno.conf"
    conf.write_text("[org/gnome/desktop/interface]\ngtk-theme='Custom-dark'\ncursor-size=abc\n")
    arcon = theme.arcon_theme(conf)
    assert arcon.gtk_theme == "Custom-dark" and arcon.cursor_size == 24 and arcon.icon_theme == "Adwaita"


def test_gnome_habits_come_from_gno_conf():
    """D40: the window, mouse, night light, rendering, NumLock and Files values are read, never hard-coded."""
    arcon = theme.arcon_theme()
    assert arcon.buttons == (("appmenu",), ("close",)) and arcon.titlebar_right_click == "minimize"
    assert arcon.modifier == "Alt" and arcon.resize_with_right_button
    assert (arcon.night_light, arcon.night_light_temperature) == (True, 3700)  # "uint32 3700"
    assert (arcon.font_antialiasing, arcon.font_hinting) == ("grayscale", "slight")
    assert (arcon.animations, arcon.hot_corners, arcon.numlock) == (False, False, True)
    assert (arcon.files_view, arcon.files_thumbnails, arcon.files_item_counts) == ("icon-view", "always", "always")
    assert arcon.files_recursive_search == "always" and arcon.files_create_link is False


def test_gnome_habits_follow_a_changed_file(tmp_path):
    conf = tmp_path / "gno.conf"
    conf.write_text("[org/gnome/desktop/wm/preferences]\nbutton-layout='close,minimize:maximize'\n"
                    "mouse-button-modifier='<Super>'\n[org/gnome/settings-daemon/plugins/color]\n"
                    "night-light-enabled=false\nnight-light-temperature=uint32 4100\n"
                    "[org/gnome/desktop/interface]\nenable-animations=true\n")
    arcon = theme.arcon_theme(conf)
    assert arcon.buttons == (("close", "minimize"), ("maximize",)) and arcon.modifier == "Super"
    assert (arcon.night_light, arcon.night_light_temperature, arcon.animations) == (False, 4100, True)
    assert arcon.numlock and arcon.titlebar_right_click == "minimize"  # missing keys keep the documented defaults


def test_gtk_names_and_color_scheme():
    arcon = theme.arcon_theme()
    assert arcon.gtk_for("dark", adw_available=True) == "adw-gtk3-dark"
    assert arcon.gtk_for("light", adw_available=True) == "adw-gtk3"
    assert arcon.gtk_for("dark", adw_available=False) == "Adwaita-dark"
    assert arcon.gtk_for("light", adw_available=False) == "Adwaita"
    assert arcon.color_scheme_for("dark") == "prefer-dark" and arcon.color_scheme_for("light") == "default"


def test_fonts_for_kde():
    assert theme.split_font("JetBrains Mono 11") == ("JetBrains Mono", 11)
    assert theme.split_font("Noto Sans") == ("Noto Sans", 11)
    assert theme.qt_font("Adwaita Sans 12") == "Adwaita Sans,12,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"


def gs_runner(family="arch", scheme="default", gtk="Adwaita", gsettings=True):
    runner = runner_for(family, programs={"gsettings": "/usr/bin/gsettings" if gsettings else ""})
    values = {"color-scheme": scheme, "gtk-theme": gtk}
    runner.on(["gsettings", "get"], prefix=True, respond=lambda argv: Result(argv, 0, f"'{values[argv[-1]]}'\n"))
    return runner


def test_hyprland_dark_plan_sets_gtk_keys_and_reports_qt(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path, runner=gs_runner())
    actions, notes = theme.hyprland_dark_plan(ctx, "dark", adw_available=True)
    assert [a.argv for a in actions] == [
        ("gsettings", "set", "org.gnome.desktop.interface", "color-scheme", "prefer-dark"),
        ("gsettings", "set", "org.gnome.desktop.interface", "gtk-theme", "adw-gtk3-dark"),
    ]
    assert actions[0].restore == ("gsettings", "set", "org.gnome.desktop.interface", "color-scheme", "default")
    assert actions[1].check == ("gsettings", "get", "org.gnome.desktop.interface", "gtk-theme")
    assert actions[1].expect == "'adw-gtk3-dark'"
    assert any("QT_QPA_PLATFORMTHEME,gtk3" in n and "D8" in n for n in notes)


def test_hyprland_dark_plan_is_idempotent_and_keep_does_nothing(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path, runner=gs_runner(scheme="prefer-dark", gtk="adw-gtk3-dark"))
    actions, _ = theme.hyprland_dark_plan(ctx, "dark", adw_available=True)
    assert actions == []
    assert theme.hyprland_dark_plan(ctx, "keep", adw_available=True) == ([], [])


def test_hyprland_without_gsettings_is_reported(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path, runner=gs_runner(gsettings=False))
    actions, notes = theme.hyprland_dark_plan(ctx, "dark", adw_available=False)
    assert actions == [] and any("gsettings not found" in n for n in notes)


def test_adw_status_per_family(make_ctx, tmp_path):
    from fai_linop.fonts.manager import package_manager

    ctx = context(make_ctx, tmp_path, family="arch")
    ok, actions, _ = theme.adw_status(ctx, package_manager(ctx))
    assert ok and [a.kind for a in actions] == ["package"]
    ctx = context(make_ctx, tmp_path, family="debian")
    ok, actions, notes = theme.adw_status(ctx, package_manager(ctx))
    assert not ok and actions == [] and "built-in Adwaita" in notes[0]


def test_qt_notes_never_install_a_theme_engine():
    assert "native" in theme.qt_note("kde")
    assert "gtk3 platform theme" in theme.qt_note("xfce") and "no Kvantum" in theme.qt_note("xfce")
    assert "does not edit hyprland.conf" in theme.qt_note("hyprland")


def test_catalog_lists_the_selectable_arcon_themes():
    rows = theme.catalog()
    kinds = {r.kind for r in rows}
    assert {"gtk", "colour scheme", "hyprland colours", "wallpaper", "kitty", "alacritty"} <= kinds
    assert any(r.name == "adw-gtk3-dark" for r in rows)
    assert any(r.kind == "alacritty" and r.name == "dracula" for r in rows)


# ------------------------------------------------------------------ installed check of gno.conf's themes (v4.0.1)
def test_builtin_dark_gtk_theme_is_the_gno_conf_fallback():
    assert theme.BUILTIN_GTK_DARK == "Adwaita-dark"  # compiled into GTK3: present on every distribution
    assert theme.arcon_theme().gtk_for("dark", adw_available=False) == theme.BUILTIN_GTK_DARK


def test_gtk_icon_and_cursor_themes_are_found_in_every_theme_folder(tmp_path):
    """The folder check behind the gtk-theme fallback also covers icon-theme / cursor-theme (report only)."""
    from fai_linop.require.resolver import RequirementTable, SystemProbe

    table = RequirementTable.load()
    gtk, icons, cursor = (table.get(r) for r in ("gno.gtk-theme.adw-gtk3-dark", "gno.icon-theme.adwaita",
                                                 "gno.cursor.default"))
    assert (gtk.name, icons.name, cursor.name) == ("adw-gtk3-dark", "Adwaita", "default")  # = gno.conf's values
    for req, sub in ((gtk, "themes"), (icons, "icons"), (cursor, "icons")):
        for n, where in enumerate((f"root/usr/share/{sub}", f"home/.{sub}", f"home/.local/share/{sub}")):
            case = tmp_path / f"{req.id}-{n}"
            probe = SystemProbe(None, home=case / "home", root=case / "root")
            assert not probe(req)
            (case / where / req.name).mkdir(parents=True)
            assert probe(req), (req.id, where)
