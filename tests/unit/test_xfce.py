"""XFCE adapter (DSK-027, DSK-029/030/031 on XFCE): xfconf-query command sequences, conflicts never overwritten
silently, uninitialised trees left alone, theme with the D35 fallback, solid-black wallpaper, verify, rollback."""

from __future__ import annotations

from fai_linop.core.journal import read_journal
from fai_linop.core.runner import Result
from fai_linop.desktop import xfce
from fai_linop.desktop.xfce import XfceModule
from fai_linop.detect.session import Session
from fai_linop.fonts.manager import font_steps, write_file
from m5kit import context, run, runner_for

PROGRAMS = {"xfconf-query": "/usr/bin/xfconf-query", "gsettings": "/usr/bin/gsettings"}
READY = {"/xfwm4/custom/override": "true", "/commands/custom/override": "true",
         "/xfwm4/custom/<Alt>F4": "close_window_key", "/xfwm4/custom/<Alt>Tab": "cycle_windows_key",
         "/xfwm4/custom/<Alt><Shift>Tab": "cycle_reverse_windows_key", "/commands/custom/Super_L": "xfce4-appfinder"}
BACKDROP = "/backdrop/screen0/monitorHDMI-1/workspace0"


class FakeXfconf:
    """xfconf-query against an in-memory store: {channel: {property: str | list[str]}}."""

    def __init__(self, channels=None):
        self.channels: dict[str, dict[str, object]] = {k: dict(v) for k, v in (channels or {}).items()}

    def __call__(self, argv):
        args = list(argv[1:])
        channel = args[args.index("-c") + 1]
        props = self.channels.get(channel)
        if "-l" in args:
            if props is None:
                return Result(argv, 1, "", f'Channel "{channel}" does not exist\n')
            if "-v" in args:
                return Result(argv, 0, "".join(f"{p}  {v}\n" for p, v in sorted(props.items())))
            return Result(argv, 0, "".join(f"{p}\n" for p in sorted(props)))
        prop = args[args.index("-p") + 1]
        if "-r" in args or "-s" in args:
            props = self.channels.setdefault(channel, {})
        props = props if props is not None else {}
        if "-r" in args:
            props.pop(prop, None)
            return Result(argv, 0)
        if "-s" in args:
            values = [args[i + 1] for i, a in enumerate(args) if a == "-s"]
            props[prop] = values if len(values) > 1 else values[0]
            return Result(argv, 0)
        if prop not in props:
            return Result(argv, 1, "", f'Property "{prop}" does not exist on channel "{channel}".\n')
        value = props[prop]
        if isinstance(value, list):
            return Result(argv, 0, f"Value is an array with {len(value)} items:\n\n" + "".join(f"{v}\n" for v in value))
        return Result(argv, 0, f"{value}\n")


def setup(make_ctx, tmp_path, *, family="arch", desktop="xfce", shortcuts=None, xsettings=None, desktop_props=None,
          programs=None, installed=(), profile="", dry_run=False, scheme="default"):
    runner = runner_for(family, programs={**PROGRAMS, **(programs or {})}, installed=installed)
    channels = {"xsettings": xsettings or {}}
    if shortcuts is not None:
        channels["xfce4-keyboard-shortcuts"] = shortcuts
    if desktop_props is not None:
        channels["xfce4-desktop"] = desktop_props
    store = FakeXfconf(channels)
    runner.on(["xfconf-query"], prefix=True, respond=store)
    gs = {"color-scheme": f"'{scheme}'"}

    def gsettings(argv):
        bare = argv[2:] if argv[:2] == ("sudo", "--") else argv
        if bare[1] == "set":
            gs[bare[3]] = f"'{bare[4]}'"
        return Result(argv, 0, gs.get(bare[3], "''") + "\n")

    runner.on(["gsettings"], prefix=True, respond=gsettings)
    ctx = context(make_ctx, tmp_path, family=family, runner=runner, profile=profile, dry_run=dry_run)
    ctx.facts["system"].session = Session(desktop=desktop, desktop_raw="XFCE")
    return ctx, runner, store


def by_id(plan):
    return {a.id: a for a in plan.actions}


