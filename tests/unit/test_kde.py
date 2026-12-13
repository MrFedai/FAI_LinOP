"""KDE Plasma adapter (DSK-026, DSK-029/030/031 on KDE): kwriteconfig6 command sequences, conflicts never
overwritten silently, idempotency, dry run, verify and rollback. FakeRunner + tmp HOME: never the live session."""

from __future__ import annotations

from fai_linop.core.journal import read_journal
from fai_linop.core.runner import Result
from fai_linop.desktop import kde
from fai_linop.desktop.kde import KdeModule
from fai_linop.detect.session import Session
from fai_linop.fonts.manager import font_steps, write_file
from m5kit import context, run, runner_for

PROGRAMS = {"kwriteconfig6": "/usr/bin/kwriteconfig6", "kreadconfig6": "/usr/bin/kreadconfig6",
            "plasma-apply-colorscheme": "/usr/bin/plasma-apply-colorscheme", "xdg-settings": "/usr/bin/xdg-settings",
            "xdg-mime": "/usr/bin/xdg-mime"}


class FakeKConfig:
    """kwriteconfig6 / kreadconfig6 / plasma-apply-colorscheme against an in-memory store."""

    def __init__(self, values=None):
        self.values: dict[tuple[str, tuple[str, ...], str], str] = dict(values or {})

    @staticmethod
    def _address(argv):
        args = list(argv[1:])
        file = args[args.index("--file") + 1]
        groups = tuple(args[i + 1] for i, a in enumerate(args) if a == "--group")
        key = args[args.index("--key") + 1]
        return (file, groups, key), args[args.index("--key") + 2:]

    def write(self, argv):
        addr, rest = self._address(argv)
        if rest == ["--delete"]:
            self.values.pop(addr, None)
        else:
            self.values[addr] = rest[0]
        return Result(argv, 0)

    def read(self, argv):
        addr, rest = self._address(argv)
        default = rest[rest.index("--default") + 1] if "--default" in rest else ""
        return Result(argv, 0, self.values.get(addr, default) + "\n")

    def scheme(self, argv):
        self.values[("kdeglobals", ("General",), "ColorScheme")] = argv[-1]
        return Result(argv, 0, f"Successfully applied the color scheme {argv[-1]}\n")

    def attach(self, runner):
        runner.on(["kwriteconfig6"], prefix=True, respond=self.write)
        runner.on(["kreadconfig6"], prefix=True, respond=self.read)
        runner.on(["plasma-apply-colorscheme"], prefix=True, respond=self.scheme)


def setup(make_ctx, tmp_path, *, desktop="kde", programs=None, store=None, profile="", dry_run=False,
          shortcuts_file=None, home=None, installed=()):
    runner = runner_for("arch", programs={**PROGRAMS, **(programs or {})}, installed=installed)
    store = store or FakeKConfig()
    store.attach(runner)
    runner.on(["xdg-settings", "get", "default-web-browser"], stdout="google-chrome.desktop\n")
    runner.on(["xdg-mime", "query", "default", "inode/directory"], stdout="org.gnome.Nautilus.desktop\n")
    if shortcuts_file is not None:
        target = home / ".config" / "kglobalshortcutsrc"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(shortcuts_file)
    ctx = context(make_ctx, tmp_path, runner=runner, profile=profile, dry_run=dry_run)
    ctx.facts["system"].session = Session(desktop=desktop, desktop_raw=desktop.upper())
    return ctx, runner, store


def by_id(plan):
    return {a.id: a for a in plan.actions}


