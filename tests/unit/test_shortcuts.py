"""Portable shortcut model (DSK-029): chord converters, the model against BOTH native files (never modified, D8),
profile overrides, conflict helpers (DSK-030) and the shared setting steps."""

from __future__ import annotations

import hashlib

import pytest

from fai_linop.core.profile import Profile
from fai_linop.core.runner import FakeRunner
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED
from fai_linop.desktop import shortcuts as S

GNO = S.GNO_CONF.read_text(encoding="utf-8")
HYPR = S.HYPRLAND_CONF.read_text(encoding="utf-8")
TASK_ACTIONS = {"close-window", "launch-terminal", "launch-file-manager", "launcher", "launch-browser",
                "switch-to-workspace-1", "move-to-workspace-1", "switch-windows", "focus-left", "screenshot",
                "volume-up", "volume-down", "brightness-up", "brightness-down", "lock-screen", "log-out"}


@pytest.fixture(scope="module")
def model():
    return S.load_model()


def hypr_index():
    out: dict[str, list[str]] = {}
    for b in S.hyprland_bindings(HYPR):
        out.setdefault(b.action, []).append(b.chord)
    return out


# ------------------------------------------------------------------ converters
@pytest.mark.parametrize(("accel", "portable"), [
    ("<Alt>w", "Alt+W"), ("<Shift><Alt>Tab", "Alt+Shift+Tab"), ("<Super>1", "Super+1"),
    ("<Alt>Return", "Alt+Return"), ("<Shift><Alt>minus", "Alt+Shift+Minus"), ("<Control><Alt>t", "Ctrl+Alt+T"),
    ("<Primary>q", "Ctrl+Q"), ("", ""),
])
def test_from_gnome(accel, portable):
    assert S.from_gnome(accel) == portable


@pytest.mark.parametrize(("mods", "key", "portable"), [
    ("ALT", "RETURN", "Alt+Return"), ("ALT SHIFT", "1", "Alt+Shift+1"), ("ALT", "left", "Alt+Left"),
    ("", "XF86AudioRaiseVolume", "XF86AudioRaiseVolume"), ("ALT", "", "Alt"), ("SUPER_SHIFT", "s", "Super+Shift+S"),
])
def test_from_hyprland(mods, key, portable):
    assert S.from_hyprland(mods, key) == portable


@pytest.mark.parametrize(("portable", "kde", "xfce"), [
    ("Alt+W", "Alt+W", "<Alt>w"), ("Super+1", "Meta+1", "<Super>1"), ("Alt+Shift+Tab", "Alt+Shift+Tab",
                                                                       "<Alt><Shift>Tab"),
    ("Super", "Meta", "Super_L"), ("XF86AudioRaiseVolume", "Volume Up", "XF86AudioRaiseVolume"),
    ("XF86MonBrightnessDown", "Monitor Brightness Down", "XF86MonBrightnessDown"), ("Ctrl+Alt+Minus", "Ctrl+Alt+-",
                                                                                  "<Primary><Alt>minus"),
])
def test_kde_and_xfce_round_trip(portable, kde, xfce):
    assert S.to_kde(portable) == kde and S.from_kde(kde) == portable
    assert S.to_xfce(portable) == xfce and S.from_xfce(xfce) == portable


def test_kde_and_xfce_parsers_normalise():
    assert S.from_kde("Meta+Ctrl+Left") == "Super+Ctrl+Left"
    assert S.from_kde("none") == "" and S.from_kde("") == "" and S.from_kde("Hyper+X") == ""
    assert S.from_xfce("<Control><Alt>Delete") == "Ctrl+Alt+Delete"
    assert S.from_xfce("<Alt><Shift>ISO_Left_Tab") == "Alt+Shift+Tab"
    assert S.from_xfce("<Alt>W") == S.from_xfce("<Alt>w") == "Alt+W"