# gno.conf's GNOME habits as Xfce already has them after a run (D40)
HABITS = {"xfwm4": {"/general/button_layout": "|C", "/general/easy_click": "Alt"},
          "keyboards": {"/Default/Numlock": "true", "/Default/RestoreNumlock": "true"}}
HABIT_XSETTINGS = {"/Gtk/DecorationLayout": ":close", "/Xft/Antialias": "1", "/Xft/RGBA": "none", "/Xft/Hinting": "1",
                   "/Xft/HintStyle": "hintslight", "/Gtk/EnableAnimations": "false"}


def fonts_ready(ctx):
    """gno.conf's fonts already handled by an earlier run: FAI_LinOP's fontconfig file is in place (K-2)."""
    steps = font_steps(ctx, ["configs/gno.conf"])
    if steps.file is not None:
        assert write_file(ctx, "earlier-run", steps.file.change).ok


ANSWERS = {"theme": "dark", "shortcuts": True, "replace_conflicts": False}
SC = "xfce4-keyboard-shortcuts"


def test_needs_a_running_xfce_session(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path, desktop="kde")
    assert "Xfce session" in XfceModule().validate(ctx, ANSWERS)[0].message
    ctx, _, _ = setup(make_ctx, tmp_path, programs={"xfconf-query": ""})
    assert "xfconf-query not found" in XfceModule().validate(ctx, ANSWERS)[0].message


def test_shortcut_commands(make_ctx, tmp_path):
    ctx, runner, _ = setup(make_ctx, tmp_path, shortcuts=READY)
    plan = XfceModule().plan(ctx, ANSWERS)
    actions = by_id(plan)
    close = actions["xfce:shortcut:close-window"]
    assert close.argv == ("xfconf-query", "-c", SC, "-p", "/xfwm4/custom/<Alt>w", "-n", "-t", "string", "-s",
                          "close_window_key")
    assert close.restore == ("xfconf-query", "-c", SC, "-p", "/xfwm4/custom/<Alt>w", "-r")
    assert actions["xfce:shortcut:launch-terminal"].argv[4:] == ("/commands/custom/<Alt>Return", "-n", "-t",
                                                                 "string", "-s", "terminator")
    assert actions["xfce:shortcut:launch-browser"].argv[-1] == "exo-open --launch WebBrowser"
    assert actions["xfce:shortcut:move-to-workspace-1"].argv[4] == "/xfwm4/custom/<Super>1"
    assert actions["xfce:shortcut:lock-screen"].argv[-1] == "xflock4"
    for already in ("switch-windows", "switch-windows-backward", "launcher"):
        assert f"xfce:shortcut:{already}" not in actions  # idempotent
    for native in ("volume-up", "brightness-down", "focus-left"):
        assert f"xfce:shortcut:{native}" not in actions
    assert any("focus-left: xfwm4 has no directional focus action" in n for n in plan.notes)
    assert any("volume-up: the XFCE PulseAudio panel plugin" in n for n in plan.notes)
    assert all(not c.mutating for c in runner.calls)


def test_conflict_kept_without_confirmation(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path, shortcuts={**READY, "/commands/custom/<Alt>w": "mousepad"})
    plan = XfceModule().plan(ctx, ANSWERS)
    assert "xfce:shortcut:close-window" not in by_id(plan)
    assert any("Alt+W is already used by commands 'mousepad'" in n and "kept" in n for n in plan.notes)


def test_conflict_replaced_with_confirmation(make_ctx, tmp_path):
    shortcuts = {**READY, "/commands/custom/<Alt>w": "mousepad", "/xfwm4/custom/<Alt>t": "tile_up_key"}
    ctx, _, _ = setup(make_ctx, tmp_path, shortcuts=shortcuts)
    plan = XfceModule().plan(ctx, {**ANSWERS, "replace_conflicts": True})
    ids = [a.id for a in plan.actions]
    unbind = plan.actions[ids.index("xfce:unbind:/commands/custom/<Alt>w")]
    assert unbind.argv[-1] == "-r" and unbind.restore[-1] == "mousepad"
    assert ids.index("xfce:unbind:/commands/custom/<Alt>w") < ids.index("xfce:shortcut:close-window")
    # Alt+T held by an xfwm4 action, screenshot is a command: the other tree's property is removed first
    assert "xfce:unbind:/xfwm4/custom/<Alt>t" in ids