# gno.conf's GNOME habits as Plasma already has them after a run (D40); keys missing = Plasma's default
HABITS = {("kwinrc", ("org.kde.kdecoration2",), "ButtonsOnLeft"): "",
          ("kwinrc", ("org.kde.kdecoration2",), "ButtonsOnRight"): "X",
          ("kwinrc", ("MouseBindings",), "CommandActiveTitlebar3"): "Minimize",
          ("kwinrc", ("MouseBindings",), "CommandInactiveTitlebar3"): "Minimize",
          ("kwinrc", ("MouseBindings",), "CommandAllKey"): "Alt",
          ("kwinrc", ("NightColor",), "Active"): "true", ("kwinrc", ("NightColor",), "Mode"): "Automatic",
          ("kwinrc", ("NightColor",), "NightTemperature"): "3700",
          ("kwinrc", ("Effect-overview",), "BorderActivate"): "9",
          ("kdeglobals", ("KDE",), "AnimationDurationFactor"): "0",
          ("kdeglobals", ("General",), "XftAntialias"): "true", ("kdeglobals", ("General",), "XftSubPixel"): "none",
          ("kdeglobals", ("General",), "XftHintStyle"): "hintslight", ("kcminputrc", ("Keyboard",), "NumLock"): "0"}


ANSWERS = {"theme": "dark", "shortcuts": True, "replace_conflicts": False}


# ------------------------------------------------------------------ validate
def test_needs_a_running_plasma_session(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path, desktop="gnome")
    problems = KdeModule().validate(ctx, ANSWERS)
    assert problems and problems[0].blocking and "KDE Plasma session" in problems[0].message
    ctx, _, _ = setup(make_ctx, tmp_path, programs={"kwriteconfig6": ""})
    assert "kwriteconfig6 not found" in KdeModule().validate(ctx, ANSWERS)[0].message
    ctx, _, _ = setup(make_ctx, tmp_path)
    assert KdeModule().validate(ctx, ANSWERS) == []


# ------------------------------------------------------------------ command sequences
def test_fresh_plan_writes_kglobalshortcutsrc_and_breeze_dark(make_ctx, tmp_path, isolated_home):
    ctx, runner, _ = setup(make_ctx, tmp_path)
    plan = KdeModule().plan(ctx, ANSWERS)
    actions = by_id(plan)
    close = actions["kde:shortcut:close-window"]
    assert close.argv == ("kwriteconfig6", "--file", "kglobalshortcutsrc", "--group", "kwin", "--key", "Window Close",
                          "Alt+F4\tAlt+W,Alt+F4,Close Window")  # added next to the default, never replacing it
    assert close.restore == ("kwriteconfig6", "--file", "kglobalshortcutsrc", "--group", "kwin", "--key",
                             "Window Close", "--delete")
    move = actions["kde:shortcut:move-to-workspace-1"]
    assert move.argv[-1] == "Meta+1,none,Window to Desktop 1"
    term = actions["kde:shortcut:launch-terminal"]
    assert term.argv == ("kwriteconfig6", "--file", "kglobalshortcutsrc", "--group", "services", "--group",
                         "linop-launch-terminal.desktop", "--key", "_launch", "Alt+Return")
    desktop_file = actions["file:linop-launch-terminal.desktop"]
    assert b"Exec=terminator\n" in desktop_file.change.new
    assert desktop_file.change.target == isolated_home / ".local/share/applications/linop-launch-terminal.desktop"
    assert actions["kde:shortcut:launch-browser"].argv[5:] == ("--group", "google-chrome.desktop", "--key",
                                                               "_launch", "Alt+F")
    assert actions["kde:shortcut:lock-screen"].argv[-1] == "Meta+L\tScreensaver\tAlt+L,Meta+L\tScreensaver,Lock Session"
    assert "kde:shortcut:launcher" not in actions  # Meta already opens the launcher by default
    assert actions["kde:colorscheme"].argv == ("plasma-apply-colorscheme", "BreezeDark")
    assert actions["kde:kdeglobals:Theme"].argv[-1] == "breeze-dark"
    assert actions["kde:kdeglobals:font"].argv[-1].startswith("Adwaita Sans,11,")
    assert any("log out and in" in n for n in plan.notes)
    assert any("Plain Color" in n for n in plan.notes)  # D18 solid black is an instruction on Plasma
    assert all(not c.mutating for c in runner.calls)  # planning only reads