def test_parse_chord_rejects_bad_input():
    for bad in ("", "Alt+", "Hyper+W", "+W"):
        with pytest.raises(ValueError):
            S.parse_chord(bad)
    assert S.normal("shift+alt+tab") == ""  # modifiers are case-sensitive portable names
    assert S.normal("Shift+Alt+Tab") == "Alt+Shift+Tab"


# ------------------------------------------------------------------ the model against both native files (D34f)
def test_model_covers_the_task_actions(model):
    ids = {b.id for b in model}
    assert TASK_ACTIONS <= ids
    assert len(ids) == len(model)


def test_every_gnome_reference_matches_gno_conf(model):
    gnome = S.gnome_bindings(GNO)
    for b in model:
        if not b.gnome:
            continue
        assert b.gnome in gnome, f"{b.id}: {b.gnome} not in gno.conf"
        assert gnome[b.gnome][0] == (b.gnome_keys or b.keys), b.id
        assert not b.gnome_keys, f"{b.id}: GNOME is primary (D12): keys must be gno.conf's chord"


def test_every_hyprland_reference_matches_hyprland_conf(model):
    hypr = hypr_index()
    for b in model:
        if not b.hyprland:
            continue
        assert b.hyprland in hypr, f"{b.id}: '{b.hyprland}' not bound in hyprland.conf"
        assert (b.hyprland_keys or b.keys) in hypr[b.hyprland], f"{b.id}: {hypr[b.hyprland]}"


def test_keys_follow_the_source_rule(model):
    """keys = gno.conf's chord when GNOME binds it, else Hyprland's, else an explained origin."""
    for b in model:
        if b.hyprland and not b.gnome and not b.origin:
            assert not b.hyprland_keys, b.id
        if b.hyprland_keys or not (b.gnome or b.hyprland):
            assert b.gnome or b.origin, f"{b.id}: a chord that differs from both files needs an origin"


def test_owner_core_shortcuts_are_in_both_files(model):
    by_id = {b.id: b for b in model}
    for bid in ("close-window", "launch-terminal", "launch-browser", "launch-file-manager", "log-out"):
        assert by_id[bid].gnome and by_id[bid].hyprland, bid
    assert by_id["close-window"].keys == "Alt+W"


def test_launcher_commands_agree_with_both_files(model):
    by_id = {b.id: b for b in model}
    variables = S.hyprland_variables(HYPR)
    custom0 = "org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0"
    assert by_id["launch-terminal"].command == variables["terminal"] == S.gnome_value(GNO, f"{custom0}:command")
    assert by_id["launch-browser"].role == "browser" and by_id["launch-file-manager"].role == "file-manager"


def test_every_binding_has_kde_and_xfce_decisions(model):
    for b in model:
        assert b.kde is not None or b.launcher, b.id
        assert b.xfce, b.id


def test_reading_the_model_never_writes_the_native_files(model):
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (S.GNO_CONF, S.HYPRLAND_CONF)}
    S.load_model()
    S.gnome_bindings(S.GNO_CONF.read_text())
    S.hyprland_bindings(S.HYPRLAND_CONF.read_text())
    assert before == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in before}


def test_hyprland_parser_skips_mouse_and_resolves_mods():
    text = "$mainMod = ALT # comment\nbind = $mainMod, W, killactive,\nbindm = $mainMod, mouse:272, movewindow\n" \
           "bind = $mainMod, mouse_down, workspace, e+1\nbind = $mainMod, P, exec,shutdown now\n"
    binds = S.hyprland_bindings(text)
    assert [(b.chord, b.action) for b in binds] == [("Alt+W", "killactive"), ("Alt+P", "exec, shutdown now")]


def test_malformed_model_is_rejected(tmp_path):
    bad = tmp_path / "s.toml"
    bad.write_text('[[binding]]\nid = "x"\nkeys = "alt+w"\n')
    with pytest.raises(ValueError, match="canonical"):
        S.load_model(bad)
    bad.write_text('[[binding]]\nid = "x"\nkeys = "Alt+W"\norigin = "o"\n[[binding]]\nid = "x"\nkeys = "Alt+Q"\n'
                   'origin = "o"\n')
    with pytest.raises(ValueError, match="twice"):
        S.load_model(bad)
    bad.write_text('[[binding]]\nid = "x"\nkeys = "Alt+W"\n')
    with pytest.raises(ValueError, match="source"):
        S.load_model(bad)