def test_same_tree_conflict_overwrites_the_property_with_its_old_value_journaled(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path, shortcuts={**READY, "/xfwm4/custom/<Alt>W": "maximize_window_key"})
    plan = XfceModule().plan(ctx, {**ANSWERS, "replace_conflicts": True})
    close = by_id(plan)["xfce:shortcut:close-window"]
    assert close.argv[4] == "/xfwm4/custom/<Alt>W" and close.previous == "maximize_window_key"
    assert close.restore[-2:] == ("-s", "maximize_window_key")


def test_uninitialised_trees_are_not_touched(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path, shortcuts={"/xfwm4/custom/<Alt>F4": "close_window_key"})
    plan = XfceModule().plan(ctx, ANSWERS)
    assert not [a for a in plan.actions if a.id.startswith("xfce:shortcut:")]
    assert sum("has not initialised" in n for n in plan.notes) == 2
    ctx, _, _ = setup(make_ctx, tmp_path, shortcuts=None)
    assert any("not readable" in n for n in XfceModule().plan(ctx, ANSWERS).notes)


def test_theme_uses_adw_gtk3_on_arch_and_installs_it(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path, xsettings={"/Net/ThemeName": "Adwaita"})
    actions = by_id(XfceModule().plan(ctx, {**ANSWERS, "shortcuts": False}))
    assert any(a.kind == "package" for a in actions.values())
    theme = actions["xfce:xsettings:/Net/ThemeName"]
    assert theme.argv[-1] == "adw-gtk3-dark" and theme.restore[-2:] == ("-s", "Adwaita")
    assert actions["xfce:xsettings:/Gtk/CursorThemeSize"].argv[-3:] == ("int", "-s", "24")
    assert actions["xfce:xsettings:/Gtk/FontName"].argv[-1] == "Adwaita Sans 11"
    assert actions["gsettings:color-scheme"].argv == ("gsettings", "set", "org.gnome.desktop.interface",
                                                      "color-scheme", "prefer-dark")


def test_theme_falls_back_to_builtin_adwaita_where_adw_is_not_packaged(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path, family="debian")
    plan = XfceModule().plan(ctx, {**ANSWERS, "theme": "light", "shortcuts": False})
    actions = by_id(plan)
    assert actions["xfce:xsettings:/Net/ThemeName"].argv[-1] == "Adwaita"
    assert not any("adw-gtk" in " ".join(a.argv) for a in plan.actions if a.kind == "package")  # fonts may install
    assert any("built-in Adwaita" in n for n in plan.notes)
    assert "gsettings:color-scheme" not in actions  # light = 'default' already


def test_theme_already_set_is_idempotent(make_ctx, tmp_path):
    xs = {"/Net/ThemeName": "adw-gtk3-dark", "/Net/IconThemeName": "Adwaita", "/Gtk/CursorThemeName": "default",
          "/Gtk/CursorThemeSize": "24", "/Gtk/FontName": "Adwaita Sans 11", "/Gtk/MonospaceFontName": "JetBrains Mono 11"}
    ctx, _, store = setup(make_ctx, tmp_path, xsettings={**xs, **HABIT_XSETTINGS},
                          installed=["adw-gtk-theme", "ttf-jetbrains-mono"], scheme="prefer-dark")
    store.channels.update({k: dict(v) for k, v in HABITS.items()})
    fonts_ready(ctx)
    plan = XfceModule().plan(ctx, {**ANSWERS, "shortcuts": False})
    assert plan.empty


def test_look_installs_the_gno_conf_fonts_itself(make_ctx, tmp_path):
    """K-2: the look sets Adwaita Sans / JetBrains Mono, so Xfce installs them where packaged (no Fonts question)."""
    ctx, _, _ = setup(make_ctx, tmp_path)
    plan = XfceModule().plan(ctx, {**ANSWERS, "shortcuts": False})
    assert [a.id for a in plan.actions][-2:] == ["file:50-linop-fallback.conf", "fc-cache"]
    assert any("ttf-jetbrains-mono" in a.argv for a in plan.actions if a.kind == "package")
    notes = "\n".join(str(n) for n in plan.notes)
    assert "gno.conf · font JetBrains Mono: native" in notes and "gno.conf · font Adwaita Sans: fallback" in notes
    keep = XfceModule().plan(ctx, {**ANSWERS, "theme": "keep", "shortcuts": False})
    assert not any(a.id in ("file:50-linop-fallback.conf", "fc-cache") for a in keep.actions)