def test_volume_keys_already_bound_by_default_are_left_alone(make_ctx, tmp_path):
    """Volume Up == XF86AudioRaiseVolume: the portable chord is already active on KDE (idempotent)."""
    ctx, _, _ = setup(make_ctx, tmp_path)
    actions = by_id(KdeModule().plan(ctx, ANSWERS))
    assert "kde:shortcut:volume-up" not in actions and "kde:shortcut:brightness-down" not in actions


def test_conflict_is_reported_and_kept(make_ctx, tmp_path, isolated_home):
    text = "[kwin]\nWindow Close=Alt+F4,Alt+F4,Close Window\n\n[org.kde.konsole.desktop]\nNewTab=Alt+W,none,New Tab\n"
    ctx, _, _ = setup(make_ctx, tmp_path, shortcuts_file=text, home=isolated_home)
    plan = KdeModule().plan(ctx, ANSWERS)
    actions = by_id(plan)
    assert "kde:shortcut:close-window" not in actions
    assert not any(a.startswith("kde:unbind:") for a in actions)
    assert any("Alt+W is already used by org.kde.konsole.desktop/NewTab" in n and "kept" in n for n in plan.notes)


def test_conflict_replaced_only_after_confirmation(make_ctx, tmp_path, isolated_home):
    text = "[kwin]\nWindow Close=Alt+F4,Alt+F4,Close Window\n\n[org.kde.konsole.desktop]\nNewTab=Alt+W,none,New Tab\n"
    ctx, _, _ = setup(make_ctx, tmp_path, shortcuts_file=text, home=isolated_home)
    plan = KdeModule().plan(ctx, {**ANSWERS, "replace_conflicts": True})
    ids = [a.id for a in plan.actions]
    unbind = ids.index("kde:unbind:org.kde.konsole.desktop/NewTab")
    assert unbind < ids.index("kde:shortcut:close-window")
    action = plan.actions[unbind]
    assert action.argv[-1] == "none,none,New Tab" and action.restore[-1] == "Alt+W,none,New Tab"
    assert plan.actions[ids.index("kde:shortcut:close-window")].argv[-1] == "Alt+F4\tAlt+W,Alt+F4,Close Window"


def test_existing_user_chords_stay_and_bound_ones_are_idempotent(make_ctx, tmp_path, isolated_home):
    text = ("[kwin]\nWindow Close=Ctrl+Q\\tAlt+W,Alt+F4,Close Window\n"
            "Switch to Desktop 1=Ctrl+F1,Ctrl+F1,Switch to Desktop 1\n"
            "[services][linop-launch-terminal.desktop]\n_launch=Alt+Return\n")
    ctx, _, _ = setup(make_ctx, tmp_path, shortcuts_file=text, home=isolated_home)
    actions = by_id(KdeModule().plan(ctx, ANSWERS))
    assert "kde:shortcut:close-window" not in actions and "kde:shortcut:launch-terminal" not in actions
    assert actions["kde:shortcut:switch-to-workspace-1"].argv[-1] == "Ctrl+F1\tAlt+1,Ctrl+F1,Switch to Desktop 1"


def test_unreadable_default_app_is_reported(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path, programs={"xdg-settings": "", "xdg-mime": ""})
    plan = KdeModule().plan(ctx, ANSWERS)
    assert "kde:shortcut:launch-browser" not in by_id(plan)
    assert any("default browser could not be read" in n for n in plan.notes)


def test_profile_override_and_keep_theme(make_ctx, tmp_path):
    profile = '[[shortcuts.binding]]\nid = "launch-terminal"\nkeys = "Ctrl+Alt+T"\ncommand = "kitty"\n'
    ctx, _, _ = setup(make_ctx, tmp_path, profile=profile)
    plan = KdeModule().plan(ctx, {**ANSWERS, "theme": "keep", "shortcuts": True})
    actions = by_id(plan)
    assert actions["kde:shortcut:launch-terminal"].argv[-1] == "Ctrl+Alt+T"
    assert b"Exec=kitty\n" in actions["file:linop-launch-terminal.desktop"].change.new
    assert not any(a.startswith("kde:colorscheme") or a.startswith("kde:kdeglobals") for a in actions)


