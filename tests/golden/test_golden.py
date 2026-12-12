"""D8 / D18 acceptance (CFG-004, CFG-012, CFG-013): repo dotfile vs deployed rendering differs ONLY by D18.

Golden files in this folder were built from configs/ with plain text tools (sed / head / tail / cp + hand edits),
never by the code under test: hyprlock.no-axshell.conf is the v3.1.0 golden (re-verified with diff),
hyprland.*.conf = lines 1-18 + block + lines 24-end. gno.*.conf were rebuilt on 2026-12-11 (v4.1.1, owner-approved
gno.conf content change) by copying configs/gno.conf and editing only the D18 lines by hand:
gno.blackarch.conf = wallpaper keys solid black + USER_PLACEHOLDER -> arcontest (BlackArch selected);
gno.none.conf = gno.blackarch.conf without the blackArch folder section and without 'blackArch' in folder-children;
gno.file.conf = USER_PLACEHOLDER -> arcontest, blackArch left out; gno.kept.conf = gno.file.conf without the five
wallpaper key lines (the user's own picture is kept). On 2026-12-12 (v4.2.0, K-3) the owner changed gno.conf
monospace-font-name to 'JetBrains Mono 11'; the four gno.*.conf got the same one-line edit with sed.
On 2026-12-12 (v4.2.0, K-6) the owner added the 'system' app folder (general apps moved out of blackArch, Ubuntu
system apps, categories sweep, excluded-apps): the four gno.*.conf got the same hand edits ('system' at the end of
folder-children, the shorter blackArch apps line in gno.blackarch.conf) and the section appended with tail.
configs.sha256 locks every file of configs/ (gno.conf changed by the owner on 2026-12-11 and 2026-12-12,
terminator/config on 2026-12-12 (K-3), the rest unchanged since v3.1.0).
"""

from __future__ import annotations

import difflib
import hashlib
from pathlib import Path

import pytest

from fai_linop.desktop.gnome import gvariant_strings, parse_keyfile
from fai_linop.detect.monitor import Edid, Monitor
from fai_linop.dotfiles.substitute import (
    LINOP_SOURCE,
    MONITOR_BEGIN,
    MONITOR_END,
    RULES,
    Inputs,
    SubstitutionError,
    Wallpaper,
    check,
    monitor_block,
    render,
)

REPO = Path(__file__).resolve().parents[2]
CONFIGS = REPO / "configs"
GOLDEN = Path(__file__).resolve().parent
USER = "arcontest"  # test user kept on purpose (D29)
HOME = Path("/home/arcontest")

LAYOUT = [
    {"vendor": "SAM", "product": 0x7255, "serial": "H1AK500000", "x": 0, "y": 0, "scale": 1.0, "primary": True},
    {"vendor": "BOE", "product": 0x0BCA, "serial": "", "x": 1920, "y": -260, "scale": 1.25},
    {"vendor": "DEL", "product": 0x4321, "serial": "", "name": "Dell U2720Q"},
]
# detected now: the connector names are whatever the driver reports today (D13 matches identity, not these)
DETECTED = [Monitor("HDMI-A-1", Edid("SAM", 0x7255, 0, "H1AK500000")), Monitor("eDP-2", Edid("BOE", 0x0BCA, 0))]


def src(rel: str) -> bytes:
    return (CONFIGS / rel).read_bytes()


def golden(name: str) -> bytes:
    return (GOLDEN / name).read_bytes()


def changed_lines(a: bytes, b: bytes) -> tuple[list[str], list[str]]:
    """Line-by-line diff: (removed, added) lines."""
    removed, added = [], []
    for line in difflib.ndiff(a.decode().splitlines(True), b.decode().splitlines(True)):
        if line.startswith("- "):
            removed.append(line[2:])
        elif line.startswith("+ "):
            added.append(line[2:])
    return removed, added