def test_wallpaper_solid_black_by_default_and_file_mode(make_ctx, tmp_path):
    props = {f"{BACKDROP}/last-image": "/usr/share/backgrounds/xfce/xfce-blue.jpg", f"{BACKDROP}/image-style": "5",
             f"{BACKDROP}/rgba1": ["0.1", "0.2", "0.3", "1.0"]}
    ctx, _, _ = setup(make_ctx, tmp_path, desktop_props=props)
    actions = by_id(XfceModule().plan(ctx, {**ANSWERS, "theme": "keep", "shortcuts": False}))
    assert actions[f"xfce:wallpaper:{BACKDROP}/image-style"].argv[-1] == "0"
    assert actions[f"xfce:wallpaper:{BACKDROP}/color-style"].restore[-1] == "-r"
    rgba = actions[f"xfce:wallpaper:{BACKDROP}/rgba1"]
    assert rgba.argv.count("double") == 4 and rgba.argv[-1] == "1.000000" and rgba.argv[-5] == "0.000000"
    assert rgba.restore.count("double") == 4 and "0.3" in rgba.restore

    image = tmp_path / "wall.jpg"
    image.write_bytes(b"jpg")
    ctx, _, _ = setup(make_ctx, tmp_path, desktop_props=props,
                      profile=f'[wallpaper]\nmode = "file"\nfile = "{image}"\n')
    actions = by_id(XfceModule().plan(ctx, {**ANSWERS, "theme": "keep", "shortcuts": False}))
    assert actions[f"xfce:wallpaper:{BACKDROP}/last-image"].argv[-1] == str(image)
    assert f"xfce:wallpaper:{BACKDROP}/image-style" not in actions  # already 5 (zoomed)


def test_wallpaper_own_picture_in_home_is_kept(make_ctx, tmp_path, monkeypatch):
    """D18 on XFCE (owner 2026-12-13): a picture inside the home directory is the user's own and stays; a picture
    that ships with the system is the distribution default and becomes solid black; `mode = "file"` still wins."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mine = f"{tmp_path}/Pictures/me.jpg"
    other = "/backdrop/screen0/monitorDP-1/workspace0"
    answers = {**ANSWERS, "theme": "keep", "shortcuts": False}
    props = {f"{BACKDROP}/last-image": mine, f"{BACKDROP}/image-style": "5"}
    ctx, _, _ = setup(make_ctx, tmp_path, desktop_props=props)
    plan = XfceModule().plan(ctx, answers)
    assert not [a for a in plan.actions if a.id.startswith("xfce:wallpaper:")]
    assert "wallpaper: kept (yours)" in [str(n) for n in plan.notes]

    mixed = {**props, f"{other}/last-image": "/usr/share/backgrounds/xfce/xfce-x.svg", f"{other}/image-style": "5"}
    ctx, _, _ = setup(make_ctx, tmp_path, desktop_props=mixed)
    plan = XfceModule().plan(ctx, answers)
    ids = [a.id for a in plan.actions if a.id.startswith("xfce:wallpaper:")]
    assert ids and all(other in i for i in ids)  # only the monitor that still shows the system picture
    assert any("kept (yours) on 1 of 2 backdrops" in str(n) for n in plan.notes)

    image = tmp_path / "wall.jpg"
    image.write_bytes(b"jpg")
    ctx, _, _ = setup(make_ctx, tmp_path, desktop_props=props, profile=f'[wallpaper]\nmode = "file"\nfile = "{image}"\n')
    actions = by_id(XfceModule().plan(ctx, answers))
    assert actions[f"xfce:wallpaper:{BACKDROP}/last-image"].argv[-1] == str(image)  # an explicit profile picture wins


def test_wallpaper_own_solid_colour_is_kept(make_ctx, tmp_path):
    """A backdrop without a picture whose colour the user chose is kept; without a chosen colour, or once it is
    black, nothing is the user's own: the default colour becomes black and a black backdrop plans no step."""
    answers = {**ANSWERS, "theme": "keep", "shortcuts": False}
    system = "/usr/share/backgrounds/xfce/xfce-x.svg"

    def wallpaper_steps(props):
        ctx, _, _ = setup(make_ctx, tmp_path, desktop_props=props)
        plan = XfceModule().plan(ctx, answers)
        return [a.id for a in plan.actions if a.id.startswith("xfce:wallpaper:")], [str(n) for n in plan.notes]

    chosen = {f"{BACKDROP}/last-image": system, f"{BACKDROP}/image-style": "0", f"{BACKDROP}/color-style": "0",
              f"{BACKDROP}/rgba1": ["0.1", "0.2", "0.3", "1.0"]}
    steps, notes = wallpaper_steps(chosen)
    assert not steps and "wallpaper: kept (yours)" in notes

    no_colour = {k: v for k, v in chosen.items() if not k.endswith("/rgba1")}
    steps, notes = wallpaper_steps(no_colour)
    assert steps == [f"xfce:wallpaper:{BACKDROP}/rgba1"] and "wallpaper: kept (yours)" not in notes

    black = {**chosen, f"{BACKDROP}/rgba1": ["0.0", "0.0", "0.0", "1.0"]}
    steps, notes = wallpaper_steps(black)
    assert not steps and "wallpaper: kept (yours)" not in notes  # FAI_LinOP's own black: idempotent, not "yours"