def test_shortcuts_off_and_already_dark_is_an_empty_plan(make_ctx, tmp_path):
    from fai_linop.desktop import theme

    arcon = theme.arcon_theme()
    store = FakeKConfig({**HABITS, ("kdeglobals", ("General",), "ColorScheme"): "BreezeDark",
                         ("kdeglobals", ("Icons",), "Theme"): "breeze-dark",
                         ("kdeglobals", ("General",), "font"): theme.qt_font(arcon.font),
                         ("kdeglobals", ("General",), "fixed"): theme.qt_font(arcon.monospace_font)})
    ctx, _, _ = setup(make_ctx, tmp_path, store=store, installed=("ttf-jetbrains-mono",))
    steps = font_steps(ctx, ["configs/gno.conf"])  # an earlier run wrote the fontconfig file (K-2)
    assert write_file(ctx, "earlier-run", steps.file.change).ok
    assert KdeModule().plan(ctx, {**ANSWERS, "shortcuts": False}).empty


# ------------------------------------------------------------------ apply / verify / rollback / dry run
def test_apply_verify_and_rollback(make_ctx, tmp_path, isolated_home):
    store = FakeKConfig({("kdeglobals", ("General",), "ColorScheme"): "BreezeLight"})
    ctx, runner, store = setup(make_ctx, tmp_path, store=store)
    module = KdeModule()
    plan, result, checks = run(module, ctx, ANSWERS)
    assert result.status == "completed" and not result.failed
    assert checks and all(c.ok for c in checks), [c for c in checks if not c.ok]
    assert store.values[("kglobalshortcutsrc", ("kwin",), "Window Close")] == "Alt+F4\tAlt+W,Alt+F4,Close Window"
    launcher = isolated_home / ".local/share/applications/linop-launch-terminal.desktop"
    assert launcher.is_file()

    again = module.plan(ctx, ANSWERS)  # idempotent: the store now answers with the new values
    assert not [a for a in again.actions if a.id.startswith(("kde:colorscheme", "kde:kdeglobals"))]

    entries = read_journal(ctx.paths.journal_file("test-run"))  # file steps are journaled under "dotfiles"
    back = module.rollback(ctx, entries)
    assert back.status == "completed", back.messages
    assert store.values == {("kdeglobals", ("General",), "ColorScheme"): "BreezeLight"}
    assert not launcher.exists()


def test_dry_run_changes_nothing(make_ctx, tmp_path, isolated_home):
    ctx, runner, store = setup(make_ctx, tmp_path, dry_run=True)
    plan, result, checks = run(KdeModule(), ctx, ANSWERS)
    assert plan.actions and checks == []
    assert all(not c.executed for c in runner.calls if c.mutating)
    assert store.values == {}
    assert not (isolated_home / ".local/share/applications").exists()


def test_kconfig_parser_handles_nested_groups_and_escapes():
    text = "[services][org.kde.konsole.desktop]\n_launch=Ctrl+Alt+T\n[ksmserver]\n_k_friendly_name=Session\n" \
           "Lock Session=Meta+L\\tScreensaver,Meta+L\\tScreensaver,Lock Session\n"
    entries = kde.read_shortcuts(text)
    lock = entries["ksmserver/Lock Session"]
    assert lock.active == ("Meta+L", "Screensaver") and lock.default == "Meta+L\tScreensaver"
    assert lock.portable == ["Super+L", "Screensaver"]  # Qt's screensaver key is kept as a plain key name
    assert entries["services/org.kde.konsole.desktop/_launch"].portable == ["Ctrl+Alt+T"]
    assert "ksmserver/_k_friendly_name" not in entries