def changed_numbers(a: bytes, b: bytes) -> set[int]:
    la, lb = a.decode().splitlines(True), b.decode().splitlines(True)
    assert len(la) == len(lb)
    return {i for i, (x, y) in enumerate(zip(la, lb), 1) if x != y}


# ------------------------------------------------------------------ configs/ lock (D8)
def test_configs_are_byte_identical_to_the_lock():
    lock = {}
    for line in (GOLDEN / "configs.sha256").read_text().splitlines():
        digest, rel = line.split(maxsplit=1)
        lock[rel] = digest
    files = {str(p.relative_to(REPO)) for p in CONFIGS.rglob("*") if p.is_file()}
    assert files == set(lock), "a file was added to or removed from configs/"
    for rel, digest in lock.items():
        assert hashlib.sha256((REPO / rel).read_bytes()).hexdigest() == digest, f"{rel} changed (D8)"


def test_substitution_table_is_closed():
    assert set(RULES) == {"gno", "hyprland", "hyprlock", "verbatim"}
    with pytest.raises(SubstitutionError, match="D18 allows only"):
        render("sed", b"x", Inputs(USER, HOME))


# ------------------------------------------------------------------ gno.conf (D18 #1)
def test_gno_default_wallpaper_is_solid_black():
    out = render("gno", src("gno.conf"), Inputs(USER, HOME))
    assert out == golden("gno.none.conf")
    assert check("gno", src("gno.conf"), out, USER) == []
    full = render("gno", src("gno.conf"), Inputs(USER, HOME, blackarch=True))
    assert full == golden("gno.blackarch.conf")
    assert check("gno", src("gno.conf"), full, inputs=Inputs(USER, HOME, blackarch=True)) == []
    assert changed_numbers(src("gno.conf"), full) == {2, 3, 4, 5, 35, 36}  # 3 + 2 wallpaper keys, 1 placeholder
    text = out.decode()
    assert "picture-uri=''\n" in text and "picture-uri-dark=''\n" in text and text.count("picture-options='none'") == 2
    assert "primary-color='#000000000000'" in text and "USER_PLACEHOLDER" not in text


def test_gno_wallpaper_file_from_the_profile():
    inputs = Inputs(USER, HOME, Wallpaper("file", "~/Pictures/wallp/default.jpg", "zoom"))
    out = render("gno", src("gno.conf"), inputs)
    assert out == golden("gno.file.conf")
    assert check("gno", src("gno.conf"), out, USER) == []


def test_gno_owner_values_survive():
    text = render("gno", src("gno.conf"), Inputs(USER, HOME)).decode()
    for value in ("color-scheme='prefer-dark'", "gtk-theme='adw-gtk3-dark'", "font-name='Adwaita Sans 11'",
                  "monospace-font-name='JetBrains Mono 11'", "binding='<Alt>Return'"):
        assert value in text


def test_gno_distro_theme_changes_only_the_two_theme_keys():
    out = render("gno", src("gno.conf"), Inputs(USER, HOME, distro_theme="Yaru-blue-dark"))
    assert changed_numbers(golden("gno.none.conf"), out) == {22, 23}
    assert check("gno", src("gno.conf"), out, USER, "Yaru-blue-dark") == []
    assert check("gno", src("gno.conf"), out, USER)  # without the theme input the same bytes violate D8
    with pytest.raises(SubstitutionError):
        render("gno", src("gno.conf"), Inputs(USER, HOME, distro_theme="x'; rm"))


