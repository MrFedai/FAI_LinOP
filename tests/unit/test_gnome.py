"""GNOME adapter (CFG-014…CFG-032, DSK-001, DSK-002, DSK-024): gno.conf through dconf with D18 only, backup, verify,
rollback, clipboard extension (owner Q2), D35 reports. Fake dconf / gsettings behind the CommandRunner only."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from fai_linop.core.flow import reviews
from fai_linop.core.runner import Result
from fai_linop.desktop import wallpaper
from fai_linop.desktop.gnome import (
    CLIPBOARD_UUID,
    GnomeModule,
    dconf_diff,
    short_section,
    value_change,
    gvariant_list,
    gvariant_strings,
    normalize,
    parse_keyfile,
    render_keyfile,
)
from fai_linop.dotfiles import deploy as dot_deploy
from fai_linop.dotfiles.substitute import check
from m5kit import context, runner_for
from test_display import facts

REPO_GNO = dot_deploy.REPO_ROOT / "configs/gno.conf"
PROGRAMS = {"dconf": "/usr/bin/dconf", "gsettings": "/usr/bin/gsettings",
            "gnome-extensions": "/usr/bin/gnome-extensions", "yay": "/usr/bin/yay"}


# what every used GNOME session has: an empty database is refused (v4.5.0, V7)
USED = "[org/gnome/shell]\nwelcome-dialog-last-shown-version='49.0'\n"


class Dconf:
    """Fake dconf database + gsettings / gnome-extensions of a GNOME session."""

    def __init__(self, text: str = USED, *, enabled=(), shell_knows=True, accent="blue"):
        self.db = parse_keyfile(text)
        self.accent = accent
        self.enabled = list(enabled)
        self.shell_knows = shell_knows  # False = extension installed in this run, Shell learns it at next login
        self.log: list[tuple[str, ...]] = []
        self.loads: list[str] = []
        self.envs: list[dict | None] = []

    def attach(self, runner):
        original = runner._execute

        def execute(argv, *, timeout, input, env, cwd):  # noqa: A002
            bare = argv[2:] if argv[:2] == ("sudo", "--") else argv
            self.envs.append(env)
            if bare[0] in ("dconf", "gsettings", "gnome-extensions"):
                self.log.append(tuple(bare))
                return self.handle(tuple(bare), input)
            return original(argv, timeout=timeout, input=input, env=env, cwd=cwd)

        runner._execute = execute
        return runner

    def handle(self, argv, data):
        if argv == ("dconf", "dump", "/"):
            return Result(argv, 0, render_keyfile(self.db))
        if argv[:2] == ("dconf", "read"):  # unset key: empty output (the distribution default)
            section, _, key = argv[2].strip("/").rpartition("/")
            value = self.db.get(section, {}).get(key)
            return Result(argv, 0, f"{value}\n" if value is not None else "")
        if argv[:3] == ("dconf", "reset", "-f"):
            root = argv[3].strip("/")
            for section in [s for s in self.db if s == root or s.startswith(root + "/")]:
                del self.db[section]
            return Result(argv, 0)
        if argv[:2] == ("dconf", "reset"):
            section, _, key = argv[2].strip("/").rpartition("/")
            self.db.get(section, {}).pop(key, None)
            return Result(argv, 0)
        if argv == ("dconf", "load", "/"):
            self.loads.append(data)
            for section, keys in parse_keyfile(data).items():
                self.db.setdefault(section, {}).update(keys)
            return Result(argv, 0)
        if argv[:2] == ("gsettings", "get") and argv[-1] == "accent-color":
            return Result(argv, 0, f"'{self.accent}'\n")
        if argv[:2] == ("gsettings", "get"):
            return Result(argv, 0, gvariant_list(self.enabled) if self.enabled else "@as []")
        if argv[:2] == ("gsettings", "set"):
            self.enabled = gvariant_strings(argv[4])
            return Result(argv, 0)
        if argv[:2] == ("gnome-extensions", "enable"):
            if not self.shell_knows:
                return Result(argv, 2, "", f"Extension “{argv[2]}” does not exist")
            self.enabled.append(argv[2])
            return Result(argv, 0)
        raise AssertionError(argv)


def gnome_ctx(make_ctx, tmp_path, *, dconf=None, family="arch", profile="", dry_run=False, installed=(),
              programs=None, desktop="gnome", dbus=True):
    dconf = dconf or Dconf()
    runner = dconf.attach(runner_for(family, installed=installed, programs={**PROGRAMS, **(programs or {})}))
    ctx = context(make_ctx, tmp_path, family=family, runner=runner, profile=profile, dry_run=dry_run)
    ctx.facts["system"] = facts(desktop, dbus=dbus, family=family)
    return ctx, dconf


def module_for(tmp_path) -> GnomeModule:
    module = GnomeModule()
    module.root = tmp_path / "sysroot"  # never probe this machine's /usr/share
    module.theme_roots = (tmp_path / "sysroot/themes", tmp_path / "sysroot/icons")
    return module


def run(module, ctx, answers=None):
    answers = module.default_answers(ctx) if answers is None else answers
    assert not [p for p in module.validate(ctx, answers) if p.blocking], module.validate(ctx, answers)
    plan = module.plan(ctx, answers)
    for review in reviews(plan):
        review.texts()  # as the flow does: an AUR build runs only with the PKGBUILD shown here (V9)
    return plan, module.apply(ctx, plan), module.verify(ctx, plan)


# ------------------------------------------------------------------ helpers
def test_keyfile_helpers():
    data = parse_keyfile("# c\n[a/b]\nx=1\n\n[c]\ny='q r'\n")
    assert data == {"a/b": {"x": "1"}, "c": {"y": "'q r'"}}
    assert normalize("['blackArch','devtools', 'x y']") == normalize("['blackArch', 'devtools', 'x y']")
    assert normalize("'a b'") != normalize("'ab'")
    assert gvariant_strings("['a', 'b']") == ["a", "b"] and gvariant_strings("@as []") == []
    assert gvariant_strings("nonsense") == [] and gvariant_list(["it's"]) == "['it\\'s']"
    current = {"s": {"k": "1"}, "org/gnome/desktop/app-folders/folders/x": {"a": "1"}}
    diff = dconf_diff({"s": {"k": "1", "n": "2"}}, current)
    assert [c[:2] for c in diff.changed] == [("s", "n")] and len(diff.removed_folders) == 1 and diff.total == 2


def test_dconf_summary_is_one_line_per_key():
    """Owner 2026-12-11: a list shows only what it gains / loses, a scalar old → new, a count when too wide."""
    folder = "org/gnome/desktop/app-folders/folders/devtools"
    current = {folder: {"apps": "['code.desktop', 'pinokio.desktop']", "name": "'Dev'"},
               "org/gnome/desktop/app-folders/folders/old": {"apps": "['x.desktop']"}}
    wanted = {folder: {"apps": "['code.desktop', 'com.visualstudio.code.desktop', 'org.localsend.localsend_app.desktop']",
                       "name": "'Devtools'"},
              "org/gnome/desktop/interface": {"color-scheme": "'prefer-dark'"}}
    lines = dconf_diff(wanted, current).summary()
    assert lines == [
        ("folders/devtools apps: + com.visualstudio.code.desktop, org.localsend.localsend_app.desktop · − pinokio.desktop",
         "folders/devtools apps: + 2 · − 1"),
        ("folders/devtools name: 'Dev' → 'Devtools'", "folders/devtools name: 'Dev' → 'Devtools'"),
        ("interface color-scheme: (default) → 'prefer-dark'", "interface color-scheme: (default) → 'prefer-dark'"),
        ("folders/old apps: removed (scoped app-folders reset)", "folders/old apps: removed"),
    ]
    assert short_section("org/gnome/shell") == "shell" and short_section("ca/desrt/x") == "ca/desrt/x"
    assert value_change(None, "['a', 'b']") == ("+ a, b", "+ 2")
    assert value_change("['a', 'b']", "['b','a']") == ("reordered", "reordered")
    assert value_change("@as []", "['a']") == ("+ a", "+ 1")


# ------------------------------------------------------------------ D8 / D18 acceptance
def test_rendered_gno_conf_differs_from_the_repo_only_by_d18(make_ctx, tmp_path):
    ctx, _ = gnome_ctx(make_ctx, tmp_path)
    inputs = module_for(tmp_path).inputs(ctx)
    rendered = dot_deploy.render_dotfile(dot_deploy.get("gno"), inputs)
    assert check("gno", REPO_GNO.read_bytes(), rendered, inputs=inputs) == []
    assert check("gno", REPO_GNO.read_bytes(), rendered, inputs.user) == []  # BlackArch off is the default
    text = rendered.decode()
    for kept in ("color-scheme='prefer-dark'", "gtk-theme='adw-gtk3-dark'", "font-name='Adwaita Sans 11'",
                 "monospace-font-name='JetBrains Mono 11'", "binding='<Alt>Return'",
                 "favorite-apps=['org.gnome.Nautilus.desktop', 'terminator.desktop', 'google-chrome.desktop', 'org.telegram.desktop.desktop', 'com.anthropic.Claude.desktop']"):
        assert kept in text  # dark theme, fonts (CFG-016), keybindings, favourites survive unchanged
    assert "picture-uri=''" in text and "picture-options='none'" in text and "USER_PLACEHOLDER" not in text


def test_wallpaper_file_mode_drives_only_the_wallpaper_keys(make_ctx, tmp_path, isolated_home):
    ctx, _ = gnome_ctx(make_ctx, tmp_path, profile='[wallpaper]\nmode = "file"\nfile = "~/Pictures/wallp/a b.jpg"\n')
    inputs = module_for(tmp_path).inputs(ctx)
    rendered = dot_deploy.render_dotfile(dot_deploy.get("gno"), inputs)
    assert f"picture-uri='file://{isolated_home}/Pictures/wallp/a%20b.jpg'" in rendered.decode()
    assert check("gno", REPO_GNO.read_bytes(), rendered, inputs=inputs) == []


# ------------------------------------------------------------------ app folders are portable (owner 2026-12-11)
# gno.conf folder entry (native .desktop name) -> data/packages.toml id; the BlackArch folder is Arch-only (skipped)
FOLDER_PACKAGES = {
    "code-oss.desktop": "code", "localsend.desktop": "localsend", "net.fasterland.converseen.desktop": "converseen",
    "fr.romainvigier.MetadataCleaner.desktop": "metadata-cleaner", "nvim.desktop": "neovim",
    "devtoys.desktop": "devtoys", "spotify.desktop": "spotify", "org.telegram.desktop.desktop": "telegram-desktop",
    "riseup-vpn.desktop": "riseup-vpn", "discord.desktop": "discord", "protonvpn.desktop": "protonvpn",
    "libreoffice-writer.desktop": "libreoffice", "obsidian.desktop": "obsidian", "audacity.desktop": "audacity",
    "blender.desktop": "blender", "gimp.desktop": "gimp", "timeshift-gtk.desktop": "timeshift",
    "org.kde.kdenlive.desktop": "kdenlive", "vlc.desktop": "vlc", "losslesscut-bin.desktop": "losslesscut",
    "com.obsproject.Studio.desktop": "obs-studio", "com.github.wwmm.easyeffects.desktop": "easyeffects",
    "org.inkscape.Inkscape.desktop": "inkscape", "io.github.alainm23.planify.desktop": "planify",
    "de.haeckerfelix.Shortwave.desktop": "shortwave", "org.upscayl.Upscayl.desktop": "upscayl",
    "steam.desktop": "steam", "vim.desktop": "vim", "org.bleachbit.BleachBit.desktop": "bleachbit",
    "btop.desktop": "btop", "org.remmina.Remmina.desktop": "remmina", "anydesk.desktop": "anydesk",
    "rustdesk.desktop": "rustdesk",
}
D28_REMOVED = ("x11vnc", "stacer", "stirling-pdf", "pinokio", "flameshot", "switcheroo")


def flatpak_ids(entry: dict) -> set[str]:
    """Flathub ids of a packages.toml entry: its `flatpak` key and the Ubuntu / Fedora `{ flatpak = … }` columns."""
    ids = {entry["flatpak"]} if entry.get("flatpak") else set()
    for distro in ("ubuntu", "fedora"):
        column = entry.get(distro)
        if isinstance(column, dict) and column.get("flatpak"):
            ids.add(column["flatpak"])
    return ids


def test_every_folder_app_lists_its_flatpak_desktop_name():
    import tomllib

    packages = tomllib.loads((dot_deploy.REPO_ROOT / "fai_linop/data/packages.toml").read_text())["pkg"]
    folders = {s: gvariant_strings(k["apps"]) for s, k in parse_keyfile(REPO_GNO.read_text()).items()
               if s.startswith("org/gnome/desktop/app-folders/folders/")}
    checked = 0
    for section, apps in folders.items():
        if section.endswith("/blackArch"):
            continue
        for app in apps:
            if app not in FOLDER_PACKAGES:
                continue
            for flatpak in flatpak_ids(packages[FOLDER_PACKAGES[app]]):
                assert f"{flatpak}.desktop" in apps, (section, app, flatpak)
                checked += 1
    assert checked >= 20  # the mapping above really reaches packages.toml
    every = " ".join(app for apps in folders.values() for app in apps).casefold()
    assert not [name for name in D28_REMOVED if name in every]


# ------------------------------------------------------------------ D18 #1 additions (owner 2026-12-11, v4.1.1)
BLACKARCH_ON = '[modules]\n"security.blackarch" = true\n'


def rendered_text(module, ctx) -> tuple[str, object]:
    inputs = module.inputs(ctx)
    rendered = dot_deploy.render_dotfile(dot_deploy.get("gno"), inputs)  # refuses anything check() rejects
    assert check("gno", REPO_GNO.read_bytes(), rendered, inputs=inputs) == []
    return rendered.decode(), inputs


def test_blackarch_folder_only_when_blackarch_is_selected(make_ctx, tmp_path):
    module = module_for(tmp_path)
    ctx, _ = gnome_ctx(make_ctx, tmp_path)
    text, _ = rendered_text(module, ctx)
    assert "blackArch" not in text and "BlackArch" not in text
    assert "folder-children=['devtools', 'social', 'office', 'media', 'util', 'remote', 'system']" in text
    assert "[org/gnome/desktop/app-folders/folders/system]" in text  # K-6: written on every distribution

    ctx, _ = gnome_ctx(make_ctx, tmp_path, profile=BLACKARCH_ON)
    text, inputs = rendered_text(module, ctx)
    assert inputs.blackarch and "[org/gnome/desktop/app-folders/folders/blackArch]" in text
    assert "folder-children=['blackArch','devtools'," in text

    ctx, _ = gnome_ctx(make_ctx, tmp_path, profile=BLACKARCH_ON + '\n["security.blackarch"]\naction = "remove"\n')
    assert not module.inputs(ctx).blackarch  # removing BlackArch does not bring the folder

    conf = tmp_path / "sysroot/etc/pacman.conf"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text("[core]\nInclude = /etc/pacman.d/mirrorlist\n\n[blackarch]\nInclude = /etc/pacman.d/blackarch-mirrorlist\n")
    ctx, _ = gnome_ctx(make_ctx, tmp_path)
    text, inputs = rendered_text(module, ctx)  # already active in pacman.conf (read-only)
    assert inputs.blackarch and "[org/gnome/desktop/app-folders/folders/blackArch]" in text


@pytest.mark.parametrize("native, flatpak, want", [
    (True, None, "google-chrome.desktop"),  # native only: gno.conf's name
    (False, "system", "com.google.Chrome.desktop"),  # Flatpak only (system installation)
    (False, "user", "com.google.Chrome.desktop"),  # Flatpak only (user installation)
    (True, "system", "google-chrome.desktop"),  # both: gno.conf's name
    (False, None, "google-chrome.desktop"),  # neither: unchanged (the D35 resolver reports it)
])
def test_chrome_favourite_follows_the_installed_chrome(make_ctx, tmp_path, isolated_home, native, flatpak, want):
    module = module_for(tmp_path)
    if native:
        path = tmp_path / "sysroot/usr/share/applications/google-chrome.desktop"
        path.parent.mkdir(parents=True)
        path.write_text("[Desktop Entry]\n")
    if flatpak:
        base = tmp_path / "sysroot/var/lib/flatpak" if flatpak == "system" else isolated_home / ".local/share/flatpak"
        path = base / "exports/share/applications/com.google.Chrome.desktop"
        path.parent.mkdir(parents=True)
        path.write_text("[Desktop Entry]\n")
    ctx, _ = gnome_ctx(make_ctx, tmp_path)
    text, _ = rendered_text(module, ctx)
    favourites = next(line for line in text.splitlines() if line.startswith("favorite-apps="))
    assert f"'terminator.desktop', '{want}', 'org.telegram.desktop.desktop'" in favourites
    other = "com.google.Chrome.desktop" if want == "google-chrome.desktop" else "google-chrome.desktop"
    assert other not in favourites


WALLPAPER_KEYS_RE = ("picture-uri=", "picture-uri-dark=", "picture-options=")


def wallpaper_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith(WALLPAPER_KEYS_RE)]


def test_wallpaper_unset_in_dconf_becomes_solid_black(make_ctx, tmp_path):
    ctx, dconf = gnome_ctx(make_ctx, tmp_path)  # the key is not in the user's database: distribution default
    text, _ = rendered_text(module_for(tmp_path), ctx)
    assert wallpaper_lines(text) == ["picture-options='none'", "picture-uri=''", "picture-uri-dark=''",
                                     "picture-options='none'", "picture-uri=''"]
    assert ("dconf", "read", "/org/gnome/desktop/background/picture-uri") in dconf.log
    plan = module_for(tmp_path).plan(ctx, {"clipboard_indicator": False})
    assert any(n.startswith("wallpaper: none — solid black") for n in plan.notes)
    assert not any("wallpaper image" in n for n in plan.notes)  # the D35 row would repeat it (v4.1.1 406)
    assert not any("kept (yours)" in n for n in plan.notes)


def test_wallpaper_made_black_earlier_stays_black(make_ctx, tmp_path):
    dconf = Dconf("[org/gnome/desktop/background]\npicture-uri=''\npicture-uri-dark=''\n")
    ctx, _ = gnome_ctx(make_ctx, tmp_path, dconf=dconf)
    text, inputs = rendered_text(module_for(tmp_path), ctx)
    assert not inputs.wallpaper_kept and "picture-uri=''" in text


def test_users_own_wallpaper_is_kept(make_ctx, tmp_path):
    mine = "'file:///home/me/Pictures/sea.jpg'"
    dconf = Dconf(f"[org/gnome/desktop/background]\npicture-uri={mine}\npicture-options='zoom'\n"
                  f"[org/gnome/desktop/screensaver]\npicture-uri={mine}\n")
    ctx, _ = gnome_ctx(make_ctx, tmp_path, dconf=dconf)
    module = module_for(tmp_path)
    text, inputs = rendered_text(module, ctx)
    assert inputs.wallpaper_kept and wallpaper_lines(text) == []  # dconf load leaves the picture alone
    assert "primary-color='#000000000000'" in text and "lock-delay=uint32 30" in text
    plan = module.plan(ctx, {"clipboard_indicator": False})
    assert "wallpaper: kept (yours)" in plan.notes
    assert not any("solid black" in n for n in plan.notes)  # the D35 wallpaper row does not contradict it
    assert sum("kept (yours)" in n for n in plan.notes) == 1
    action = next(a for a in plan.actions if a.kind == "dconf")
    assert "picture-" not in action.diff and not any("picture-" in d for d in action.details)
    module.apply(ctx, plan)
    assert dconf.db["org/gnome/desktop/background"]["picture-uri"] == mine
    assert dconf.db["org/gnome/desktop/screensaver"]["picture-uri"] == mine


def test_explicit_mode_none_still_keeps_the_users_picture(make_ctx, tmp_path):
    """v4.1.2 #3 (owner K-1): ``mode = "none"`` means solid black only when the user has no picture of their own."""
    mine = "'file:///home/me/Pictures/sea.jpg'"
    dconf = Dconf(f"[org/gnome/desktop/background]\npicture-uri={mine}\n")
    ctx, _ = gnome_ctx(make_ctx, tmp_path, dconf=dconf, profile='[wallpaper]\nmode = "none"\n')
    text, inputs = rendered_text(module_for(tmp_path), ctx)
    assert inputs.wallpaper_kept and wallpaper_lines(text) == []
    ctx, _ = gnome_ctx(make_ctx, tmp_path, dconf=Dconf(""), profile='[wallpaper]\nmode = "none"\n')
    black, inputs = rendered_text(module_for(tmp_path), ctx)  # nothing of the user's: solid black
    assert not inputs.wallpaper_kept and "picture-uri=''" in black