def test_staged_flow_does_not_ask_kde_on_a_gnome_session(make_ctx, tmp_path, console):
    """Menu 4 on GNOME: KDE / XFCE / "other desktop" are passed over without a question (owner report 2026-11-29)."""
    import io

    from fai_linop.core.flow import StagedFlow
    from fai_linop.core.preflight import Preflight
    from fai_linop.desktop.generic import GenericDesktopModule
    from fai_linop.desktop.xfce import XfceModule
    from fai_linop.ui.menu import ConsoleUI

    ctx, _, _ = setup(make_ctx, tmp_path, desktop="gnome")
    ui = ConsoleUI(ctx.log, stream=io.StringIO(""))  # any question would hit end of input
    outcome = StagedFlow(ctx, ui, Preflight(ctx.runner, ctx.log)).run(
        [KdeModule(), XfceModule(), GenericDesktopModule()])
    assert outcome.results == []
    text = console.file.getvalue()
    assert "KDE Plasma: skipped — this session is GNOME, not KDE Plasma" in text
    assert "Configure" not in text
    skipped = {e["module"] for e in read_journal(ctx.journal.path) if e.get("status") == "skipped"}
    assert {"desktop.kde", "desktop.xfce", "desktop.generic"} <= skipped


def test_look_installs_the_gno_conf_fonts_itself(make_ctx, tmp_path):
    """K-2: the look sets Adwaita Sans / JetBrains Mono, so KDE installs them where packaged (no Fonts question)."""
    ctx, _, _ = setup(make_ctx, tmp_path)
    plan = KdeModule().plan(ctx, {**ANSWERS, "shortcuts": False})
    assert [a.id for a in plan.actions][-2:] == ["file:50-linop-fallback.conf", "fc-cache"]
    assert plan.actions[0].kind == "package" and "ttf-jetbrains-mono" in plan.actions[0].argv
    notes = "\n".join(str(n) for n in plan.notes)
    assert "gno.conf · font JetBrains Mono: native" in notes and "gno.conf · font Adwaita Sans: fallback" in notes
    keep = KdeModule().plan(ctx, {**ANSWERS, "theme": "keep", "shortcuts": False})
    assert not any(a.id in ("file:50-linop-fallback.conf", "fc-cache") for a in keep.actions)


# ------------------------------------------------------------------ GNOME habits (D40)
import re  # noqa: E402

NO_LOOK = {**ANSWERS, "theme": "keep", "shortcuts": False}
QDBUS = {"qdbus6": "/usr/bin/qdbus6"}
NOTIFY = ("kwriteconfig6", "--file", "kwinrc", "--notify")


def test_habits_from_gno_conf_as_kwinrc_kdeglobals_kcminputrc(make_ctx, tmp_path):
    from fai_linop.core.log import needs_attention

    store = FakeKConfig({("kwinrc", ("org.kde.kdecoration2",), "ButtonsOnRight"): "IAX"})
    ctx, runner, _ = setup(make_ctx, tmp_path, store=store, programs=QDBUS)
    plan = KdeModule().plan(ctx, NO_LOOK)  # "keep" holds back colours only, not the habits
    a = by_id(plan)
    left = a["kde:habit:kwinrc:org.kde.kdecoration2:ButtonsOnLeft"]
    assert left.argv == (*NOTIFY, "--group", "org.kde.kdecoration2", "--key", "ButtonsOnLeft", "")
    assert left.restore[-1] == "--delete"  # Plasma's default "MS" was not stored
    right = a["kde:habit:kwinrc:org.kde.kdecoration2:ButtonsOnRight"]
    assert right.argv[-1] == "X" and right.restore[-1] == "IAX" and right.previous == "IAX"
    for state in ("Active", "Inactive"):
        assert a[f"kde:habit:kwinrc:MouseBindings:Command{state}Titlebar3"].argv[-1] == "Minimize"
    assert a["kde:habit:kwinrc:MouseBindings:CommandAllKey"].argv[-1] == "Alt"
    assert "kde:habit:kwinrc:MouseBindings:CommandAll1" not in a  # Move / Resize are Plasma's defaults
    assert "kde:habit:kwinrc:MouseBindings:CommandAll3" not in a
    assert a["kde:habit:kwinrc:NightColor:Active"].argv[-1] == "true"
    assert "kde:habit:kwinrc:NightColor:Mode" not in a  # sunset -> sunrise = KWin's default "Automatic"
    assert any("Plasma's location service" in n and "latitude 0" in n for n in plan.notes)
    assert not any(needs_attention(n) for n in plan.notes if n.startswith("night light"))
    assert a["kde:habit:kwinrc:NightColor:NightTemperature"].argv[-1] == "3700"
    assert a["kde:habit:kwinrc:Effect-overview:BorderActivate"].argv[-1] == "9"
    assert a["kde:habit:kdeglobals:KDE:AnimationDurationFactor"].argv[-1] == "0"
    assert a["kde:habit:kdeglobals:General:XftSubPixel"].argv[-1] == "none"
    assert a["kde:habit:kdeglobals:General:XftHintStyle"].argv[-1] == "hintslight"
    assert a["kde:habit:kdeglobals:General:XftAntialias"].argv[-1] == "true"
    numlock = a["kde:habit:kcminputrc:Keyboard:NumLock"]
    assert numlock.argv == ("kwriteconfig6", "--file", "kcminputrc", "--group", "Keyboard", "--key", "NumLock", "0")
    ids = [x.id for x in plan.actions]
    reload = a["kde:kwin-reconfigure"]
    assert reload.argv == ("qdbus6", "org.kde.KWin", "/KWin", "org.kde.KWin.reconfigure")
    assert all(ids.index("kde:kwin-reconfigure") > ids.index(x) for x in ids if x.startswith("kde:habit:kwinrc"))
    assert not any(needs_attention(n) for n in plan.notes if "KWin" in n)
    assert all(not c.mutating for c in runner.calls)