def test_gno_gtk_theme_fallback_changes_only_the_gtk_theme_line():
    """D18 #1 (owner 2026-11-30, v4.0.1): adw-gtk3 not installable here -> gtk-theme='Adwaita-dark', nothing else."""
    out = render("gno", src("gno.conf"), Inputs(USER, HOME, gtk_theme="Adwaita-dark"))
    none = golden("gno.none.conf").decode().replace("gtk-theme='adw-gtk3-dark'\n", "gtk-theme='Adwaita-dark'\n")
    assert out == none.encode()  # = the solid-black golden with line 22 only
    assert changed_numbers(golden("gno.none.conf"), out) == {22}
    assert check("gno", src("gno.conf"), out, USER, gtk_theme="Adwaita-dark") == []
    assert check("gno", src("gno.conf"), out, USER)  # without the fallback input the same bytes violate D8
    assert check("gno", src("gno.conf"), out, USER, gtk_theme="Adwaita")  # only the given name is allowed
    other = out.decode().replace("icon-theme='Adwaita'", "icon-theme='Adwaita-dark'").encode()
    assert check("gno", src("gno.conf"), other, USER, gtk_theme="Adwaita-dark")  # icon-theme stays untouched
    both = render("gno", src("gno.conf"), Inputs(USER, HOME, distro_theme="Yaru-dark", gtk_theme="Adwaita-dark"))
    assert "gtk-theme='Yaru-dark'\n" in both.decode()  # Ubuntu's Yaru wins over the fallback
    with pytest.raises(SubstitutionError):
        render("gno", src("gno.conf"), Inputs(USER, HOME, gtk_theme="x'; rm"))


def test_gno_check_rejects_anything_else():
    out = render("gno", src("gno.conf"), Inputs(USER, HOME)).decode()
    bad = out.replace("gtk-theme='adw-gtk3-dark'", "gtk-theme='Adwaita'").encode()
    assert any("gtk-theme" in p for p in check("gno", src("gno.conf"), bad, USER))
    dropped = out.replace("picture-uri-dark=''\n", "").encode()
    assert check("gno", src("gno.conf"), dropped, USER)
    other_line = out.replace("show-banners=false\n", "").encode()
    assert check("gno", src("gno.conf"), other_line, USER)  # only the D18 lines may be left out


# ------------------------------------------------------------------ gno.conf D18 #1 additions (owner 2026-12-11)
D18_GNO_KEYS = ("picture-uri=", "picture-uri-dark=", "picture-options=", "# Script buradaki", "folder-children=")


def test_gno_diff_is_only_the_d18_list():
    """repo gno.conf vs every rendering: removed / added lines are D18 lines only (two new items included)."""
    renders = {
        "none": Inputs(USER, HOME),
        "blackarch": Inputs(USER, HOME, blackarch=True),
        "chrome": Inputs(USER, HOME, chrome_desktop="com.google.Chrome.desktop"),
        "kept": Inputs(USER, HOME, Wallpaper("keep")),
        "file": Inputs(USER, HOME, Wallpaper("file", "~/Pictures/wallp/default.jpg")),
    }
    blackarch_section = golden("gno.blackarch.conf").decode().split("[org/gnome/desktop/app-folders/folders/blackArch]")
    blackarch_lines = {"[org/gnome/desktop/app-folders/folders/blackArch]\n",
                       *blackarch_section[1].split("[org/gnome/desktop/app-folders/folders/devtools]")[0]
                       .splitlines(True)}
    for name, inputs in renders.items():
        out = render("gno", src("gno.conf"), inputs)
        assert check("gno", src("gno.conf"), out, inputs=inputs) == [], name
        removed, added = changed_lines(src("gno.conf"), out)
        for line in removed + added:
            assert (line.startswith(D18_GNO_KEYS) or line in blackarch_lines
                    or (name == "chrome" and line.startswith("favorite-apps="))), (name, line)


def test_gno_blackarch_folder_only_when_selected():
    off = render("gno", src("gno.conf"), Inputs(USER, HOME)).decode()
    assert "blackArch" not in off and "BlackArch" not in off
    assert "folder-children=['devtools', 'social', 'office', 'media', 'util', 'remote', 'system']\n" in off
    on = render("gno", src("gno.conf"), Inputs(USER, HOME, blackarch=True))
    assert on == golden("gno.blackarch.conf")
    assert "folder-children=['blackArch','devtools'," in on.decode()
    # the check follows the input: the full folder is a violation when BlackArch is off, and the other way round
    assert check("gno", src("gno.conf"), on, USER)
    assert check("gno", src("gno.conf"), off.encode(), inputs=Inputs(USER, HOME, blackarch=True))