# ------------------------------------------------------------------ profile overrides
def profile(tmp_path, text):
    path = tmp_path / "p.toml"
    path.write_text(text)
    return Profile.load(path)


def test_profile_overrides_by_id(tmp_path, model):
    p = profile(tmp_path, '[[shortcuts.binding]]\nid = "launch-terminal"\nkeys = "Ctrl+Alt+T"\ncommand = "kitty"\n'
                          '[[shortcuts.binding]]\nid = "nope"\nkeys = "Alt+Q"\n'
                          '[[shortcuts.binding]]\nid = "close-window"\nkeys = "Alt+"\n')
    merged, notes = S.model_for_profile(p, model)
    by_id = {b.id: b for b in merged}
    assert by_id["launch-terminal"].keys == "Ctrl+Alt+T" and by_id["launch-terminal"].command == "kitty"
    assert by_id["launch-terminal"].overridden
    assert by_id["close-window"].keys == "Alt+W"
    assert any("'nope'" in n for n in notes) and any("invalid chord" in n for n in notes)


def test_empty_profile_keeps_the_default_model(tmp_path, model):
    merged, notes = S.model_for_profile(profile(tmp_path, ""), model)
    assert merged == model and notes == []


# ------------------------------------------------------------------ conflicts (DSK-030)
def test_conflicts_exclude_the_bindings_own_action(model):
    close = next(b for b in model if b.id == "close-window")
    owners = S.chord_owners({"kwin/Window Close": ["Alt+F4", "Alt+W"], "app/Other": ["Alt+W"], "x/y": [""]})
    found = S.conflicts_for(close, "kwin/Window Close", owners)
    assert [c.owner for c in found] == ["app/Other"]
    assert "Alt+W is already used by app/Other" in S.conflict_note(found[0])
    assert "replace conflicting shortcuts" in S.conflict_note(found[0])


# ------------------------------------------------------------------ setting steps
def test_setting_handler_journals_and_rollback_restores(make_ctx):
    runner = FakeRunner(programs={"sudo": "/usr/bin/sudo"})
    ctx = make_ctx(runner=runner)
    action = S.setting_action("t:1", "set it", ["tool", "set", "new"], ["tool", "set", "old"], previous="old",
                              target="thing", check=["tool", "get"], expect="new")
    assert S.setting_handler(ctx, "desktop.kde", action).ok
    entries = [{"module": "desktop.kde", "action": "t:1:previous", "kind": "setting", "status": COMPLETED,
                "target": "thing", "restore": ["tool", "set", "old"]}]
    result = S.rollback_settings(ctx, "desktop.kde", entries)
    assert result.status == COMPLETED and runner.calls[-1].argv == ("tool", "set", "old")
    runner.on(["tool", "get"], stdout="new\n")
    assert [c.ok for c in S.verify_settings(ctx, [action])] == [True]


def test_rollback_skips_dry_run_and_foreign_entries(make_ctx):
    runner = FakeRunner()
    ctx = make_ctx(runner=runner)
    entries = [
        {"module": "desktop.kde", "action": "a:previous", "kind": "setting", "status": COMPLETED, "dry_run": True,
         "restore": ["x"]},
        {"module": "desktop.xfce", "action": "b:previous", "kind": "setting", "status": COMPLETED, "restore": ["y"]},
    ]
    assert S.rollback_settings(ctx, "desktop.kde", entries).status == SKIPPED and not runner.calls
    runner.on(["z"], returncode=1)
    failed = S.rollback_settings(ctx, "desktop.kde", [{"module": "desktop.kde", "action": "c:previous",
                                                       "kind": "setting", "status": COMPLETED, "restore": ["z"]}])
    assert failed.status == FAILED