def test_habits_without_a_dbus_tool_say_kwin_takes_them_at_login(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path)
    plan = KdeModule().plan(ctx, NO_LOOK)
    assert "kde:kwin-reconfigure" not in by_id(plan)
    assert any("KWin takes the window settings at the next login" in n for n in plan.notes)


def test_habits_apply_idempotent_and_rollback_restores_with_kwin_reload(make_ctx, tmp_path):
    before = {("kwinrc", ("NightColor",), "NightTemperature"): "4200"}
    ctx, runner, store = setup(make_ctx, tmp_path, store=FakeKConfig(before), programs=QDBUS)
    runner.on(["qdbus6", "org.kde.KWin", "/KWin", "org.kde.KWin.reconfigure"])
    module = KdeModule()
    plan, result, checks = run(module, ctx, NO_LOOK)
    assert result.status == "completed" and all(c.ok for c in checks), [c for c in checks if not c.ok]
    assert store.values[("kwinrc", ("NightColor",), "NightTemperature")] == "3700"
    again = module.plan(ctx, NO_LOOK)
    assert not [x for x in again.actions if x.id.startswith("kde:habit:") or x.id == "kde:kwin-reconfigure"]

    reloads = len([c for c in runner.calls if c.argv[-1] == "org.kde.KWin.reconfigure"])
    back = module.rollback(ctx, read_journal(ctx.paths.journal_file("test-run")))
    assert back.status == "completed", back.messages
    assert store.values == before  # previous value back, new keys deleted
    assert len([c for c in runner.calls if c.argv[-1] == "org.kde.KWin.reconfigure"]) == reloads + 1


class FakePlasma:
    """plasmashell's evaluateScript against desktops {id: [plugin, image, colour]}."""

    def __init__(self, desktops, ok=True):
        self.desktops = {k: list(v) for k, v in desktops.items()}
        self.ok = ok

    def __call__(self, argv):
        script = argv[-1]
        if "org.kde.plasmashell" not in argv:
            return Result(argv, 0)  # the KWin reload
        if not self.ok:
            return Result(argv, 1, "", "Service 'org.kde.plasmashell' does not exist.\n")
        if "linop|" in script:
            return Result(argv, 0, "".join(f"linop|{i}|{p}|{img}|{col}\n\n" for i, (p, img, col) in
                                           sorted(self.desktops.items())))
        m = re.search(r"\.id == (\d+)\) \{ d\.wallpaperPlugin = \"([^\"]+)\";", script)
        if m:
            self.desktops[m.group(1)][0] = m.group(2)
            color = re.search(r'writeConfig\("Color", "([^"]+)"\)', script)
            if color:
                self.desktops[m.group(1)][2] = color.group(1)
            return Result(argv, 0)
        m = re.search(r"\.id == (\d+)\) print", script)
        return Result(argv, 0, f"{self.desktops[m.group(1)][0]}\n")

    def attach(self, runner, tool="qdbus6"):
        runner.on([tool], prefix=True, respond=self)