def test_gno_chrome_flatpak_favourite():
    inputs = Inputs(USER, HOME, chrome_desktop="com.google.Chrome.desktop")
    out = render("gno", src("gno.conf"), inputs)
    assert changed_numbers(golden("gno.none.conf"), out) == {92}
    line = out.decode().splitlines()[91]
    assert line == ("favorite-apps=['org.gnome.Nautilus.desktop', 'terminator.desktop', 'com.google.Chrome.desktop', "
                    "'org.telegram.desktop.desktop', 'com.anthropic.Claude.desktop']")
    assert check("gno", src("gno.conf"), out, inputs=inputs) == []
    assert check("gno", src("gno.conf"), out, USER)  # without the Chrome input the same bytes violate D8
    with pytest.raises(SubstitutionError):
        render("gno", src("gno.conf"), Inputs(USER, HOME, chrome_desktop="x'; rm"))


def test_gno_users_wallpaper_is_kept():
    inputs = Inputs(USER, HOME, Wallpaper("keep"))
    out = render("gno", src("gno.conf"), inputs)
    assert out == golden("gno.kept.conf")
    assert "picture-" not in out.decode()  # dconf load leaves the user's picture alone
    assert check("gno", src("gno.conf"), out, inputs=inputs) == []
    assert check("gno", src("gno.conf"), out, USER)  # without the keep input the missing keys violate D8
    assert check("gno", src("gno.conf"), golden("gno.none.conf"), inputs=inputs)  # kept means NOT written


def test_gno_conf_owner_cleanup():
    """Owner-approved content changes (2026-12-11): removed lines stay removed, D28 removals out of the folders."""
    text = src("gno.conf").decode()
    assert "last-selected-power-profile" not in text
    for app in ("x11vnc", "stacer", "stirling", "pinokio", "flameshot", "switcheroo"):
        assert app not in text.casefold(), app
    assert "sources=[('xkb', 'us')]" in text and "lv3:ralt_switch" in text


# ------------------------------------------------------------------ System app folder (owner 2026-12-12, v4.2.0, K-6)
FOLDER = "org/gnome/desktop/app-folders/folders/"
SYSTEM = FOLDER + "system"
GNO_GOLDENS = ("gno.none.conf", "gno.file.conf", "gno.kept.conf", "gno.blackarch.conf")


def folders_of(data: bytes) -> dict[str, dict[str, list[str]]]:
    """folder name -> {key: string items} of every app folder in a gno.conf rendering."""
    return {s[len(FOLDER):]: {k: gvariant_strings(v) for k, v in keys.items()}
            for s, keys in parse_keyfile(data.decode()).items() if s.startswith(FOLDER)}


def test_system_folder_is_in_every_rendering_blackarch_only_when_selected():
    for name in GNO_GOLDENS:
        data = golden(name)
        folders = folders_of(data)
        assert "system" in folders and ("blackArch" in folders) == (name == "gno.blackarch.conf"), name
        children = gvariant_strings(parse_keyfile(data.decode())["org/gnome/desktop/app-folders"]["folder-children"])
        assert children[-1] == "system" and set(children) == set(folders), name  # 'blackArch' removal keeps 'system'
    system = parse_keyfile(src("gno.conf").decode())[SYSTEM]
    assert system["name"] == "'System'" and system["translate"] == "false"
    assert gvariant_strings(system["categories"]) == ["Utility", "System", "Settings", "Documentation"]