def test_no_backdrop_yet_is_reported(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path)
    plan = XfceModule().plan(ctx, {**ANSWERS, "theme": "keep", "shortcuts": False})
    assert not [a for a in plan.actions if a.id.startswith("xfce:wallpaper:")]
    assert any("xfdesktop has not written" in n for n in plan.notes)


def test_apply_verify_rollback(make_ctx, tmp_path):
    props = {f"{BACKDROP}/last-image": "x.jpg", f"{BACKDROP}/rgba1": ["0.1", "0.2", "0.3", "1.0"]}
    ctx, _, store = setup(make_ctx, tmp_path, shortcuts=dict(READY), xsettings={"/Net/ThemeName": "Adwaita"},
                          desktop_props=props, installed=["adw-gtk-theme", "ttf-jetbrains-mono"])
    before = {k: dict(v) for k, v in store.channels.items()}
    module = XfceModule()
    plan, result, checks = run(module, ctx, ANSWERS)
    assert result.status == "completed", result.messages
    assert checks and all(c.ok for c in checks), [c for c in checks if not c.ok]
    assert store.channels[SC]["/xfwm4/custom/<Alt>w"] == "close_window_key"
    assert store.channels["xfce4-desktop"][f"{BACKDROP}/rgba1"] == ["0.000000", "0.000000", "0.000000", "1.000000"]
    assert module.plan(ctx, ANSWERS).empty  # idempotent

    entries = read_journal(ctx.paths.journal_file("test-run"))
    back = module.rollback(ctx, entries)
    assert back.status == "completed", back.messages
    assert {k: v for k, v in store.channels.items() if v} == before  # a channel emptied by rollback stays listed


def test_dry_run_changes_nothing(make_ctx, tmp_path):
    ctx, runner, store = setup(make_ctx, tmp_path, shortcuts=dict(READY), dry_run=True)
    before = {k: dict(v) for k, v in store.channels.items()}
    plan, _, checks = run(XfceModule(), ctx, ANSWERS)
    assert plan.actions and checks == []
    assert all(not c.executed for c in runner.calls if c.mutating)
    assert store.channels == before


def test_parse_helpers():
    lines = ["/commands/custom/<Alt>F2          xfce4-appfinder --collapsed", "/xfwm4/custom/override   true"]
    assert xfce.parse_shortcuts(lines) == {"/commands/custom/<Alt>F2": "xfce4-appfinder --collapsed",
                                           "/xfwm4/custom/override": "true"}
    assert xfce.parse_rgba("Value is an array with 2 items:\n\n0.5\n1.000000\n") == ["0.5", "1.000000"]
    assert xfce.parse_rgba(None) is None and xfce.parse_rgba("5") is None


# ------------------------------------------------------------------ GNOME habits (D40)
NO_LOOK = {**ANSWERS, "theme": "keep", "shortcuts": False}