def test_wallpaper_black_only_where_the_distribution_default_shows(make_ctx, tmp_path):
    plasma = FakePlasma({"1": ["org.kde.image", "", ""], "2": ["org.kde.image", "file:///home/u/cat.png", ""],
                         "3": ["org.kde.color", "", "0,0,0"], "4": ["org.kde.slideshow", "", ""]})
    ctx, runner, _ = setup(make_ctx, tmp_path, programs=QDBUS)
    plasma.attach(runner)
    plan = KdeModule().plan(ctx, NO_LOOK)
    walls = [x for x in plan.actions if x.id.startswith("kde:wallpaper")]
    assert [w.id for w in walls] == ["kde:wallpaper:1"]  # 2 = the user's picture, 3 = black already, 4 = slideshow
    black = walls[0]
    assert black.argv[:4] == ("qdbus6", "org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell.evaluateScript")
    assert 'd.wallpaperPlugin = "org.kde.color"' in black.argv[-1] and '"Color", "0,0,0"' in black.argv[-1]
    assert 'd.wallpaperPlugin = "org.kde.image"' in black.restore[-1] and black.reversible
    assert sum("your own wallpaper" in n and "kept" in n for n in plan.notes) == 2

    module = KdeModule()
    plan, result, checks = run(module, ctx, NO_LOOK)
    assert result.status == "completed" and all(c.ok for c in checks)
    assert plasma.desktops["1"] == ["org.kde.color", "", "0,0,0"]
    assert not [x for x in module.plan(ctx, NO_LOOK).actions if x.id.startswith("kde:wallpaper")]  # idempotent
    back = module.rollback(ctx, read_journal(ctx.paths.journal_file("test-run")))
    assert back.status == "completed" and plasma.desktops["1"][0] == "org.kde.image"


def test_wallpaper_unreadable_or_no_dbus_tool_is_never_guessed(make_ctx, tmp_path):
    ctx, runner, _ = setup(make_ctx, tmp_path, programs=QDBUS)
    FakePlasma({}, ok=False).attach(runner)
    plan = KdeModule().plan(ctx, NO_LOOK)
    assert not [x for x in plan.actions if x.id.startswith("kde:wallpaper")]
    note = next(n for n in plan.notes if n.startswith("wallpaper:"))
    assert "plasmashell could not be read" in note and "Plain Color" in note
    ctx, _, _ = setup(make_ctx, tmp_path)
    assert any("no D-Bus tool" in n for n in KdeModule().plan(ctx, NO_LOOK).notes)


def test_wallpaper_through_gdbus_and_file_mode(make_ctx, tmp_path):
    ctx, runner, _ = setup(make_ctx, tmp_path, programs={"gdbus": "/usr/bin/gdbus"})

    def gdbus(argv):
        if "linop|" in argv[-1]:
            return Result(argv, 0, "('linop|7|org.kde.image||\\n',)\n")
        return Result(argv, 0, "('',)\n")

    runner.on(["gdbus"], prefix=True, respond=gdbus)
    black = by_id(KdeModule().plan(ctx, NO_LOOK))["kde:wallpaper:7"]
    assert black.argv[:9] == ("gdbus", "call", "--session", "--dest", "org.kde.plasmashell", "--object-path",
                              "/PlasmaShell", "--method", "org.kde.PlasmaShell.evaluateScript")
    assert black.check == ()  # gdbus wraps the answer: no read-back check

    image = tmp_path / "wall.jpg"
    image.write_bytes(b"jpg")
    ctx, _, _ = setup(make_ctx, tmp_path, profile=f'[wallpaper]\nmode = "file"\nfile = "{image}"\n',
                      programs={"plasma-apply-wallpaperimage": "/usr/bin/plasma-apply-wallpaperimage", **QDBUS})
    assert by_id(KdeModule().plan(ctx, NO_LOOK))["kde:wallpaper"].argv == ("plasma-apply-wallpaperimage", str(image))