def test_dark_only_wallpaper_counts_as_the_users_choice(make_ctx, tmp_path):
    dconf = Dconf("[org/gnome/desktop/background]\npicture-uri-dark='file:///w/night.png'\n")
    ctx, _ = gnome_ctx(make_ctx, tmp_path, dconf=dconf)
    assert module_for(tmp_path).inputs(ctx).wallpaper_kept


def test_profile_wallpaper_wins_over_the_users_picture(make_ctx, tmp_path, isolated_home):
    dconf = Dconf("[org/gnome/desktop/background]\npicture-uri='file:///home/me/Pictures/sea.jpg'\n")
    ctx, _ = gnome_ctx(make_ctx, tmp_path, dconf=dconf, profile=WALL_PROFILE)
    text, inputs = rendered_text(module_for(tmp_path), ctx)
    assert not inputs.wallpaper_kept
    assert f"picture-uri='file://{isolated_home}/Pictures/wallp/default.jpg'" in text


# ------------------------------------------------------------------ plan / apply / verify
def test_plan_apply_verify_on_arch(make_ctx, tmp_path):
    ctx, dconf = gnome_ctx(make_ctx, tmp_path)
    module = module_for(tmp_path)
    plan, result, checks = run(module, ctx)
    kinds = [a.kind for a in plan.actions]
    assert kinds[-4:] == ["dconf", "extension", "file", "command"] and "package" in kinds
    assert [a.id for a in plan.actions][-2:] == ["file:50-linop-fallback.conf", "fc-cache"]  # K-2: own fonts
    package_argv = [" ".join(a.argv) for a in plan.actions if a.kind == "package"]
    assert any("adw-gtk-theme" in p and "wl-clipboard" in p and "ttf-jetbrains-mono" in p for p in package_argv)
    notes = "\n".join(str(n) for n in plan.notes)
    assert "gno.conf · font JetBrains Mono: native" in notes and "gno.conf · font Adwaita Sans: fallback" in notes
    assert notes.count("gno.conf · font Adwaita Sans") == 1  # one line per font, from the font steps
    assert any("yay" in p and "gnome-shell-extension-clipboard-indicator" in p for p in package_argv)  # Q2: AUR ok
    dconf_action = next(a for a in plan.actions if a.kind == "dconf")
    assert dconf_action.diff and "color-scheme" in dconf_action.diff  # key diff always shown (D10)
    assert result.status == "completed", result.messages
    assert all(c.ok for c in checks), [c for c in checks if not c.ok]
    sequence = [c for c in dconf.log if c[0] == "dconf" and c[1] != "read"]  # reads: wallpaper rule (D18)
    assert sequence[:3] == [("dconf", "dump", "/"), ("dconf", "dump", "/"),
                            ("dconf", "reset", "-f", "/org/gnome/desktop/app-folders/")]
    assert sequence[3] == ("dconf", "load", "/")
    assert dconf.loads[0] == dconf_action.rendered and "USER_PLACEHOLDER" not in dconf.loads[0]
    backup = next(e for e in ctx.journal.entries if e["action"] == "dconf:backup")
    assert Path(backup["path"]).is_file() and backup["previous"]["org/gnome/desktop/interface/color-scheme"] is None
    assert dconf.db["org/gnome/desktop/interface"]["color-scheme"] == "'prefer-dark'"
    assert CLIPBOARD_UUID in dconf.enabled  # owner Q2: gnome-extensions enable