def test_no_app_is_in_two_folders():
    """Every desktop id sits in one folder's apps. Known exception (pre-existing, owner's content): the remote
    tools AnyDesk / RustDesk / Remmina / TigerVNC are in both blackArch and Remote Access (BlackArch is Arch-only)."""
    folders = folders_of(src("gno.conf"))
    known = {("blackArch", "remote"): {"anydesk.desktop", "rustdesk.desktop", "org.remmina.Remmina.desktop",
                                       "vncviewer.desktop"}}
    names = sorted(folders)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            shared = set(folders[a]["apps"]) & set(folders[b]["apps"])
            assert shared == known.get((a, b), known.get((b, a), set())), (a, b, shared)
    for folder in folders.values():
        assert len(folder["apps"]) == len(set(folder["apps"]))


def test_system_folder_excludes_every_app_of_the_other_folders():
    """GNOME's category sweep (categories=) never pulls an app of another folder into System: adding an app to a
    folder without adding it to system's excluded-apps fails here."""
    folders = folders_of(src("gno.conf"))
    excluded = set(folders["system"]["excluded-apps"])
    assert not excluded & set(folders["system"]["apps"])
    for name, folder in folders.items():
        if name != "system":
            assert not set(folder["apps"]) - excluded, (name, set(folder["apps"]) - excluded)
    main_grid = {"org.gnome.Settings.desktop", "org.gnome.Nautilus.desktop", "terminator.desktop",
                 "org.gnome.Ptyxis.desktop", "Alacritty.desktop"}
    assert main_grid <= excluded


def test_general_apps_left_the_blackarch_folder():
    folders = folders_of(src("gno.conf"))
    blackarch, system = set(folders["blackArch"]["apps"]), set(folders["system"]["apps"])
    assert len(folders["blackArch"]["apps"]) == 77
    for app in ("org.gnome.Logs.desktop", "org.gnome.Yelp.desktop", "org.gnome.Characters.desktop", "firefox.desktop",
                "org.gnome.clocks.desktop", "org.gnome.baobab.desktop", "nvidia-settings.desktop", "info.desktop"):
        assert app in system and app not in blackarch, app
    assert "nvim.desktop" in folders["devtools"]["apps"] and "nvim.desktop" not in system | blackarch


def test_gno_wallpaper_path_must_be_a_safe_dconf_string():
    for bad in (Wallpaper("file", "relative.jpg"), Wallpaper("file", "")):
        with pytest.raises(SubstitutionError):
            render("gno", src("gno.conf"), Inputs(USER, HOME, bad))
    quoted = render("gno", src("gno.conf"), Inputs(USER, HOME, Wallpaper("file", "/w/it's my.jpg"))).decode()
    assert "picture-uri='file:///w/it%27s%20my.jpg'" in quoted  # percent-encoded: a valid dconf string


# ------------------------------------------------------------------ hyprland.conf (D18 #2)
def test_hyprland_only_the_monitor_block_changes():
    block = monitor_block(LAYOUT, DETECTED)
    out = render("hyprland", src("hypr/hyprland.conf"), Inputs(USER, HOME, monitor_block=block))
    assert out == golden("hyprland.layout.conf")
    assert check("hyprland", src("hypr/hyprland.conf"), out) == []
    removed, added = changed_lines(src("hypr/hyprland.conf"), out)
    assert all(line.lstrip("#").lstrip().startswith("monitor=") for line in removed) and len(removed) == 5
    assert added[0].rstrip() == MONITOR_BEGIN and added[-1].rstrip() == MONITOR_END
    assert "eDP-2" in out.decode() and "1920x-260" in out.decode()


def test_hyprland_without_layout_gets_the_catch_all_block():
    out = render("hyprland", src("hypr/hyprland.conf"), Inputs(USER, HOME, monitor_block=monitor_block([], [])))
    assert out == golden("hyprland.no-layout.conf")
    assert check("hyprland", src("hypr/hyprland.conf"), out) == []