def test_habits_come_from_gno_conf_as_xfconf_steps(make_ctx, tmp_path):
    from fai_linop.core.log import needs_attention, short_note

    ctx, runner, _ = setup(make_ctx, tmp_path, xsettings={"/Xft/HintStyle": "hintfull"})
    plan = XfceModule().plan(ctx, NO_LOOK)  # "keep" holds back colours only, not the habits
    actions = by_id(plan)
    layout = actions["xfce:habit:xfwm4/general/button_layout"]
    assert layout.argv == ("xfconf-query", "-c", "xfwm4", "-p", "/general/button_layout", "-n", "-t", "string", "-s",
                           "|C")  # gno.conf appmenu:close -> close only, on the right
    assert layout.restore == ("xfconf-query", "-c", "xfwm4", "-p", "/general/button_layout", "-r")
    assert actions["xfce:habit:xfwm4/general/easy_click"].argv[-1] == "Alt"
    assert actions["xfce:habit:xsettings/Gtk/DecorationLayout"].argv[-1] == ":close"
    assert actions["xfce:habit:xsettings/Xft/RGBA"].argv[-1] == "none"  # grayscale
    hint = actions["xfce:habit:xsettings/Xft/HintStyle"]
    assert hint.argv[-1] == "hintslight" and hint.restore[-2:] == ("-s", "hintfull") and hint.previous == "hintfull"
    assert actions["xfce:habit:xsettings/Xft/Antialias"].argv[-3:] == ("int", "-s", "1")
    assert actions["xfce:habit:xsettings/Gtk/EnableAnimations"].argv[-3:] == ("bool", "-s", "false")
    assert actions["xfce:habit:keyboards/Default/Numlock"].argv[-3:] == ("bool", "-s", "true")
    assert actions["xfce:habit:keyboards/Default/RestoreNumlock"].argv[-1] == "true"
    # the two GNOME habits Xfce cannot do: one attention line each, never silent
    right_click = [n for n in plan.notes if "right-click" in n]
    night = [n for n in plan.notes if "night light" in n]
    assert len(right_click) == 1 and needs_attention(short_note(right_click[0]))
    assert "cannot minimize" in short_note(right_click[0])
    assert len(night) == 1 and needs_attention(short_note(night[0])) and "not available" in short_note(night[0])
    assert "3700 K" in night[0] and "redshift" in night[0]
    assert not any("redshift" in " ".join(a.argv) for a in plan.actions)
    assert all(not c.mutating for c in runner.calls)


def test_habit_rollback_restores_the_previous_values(make_ctx, tmp_path):
    ctx, _, store = setup(make_ctx, tmp_path)
    store.channels["xfwm4"] = {"/general/button_layout": "O|SHMC", "/general/easy_click": "Alt"}
    module = XfceModule()
    plan, result, checks = run(module, ctx, NO_LOOK)
    assert result.status == "completed" and all(c.ok for c in checks)
    assert store.channels["xfwm4"]["/general/button_layout"] == "|C"
    assert "xfce:habit:xfwm4/general/easy_click" not in by_id(plan)  # already Alt
    assert not [a for a in module.plan(ctx, NO_LOOK).actions if a.id.startswith("xfce:habit:")]  # idempotent
    back = module.rollback(ctx, read_journal(ctx.paths.journal_file("test-run")))
    assert back.status == "completed", back.messages
    assert store.channels["xfwm4"] == {"/general/button_layout": "O|SHMC", "/general/easy_click": "Alt"}
    assert not store.channels["keyboards"] and "/Gtk/EnableAnimations" not in store.channels["xsettings"]


THUNAR_PROGRAMS = {"thunar": "/usr/bin/thunar", "pgrep": "/usr/bin/pgrep"}


def test_thunar_absent_has_no_step_only_a_note(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path)
    plan = XfceModule().plan(ctx, {**NO_LOOK, "shortcuts": True})
    assert not [a for a in plan.actions if "thunar" in a.id or a.id.startswith("xfce:files:")]
    assert any("Thunar is absent" in n for n in plan.notes)