def test_dbus_text_parses_gdbus_tuples():
    assert kde.dbus_text("gdbus", "('a\\nb',)\n") == "a\nb"
    assert kde.dbus_text("qdbus6", "a\nb\n") == "a\nb\n"


def test_dolphin_preferences_and_ctrl_d_report(make_ctx, tmp_path, isolated_home):
    from fai_linop.core.log import needs_attention, short_note

    view = str(isolated_home / ".local/share/dolphin/view_properties/global/.directory")
    store = FakeKConfig({(view, ("Dolphin",), "ViewMode"): "1", ("dolphinrc", ("ContentDisplay",),
                                                                  "DirectorySizeMode"): "None"})
    ctx, _, _ = setup(make_ctx, tmp_path, store=store, programs={"dolphin": "/usr/bin/dolphin"})
    plan = KdeModule().plan(ctx, {**NO_LOOK, "shortcuts": True})
    a = by_id(plan)
    mode = a["kde:files:.directory:Dolphin:ViewMode"]
    assert mode.argv == ("kwriteconfig6", "--file", view, "--group", "Dolphin", "--key", "ViewMode", "0")
    assert mode.restore[-1] == "1"
    assert "kde:files:.directory:Dolphin:PreviewsShown" not in a  # missing = Dolphin's default true
    assert a["kde:files:dolphinrc:ContentDisplay:DirectorySizeMode"].argv[-1] == "ContentCount"
    report = [n for n in plan.notes if "Ctrl+D" in n]
    assert len(report) == 1 and needs_attention(short_note(report[0])) and "skipped" in short_note(report[0])
    assert not any("dolphinui.rc" in " ".join(x.argv) for x in plan.actions)  # kxmlgui XML is never edited
    assert not any("nautilus" in " ".join(x.argv).casefold() for x in plan.actions if x.kind == "package")

    ctx, _, _ = setup(make_ctx, tmp_path)
    plan = KdeModule().plan(ctx, {**NO_LOOK, "shortcuts": True})
    assert not [x for x in plan.actions if x.id.startswith("kde:files:")]
    assert any("Dolphin is absent" in n for n in plan.notes) and not any("Ctrl+D" in n for n in plan.notes)


def test_night_light_always_on_is_switched_to_sunset_to_sunrise(make_ctx, tmp_path):
    """Owner 2026-12-13: KDE night light from sunset to sunrise, not always on; the old mode is journaled."""
    store = FakeKConfig({("kwinrc", ("NightColor",), "Mode"): "Constant"})
    ctx, _, store = setup(make_ctx, tmp_path, store=store, programs=QDBUS)
    ctx.runner.on(["qdbus6", "org.kde.KWin", "/KWin", "org.kde.KWin.reconfigure"])
    module = KdeModule()
    plan = module.plan(ctx, NO_LOOK)
    mode = by_id(plan)["kde:habit:kwinrc:NightColor:Mode"]
    assert mode.argv == (*NOTIFY, "--group", "NightColor", "--key", "Mode", "Automatic")
    assert mode.restore[-1] == "Constant" and mode.description == "Night light from sunset to sunrise"
    assert not any("location" in " ".join(x.argv).casefold() for x in plan.actions)  # no location key written
    result = module.apply(ctx, plan)
    assert result.status == "completed"
    assert store.values[("kwinrc", ("NightColor",), "Mode")] == "Automatic"
    assert "kde:habit:kwinrc:NightColor:Mode" not in by_id(module.plan(ctx, NO_LOOK))  # idempotent
    back = module.rollback(ctx, read_journal(ctx.paths.journal_file("test-run")))
    assert back.status == "completed" and store.values == {("kwinrc", ("NightColor",), "Mode"): "Constant"}