def test_hyprland_block_is_regenerated_in_place_idempotently():
    inputs = Inputs(USER, HOME, monitor_block=monitor_block(LAYOUT, DETECTED))
    once = render("hyprland", src("hypr/hyprland.conf"), inputs)
    assert render("hyprland", once, inputs) == once
    other = Inputs(USER, HOME, monitor_block=monitor_block([], []))
    assert render("hyprland", once, other) == golden("hyprland.no-layout.conf")


def test_hyprland_check_rejects_other_changes():
    out = render("hyprland", src("hypr/hyprland.conf"), Inputs(USER, HOME, monitor_block=monitor_block([], [])))
    text = out.decode()
    assert check("hyprland", src("hypr/hyprland.conf"), text.replace("$mainMod = ALT", "$mainMod = SUPER").encode())
    assert check("hyprland", src("hypr/hyprland.conf"), (text + "monitor=DP-9,preferred,auto,1\n").encode())
    assert check("hyprland", src("hypr/hyprland.conf"), (text + MONITOR_BEGIN + "\n" + MONITOR_END + "\n").encode())


def test_monitor_block_matches_identity_not_connector():
    swapped = [Monitor("eDP-1", Edid("BOE", 0x0BCA, 0)), Monitor("DP-3", Edid("SAM", 0x7255, 0, "H1AK500000"))]
    block = monitor_block(LAYOUT, swapped)
    assert "monitor=DP-3,preferred,0x0,1" in block and "monitor=eDP-1,preferred,1920x-260,1.25" in block
    disabled = monitor_block([{**LAYOUT[1], "enabled": False, "transform": 1}], DETECTED)
    assert "monitor=eDP-2,disable" in disabled
    rotated = monitor_block([{**LAYOUT[1], "transform": 1}], DETECTED)
    assert "monitor=eDP-2,preferred,1920x-260,1.25,transform,1" in rotated


# ------------------------------------------------------------------ hyprlock.conf (D18 #3)
def test_hyprlock_without_axshell_uses_linop_colors():
    out = render("hyprlock", src("hypr/hyprlock.conf"), Inputs(USER, HOME, axshell=False))
    assert out == golden("hyprlock.no-axshell.conf")
    assert check("hyprlock", src("hypr/hyprlock.conf"), out) == []
    assert changed_numbers(src("hypr/hyprlock.conf"), out) == {1}
    assert out.decode().splitlines()[0] == LINOP_SOURCE


def test_hyprlock_with_axshell_is_byte_identical():
    out = render("hyprlock", src("hypr/hyprlock.conf"), Inputs(USER, HOME, axshell=True))
    assert out == src("hypr/hyprlock.conf")


# ------------------------------------------------------------------ verbatim files
@pytest.mark.parametrize("rel", ["terminator/config", "hypr/hypridle.conf", "hypr/linop-colors.conf"])
def test_verbatim_files_are_byte_identical(rel):
    out = render("verbatim", src(rel), Inputs(USER, HOME))
    assert out == src(rel) and check("verbatim", src(rel), out) == []
    assert check("verbatim", src(rel), out + b"\n") == ["verbatim file differs from the repo"]


def test_line_endings_are_kept():
    crlf = src("gno.conf").replace(b"\n", b"\r\n")
    out = render("gno", crlf, Inputs(USER, HOME))
    assert b"\n" not in out.replace(b"\r\n", b"") and check("gno", crlf, out, USER) == []
    full = render("gno", crlf, Inputs(USER, HOME, blackarch=True))  # nothing left out: every line ending kept
    assert full.count(b"\r\n") == crlf.count(b"\r\n")
    hypr = src("hypr/hyprland.conf").replace(b"\n", b"\r\n")
    out = render("hyprland", hypr, Inputs(USER, HOME, monitor_block=monitor_block([], [])))
    assert b"\n" not in out.replace(b"\r\n", b"") and check("hyprland", hypr, out) == []