def test_thunar_preferences_from_gno_conf(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path, programs=THUNAR_PROGRAMS)
    ctx.runner.on(["pgrep", "-x", "thunar"], returncode=1)
    plan = XfceModule().plan(ctx, NO_LOOK)
    actions = by_id(plan)
    assert actions["xfce:files:thunar/default-view"].argv[-1] == "ThunarIconView"
    assert actions["xfce:files:thunar/misc-thumbnail-mode"].argv[-1] == "THUNAR_THUMBNAIL_MODE_ALWAYS"
    assert actions["xfce:files:thunar/misc-folder-item-count"].argv[-1] == "THUNAR_FOLDER_ITEM_COUNT_ALWAYS"
    assert actions["xfce:files:thunar/misc-recursive-search"].argv[-1] == "THUNAR_RECURSIVE_SEARCH_ALWAYS"
    assert any("show-create-link" in n and "not mapped" in n for n in plan.notes)
    assert "file:Thunar-accels.scm" not in actions  # shortcuts off: no Ctrl+D


def test_thunar_ctrl_d_conflict_with_add_bookmark_is_kept(make_ctx, tmp_path):
    ctx, _, _ = setup(make_ctx, tmp_path, programs=THUNAR_PROGRAMS)
    ctx.runner.on(["pgrep", "-x", "thunar"], returncode=1)
    plan = XfceModule().plan(ctx, {**NO_LOOK, "shortcuts": True})
    assert "file:Thunar-accels.scm" not in by_id(plan)
    assert any("Ctrl+D is already used by Thunar sendto-shortcuts" in n and "kept" in n for n in plan.notes)


def test_thunar_ctrl_d_replaced_after_yes_idempotent_and_rolled_back(make_ctx, tmp_path, isolated_home):
    accels = isolated_home / ".config/Thunar/accels.scm"
    accels.parent.mkdir(parents=True)
    original = ('; thunar GtkAccelMap rc-file         -*- scheme -*-\n'
                '; (gtk_accel_path "<Actions>/ThunarActionManager/move-to-trash" "")\n'
                '; (gtk_accel_path "<Actions>/ThunarShortcutsPane/sendto-shortcuts" "<Primary>D")\n'
                '(gtk_accel_path "<Actions>/ThunarWindow/close-tab" "<Primary>w")\n')
    accels.write_text(original)
    ctx, runner, _ = setup(make_ctx, tmp_path, programs=THUNAR_PROGRAMS)
    runner.on(["pgrep", "-x", "thunar"], stdout="1234\n")
    runner.on(["thunar", "-q"])
    module = XfceModule()
    answers = {**NO_LOOK, "shortcuts": True, "replace_conflicts": True}
    plan = module.plan(ctx, answers)
    ids = [a.id for a in plan.actions]
    assert ids.index("xfce:thunar-quit") < ids.index("file:Thunar-accels.scm")  # quit first: Thunar saves on exit
    text = by_id(plan)["file:Thunar-accels.scm"].change.new.decode()
    assert '(gtk_accel_path "<Actions>/ThunarActionManager/move-to-trash" "<Primary>d")' in text
    assert '(gtk_accel_path "<Actions>/ThunarShortcutsPane/sendto-shortcuts" "")' in text
    assert '(gtk_accel_path "<Actions>/ThunarWindow/close-tab" "<Primary>w")' in text  # the user's own line stays
    assert text.startswith("; thunar GtkAccelMap rc-file")

    result = module.apply(ctx, plan)
    assert result.status == "completed", result.messages
    assert "move-to-trash\" \"<Primary>d\")" in accels.read_text()
    again = module.plan(ctx, answers)
    assert "file:Thunar-accels.scm" not in by_id(again) and "xfce:thunar-quit" not in by_id(again)  # idempotent

    back = module.rollback(ctx, read_journal(ctx.paths.journal_file("test-run")))
    assert back.status in ("completed", "partial"), back.messages
    assert accels.read_text() == original


def test_parse_and_set_accels():
    text = '; (gtk_accel_path "<A>/x" "")\n(gtk_accel_path "<A>/y" "<Primary>y")\n'
    assert xfce.parse_accels(text) == {"<A>/x": ("", False), "<A>/y": ("<Primary>y", True)}
    out = xfce.set_accels(text, {"<A>/x": "<Primary>d", "<A>/z": ""})
    assert out == '(gtk_accel_path "<A>/x" "<Primary>d")\n(gtk_accel_path "<A>/y" "<Primary>y")\n' \
                  '(gtk_accel_path "<A>/z" "")\n'