def test_failed_load_says_how_to_get_the_app_folders_back(make_ctx, tmp_path):
    class FailingLoad(Dconf):
        def handle(self, argv, data):
            if argv == ("dconf", "load", "/"):
                return Result(argv, 1, "", "boom")
            return super().handle(argv, data)

    ctx, _ = gnome_ctx(make_ctx, tmp_path, dconf=FailingLoad())
    _, result, _ = run(module_for(tmp_path), ctx)
    message = " ".join(result.messages)
    assert "linop rollback" in message and str(ctx.backup.root / "dconf-dump.ini") in message
    assert (ctx.backup.root / "dconf-dump.ini").stat().st_mode & 0o777 == 0o600  # v4.1.2 #203: the dump is private


# ------------------------------------------------------------------ v4.5.0 V7: no reset / load without a good backup
def changed(dconf):
    return [c for c in dconf.log if c[:2] in (("dconf", "reset"), ("dconf", "load"))]


def test_short_written_backup_loads_nothing(make_ctx, tmp_path, monkeypatch):
    import io

    from fai_linop.desktop import gnome

    class ShortFile(io.FileIO):
        """A full disk: only the first half of the dump arrives."""

        def write(self, data):
            super().write(bytes(data)[: len(data) // 2])
            return len(data)

    def short_open(path, mode="r", **kw):
        return io.TextIOWrapper(io.BufferedWriter(ShortFile(path, "w", opener=kw["opener"])), encoding=kw["encoding"])

    monkeypatch.setattr(gnome, "open", short_open, raising=False)
    ctx, dconf = gnome_ctx(make_ctx, tmp_path)
    before = render_keyfile(dconf.db)
    _, result, _ = run(module_for(tmp_path), ctx)
    assert changed(dconf) == [] and render_keyfile(dconf.db) == before
    assert result.status != "completed" and "does not read back as written" in " ".join(result.messages)
    assert not [e for e in ctx.journal.entries if e["action"] == "dconf:backup"]


@pytest.mark.parametrize("dump", ["", "\n"])
def test_empty_dump_loads_nothing(make_ctx, tmp_path, dump):
    class EmptyDump(Dconf):
        def handle(self, argv, data):
            return Result(argv, 0, dump) if argv == ("dconf", "dump", "/") else super().handle(argv, data)

    ctx, dconf = gnome_ctx(make_ctx, tmp_path, dconf=EmptyDump())
    _, result, _ = run(module_for(tmp_path), ctx)
    assert changed(dconf) == []
    assert result.status != "completed" and "dconf dump / is empty" in " ".join(result.messages)


def test_second_run_has_nothing_to_load(make_ctx, tmp_path):
    installed = ("adw-gtk-theme", "wl-clipboard", "gnome-shell-extension-clipboard-indicator", "ttf-jetbrains-mono")
    ctx, dconf = gnome_ctx(make_ctx, tmp_path, installed=installed)
    module = module_for(tmp_path)
    run(module, ctx)
    plan = module.plan(ctx, module.default_answers(ctx))
    assert [a.kind for a in plan.actions] == [], [a.description for a in plan.actions]


def test_app_folders_not_in_gno_conf_are_reported_and_reset(make_ctx, tmp_path):
    dconf = Dconf("[org/gnome/desktop/app-folders/folders/games]\nname='Games'\n")
    ctx, _ = gnome_ctx(make_ctx, tmp_path, dconf=dconf)
    plan = module_for(tmp_path).plan(ctx, {"clipboard_indicator": False})
    action = next(a for a in plan.actions if a.kind == "dconf")
    assert "app-folder key(s) not in gno.conf removed" in action.description
    assert "-[org/gnome/desktop/app-folders/folders/games] name" in action.diff


def test_extension_turned_on_at_next_login_when_shell_does_not_know_it_yet(make_ctx, tmp_path):
    ctx, dconf = gnome_ctx(make_ctx, tmp_path, dconf=Dconf(enabled=["other@x"], shell_knows=False))
    plan, result, checks = run(module_for(tmp_path), ctx)
    assert result.status == "completed" and all(c.ok for c in checks)
    assert dconf.enabled == ["other@x", CLIPBOARD_UUID]
    entry = next(e for e in ctx.journal.entries if e["action"] == "extension:enable")
    assert entry["method"] == "enabled-extensions" and entry["previous"] == ["other@x"]


def test_extension_question_off_plans_no_extension(make_ctx, tmp_path):
    ctx, _ = gnome_ctx(make_ctx, tmp_path)
    plan = module_for(tmp_path).plan(ctx, {"clipboard_indicator": False})
    assert "extension" not in [a.kind for a in plan.actions]
    assert not any("clipboard-indicator" in " ".join(a.argv) for a in plan.actions)


def test_rollback_restores_previous_keys_folders_and_extensions(make_ctx, tmp_path):
    before = ("[org/gnome/desktop/interface]\ncolor-scheme='default'\nclock-format='24h'\n\n"
              "[org/gnome/desktop/app-folders]\nfolder-children=['games']\n\n"
              "[org/gnome/desktop/app-folders/folders/games]\nname='Games'\n")
    dconf = Dconf(before, enabled=["other@x"])
    ctx, _ = gnome_ctx(make_ctx, tmp_path, dconf=dconf)
    module = module_for(tmp_path)
    run(module, ctx)
    assert dconf.db["org/gnome/desktop/interface"]["color-scheme"] == "'prefer-dark'"
    result = module.rollback(ctx, ctx.journal.entries)
    assert result.status == "completed", result.messages
    assert dconf.db["org/gnome/desktop/interface"] == {"color-scheme": "'default'", "clock-format": "'24h'"}
    assert dconf.db["org/gnome/desktop/app-folders"] == {"folder-children": "['games']"}
    assert dconf.db["org/gnome/desktop/app-folders/folders/games"] == {"name": "'Games'"}
    assert "org/gnome/mutter" not in dconf.db or not dconf.db["org/gnome/mutter"]  # was default -> reset
    assert dconf.enabled == ["other@x"]


def test_dry_run_executes_nothing(make_ctx, tmp_path, paths):
    ctx, dconf = gnome_ctx(make_ctx, tmp_path, dry_run=True)
    plan, result, checks = run(module_for(tmp_path), ctx)
    assert plan.actions and result.status == "completed" and checks == []
    assert ctx.runner.executed_mutating == [] and dconf.loads == [] and not paths.runs_dir.exists()


# ------------------------------------------------------------------ D35 reports
def test_chrome_flatpak_favourite_is_reported(make_ctx, tmp_path):
    ctx, _ = gnome_ctx(make_ctx, tmp_path, family="debian")
    plan = module_for(tmp_path).plan(ctx, {"clipboard_indicator": True})
    text = "\n".join(plan.notes)
    assert "com.google.Chrome.desktop" in text and "rendered with that name (D18 #1" in text
    assert "adw-gtk3-dark: fallback" in text  # not packaged on Debian: fallback + report (D35)
    assert f"{CLIPBOARD_UUID}: not installable on this distribution" in text
    assert "font Adwaita Sans: fallback" in text  # CFG-016: fonts via the fontconfig chain, keys via dconf
    assert "extension" not in [a.kind for a in plan.actions]


# ------------------------------------------------------------------ validate
def test_validate(make_ctx, tmp_path):
    module = module_for(tmp_path)
    ctx, _ = gnome_ctx(make_ctx, tmp_path, dbus=False)
    assert any(p.blocking and "D-Bus" in p.message for p in module.validate(ctx, {}))
    ctx, _ = gnome_ctx(make_ctx, tmp_path, programs={"dconf": ""})  # m5kit drops empty program paths
    assert any(p.blocking and "dconf-cli" in p.message for p in module.validate(ctx, {}))
    ctx, _ = gnome_ctx(make_ctx, tmp_path, desktop="hyprland")
    problems = module.validate(ctx, {})
    assert problems and not any(p.blocking for p in problems) and "next GNOME login" in problems[0].message
    assert any(p.blocking for p in module.validate(make_ctx(), {}))  # unknown distribution: blocked, no crash


# ------------------------------------------------------------------ wallpaper repository (D25, DSK-024)
WALL_PROFILE = '[wallpaper]\nmode = "file"\nfile = "~/Pictures/wallp/default.jpg"\n'


def test_wallpaper_default_needs_no_repository(make_ctx, tmp_path):
    ctx, _ = gnome_ctx(make_ctx, tmp_path)
    action, notes = wallpaper.plan_wallpaper(ctx)
    assert action is None and "solid black" in notes[0]


def test_wallpaper_repo_cloned_with_own_credentials_never_prompting(make_ctx, tmp_path, isolated_home):
    ctx, dconf = gnome_ctx(make_ctx, tmp_path, profile=WALL_PROFILE)
    action, _ = wallpaper.plan_wallpaper(ctx)
    assert action.argv == ("git", "-c", "protocol.ext.allow=never", "clone", "--depth", "1", "--",
                           "https://github.com/MrFedai/wallp", str(isolated_home / "Pictures/wallp"))
    outcome = wallpaper.handler(ctx, "desktop.gnome", action)
    assert outcome.ok and {"GIT_TERMINAL_PROMPT": "0"} in dconf.envs
    ctx.runner.on(["git", "-c"], prefix=True, returncode=128)
    failed = wallpaper.handler(ctx, "desktop.gnome", action)
    assert not failed.ok and "stays solid black" in failed.message


def test_wallpaper_existing_checkout_is_pulled_foreign_folder_left(make_ctx, tmp_path, isolated_home):
    ctx, _ = gnome_ctx(make_ctx, tmp_path, profile=WALL_PROFILE)
    (isolated_home / "Pictures/wallp/.git").mkdir(parents=True)
    action, _ = wallpaper.plan_wallpaper(ctx)
    assert action.argv[-2:] == ("pull", "--ff-only")
    (isolated_home / "Pictures/wallp/.git").rmdir()
    (isolated_home / "Pictures/wallp/mine.jpg").write_text("x")
    action, notes = wallpaper.plan_wallpaper(ctx)
    assert action is None and "left untouched" in notes[0]
    (isolated_home / "Pictures/wallp/default.jpg").write_text("x")
    assert wallpaper.plan_wallpaper(ctx) == (None, ["wallpaper: ~/Pictures/wallp/default.jpg"])


@pytest.mark.parametrize("repo", ["--upload-pack=x", "ext::sh -c x", "file:///tmp/x"])
def test_wallpaper_unsafe_repository_address_is_refused(make_ctx, tmp_path, repo):
    ctx, _ = gnome_ctx(make_ctx, tmp_path, profile=WALL_PROFILE + f'repo = "{repo}"\n')
    assert wallpaper.plan_wallpaper(ctx) == (None, ["wallpaper: invalid repository address"])


@pytest.mark.parametrize("file", ["/elsewhere/a.jpg"])
def test_wallpaper_outside_the_repo_folder_is_only_reported(make_ctx, tmp_path, file):
    ctx, _ = gnome_ctx(make_ctx, tmp_path, profile=f'[wallpaper]\nmode = "file"\nfile = "{file}"\n')
    action, notes = wallpaper.plan_wallpaper(ctx)
    assert action is None and "solid black" in notes[0]


def test_clipboard_question_only_where_the_extension_can_be_installed(make_ctx, tmp_path):
    """Owner 2026-11-30: no "Arch: AUR" question on Ubuntu, where no package exists; nothing is planned there."""
    module = module_for(tmp_path)
    arch, _ = gnome_ctx(make_ctx, tmp_path, family="arch")
    assert [(q.prompt, q.detail) for q in module.questions(arch)] == [
        ("Add the clipboard history extension?",
         "clipboard-indicator in the top bar, turned on; from the AUR: you read its PKGBUILD and say yes before it "
         "is built")]
    ubuntu, _ = gnome_ctx(make_ctx, tmp_path, family="debian")  # Debian family (Ubuntu: same column state)
    assert module.questions(ubuntu) == []
    plan = module.plan(ubuntu, module.default_answers(ubuntu))
    assert not any("clipboard-indicator" in " ".join(a.argv) or a.id.startswith("extension:") for a in plan.actions)
    assert module.ask_prompt(ubuntu) == "Apply your GNOME settings?"
    assert module.ask_detail(ubuntu).startswith("dark theme, shortcuts")


# ------------------------------------------------------------------ Ubuntu keeps its Yaru theme (owner 2026-11-30)
def ubuntu(ctx):
    from fai_linop.detect.distro import Distribution

    ctx.facts["system"].distribution = Distribution(id="ubuntu", family="debian")
    return ctx


def yaru(module, *names):
    for root in module.theme_roots:
        for name in names:
            (root / name).mkdir(parents=True)


def test_ubuntu_renders_the_dark_yaru_of_the_accent_colour(make_ctx, tmp_path):
    ctx, dconf = gnome_ctx(make_ctx, tmp_path, family="debian")
    module = module_for(tmp_path)
    yaru(module, "Yaru-blue-dark", "Yaru-dark")
    plan = module.plan(ubuntu(ctx), {})
    rendered = next(a for a in plan.actions if a.kind == "dconf").rendered
    assert "gtk-theme='Yaru-blue-dark'\n" in rendered and "icon-theme='Yaru-blue-dark'\n" in rendered
    assert "color-scheme='prefer-dark'" in rendered and "adw-gtk3" not in rendered
    assert any("Yaru-blue-dark" in n for n in plan.notes) and not any("adw-gtk3-dark: fallback" in n for n in plan.notes)


def test_ubuntu_accent_without_variant_uses_yaru_dark(make_ctx, tmp_path):
    ctx, _ = gnome_ctx(make_ctx, tmp_path, family="debian", dconf=Dconf(accent="slate"))
    module = module_for(tmp_path)
    yaru(module, "Yaru-blue-dark", "Yaru-dark")
    assert module.distro_theme(ubuntu(ctx)) == "Yaru-dark"


def test_ubuntu_without_yaru_and_other_distros_keep_gno_conf(make_ctx, tmp_path):
    ctx, _ = gnome_ctx(make_ctx, tmp_path, family="debian")
    module = module_for(tmp_path)
    assert module.distro_theme(ubuntu(ctx)) == ""  # Yaru folders missing
    yaru(module, "Yaru-blue-dark")
    (tmp_path / "arch").mkdir()
    arch, _ = gnome_ctx(make_ctx, tmp_path / "arch", family="arch")
    assert module.distro_theme(arch) == ""
    rendered = next(a for a in module.plan(arch, {}).actions if a.kind == "dconf").rendered
    assert "gtk-theme='adw-gtk3-dark'" in rendered and "icon-theme='Adwaita'" in rendered


# ------------------------------------------------------------------ adw-gtk3 not installable -> Adwaita-dark (v4.0.1)
FALLBACK_NOTE = "adw-gtk3-dark not available here: gtk-theme → Adwaita-dark"


def gno_rendered(plan) -> str:
    return next(a for a in plan.actions if a.kind == "dconf").rendered


def test_debian_without_adw_gtk3_renders_adwaita_dark(make_ctx, tmp_path):
    """Owner 2026-11-30 (D18 #1): not installed and not packaged -> gtk-theme='Adwaita-dark', every other line kept."""
    ctx, _ = gnome_ctx(make_ctx, tmp_path, family="debian")
    module = module_for(tmp_path)
    plan = module.plan(ctx, {})
    rendered = gno_rendered(plan)
    inputs = module.inputs(ctx)
    assert inputs.gtk_theme == "Adwaita-dark" and inputs.distro_theme == ""
    plain = dot_deploy.render_dotfile(dot_deploy.get("gno"), dataclasses.replace(inputs, gtk_theme="")).decode()
    assert rendered == plain.replace("gtk-theme='adw-gtk3-dark'\n", "gtk-theme='Adwaita-dark'\n")  # only that line
    assert "icon-theme='Adwaita'\n" in rendered and "cursor-theme='default'\n" in rendered
    assert check("gno", REPO_GNO.read_bytes(), rendered.encode(), inputs.user, gtk_theme="Adwaita-dark") == []
    assert FALLBACK_NOTE in plan.notes
    assert not [a for a in plan.actions if "adw-gtk" in " ".join(a.argv)]  # nothing to install for it


@pytest.mark.parametrize("where", ["usr/share/themes", "~/.themes", "~/.local/share/themes"])
def test_installed_adw_gtk3_is_kept_wherever_it_lives(make_ctx, tmp_path, isolated_home, where):
    ctx, _ = gnome_ctx(make_ctx, tmp_path, family="debian")
    module = module_for(tmp_path)
    base = isolated_home / where[2:] if where.startswith("~/") else module.root / where
    (base / "adw-gtk3-dark").mkdir(parents=True)
    plan = module.plan(ctx, {})
    assert "gtk-theme='adw-gtk3-dark'\n" in gno_rendered(plan) and FALLBACK_NOTE not in plan.notes
    assert module.inputs(ctx).gtk_theme == ""


def test_arch_installs_adw_gtk3_and_keeps_gno_conf_byte_identical(make_ctx, tmp_path):
    ctx, _ = gnome_ctx(make_ctx, tmp_path, family="arch")  # not installed yet, but the module installs it now
    module = module_for(tmp_path)
    plan = module.plan(ctx, {})
    inputs = module.inputs(ctx)
    assert inputs.gtk_theme == "" and inputs.distro_theme == ""
    assert check("gno", REPO_GNO.read_bytes(), gno_rendered(plan).encode(), inputs.user) == []  # D8, no theme input
    assert FALLBACK_NOTE not in plan.notes
    assert any("adw-gtk-theme" in " ".join(a.argv) for a in plan.actions if a.kind == "package")


def test_ubuntu_yaru_wins_over_the_adwaita_dark_fallback(make_ctx, tmp_path):
    ctx, _ = gnome_ctx(make_ctx, tmp_path, family="debian")
    module = module_for(tmp_path)
    yaru(module, "Yaru-blue-dark", "Yaru-dark")
    plan = module.plan(ubuntu(ctx), {})
    rendered = gno_rendered(plan)
    assert "gtk-theme='Yaru-blue-dark'\n" in rendered and "Adwaita-dark" not in rendered
    assert FALLBACK_NOTE not in plan.notes and module.inputs(ctx).gtk_theme == ""


# ------------------------------------------------------------------ Files: Ctrl+D = trash (owner 2026-11-30)
def test_accels_keep_other_lines_and_fix_ours():
    from fai_linop.desktop.nautilus import accels_text

    assert accels_text("") == "<Control>d Trash\n"
    old = "; comment\nF4 Terminal\n<Alt>x Trash\n"
    assert accels_text(old) == "; comment\nF4 Terminal\n<Control>d Trash\n"
    assert accels_text(accels_text(old)) == accels_text(old)


def test_ctrl_d_trash_script_is_written_executable_and_idempotent(make_ctx, tmp_path, isolated_home):
    from fai_linop.desktop import nautilus

    accels = isolated_home / nautilus.ACCELS
    accels.parent.mkdir(parents=True)
    accels.write_text("F4 Terminal\n")
    ctx, _ = gnome_ctx(make_ctx, tmp_path)
    module = module_for(tmp_path)
    plan, result, checks = run(module, ctx)
    script = isolated_home / nautilus.SCRIPT
    assert result.status == "completed", result.messages
    assert script.read_text().startswith("#!/bin/sh") and "gio trash" in script.read_text()
    assert script.stat().st_mode & 0o111 and "rm " not in script.read_text()  # trash only, never a delete
    assert accels.read_text() == "F4 Terminal\n<Control>d Trash\n"
    assert all(c.ok for c in checks)
    assert not [a for a in module.plan(ctx, module.default_answers(ctx)).actions if a.id.startswith(("file:", "nautilus"))]
