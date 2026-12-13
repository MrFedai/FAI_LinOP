"""The recommended settings set (D39 / D26): data/recommended.toml + core/recommended.py."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from fai_linop.core.profile import Profile
from fai_linop.core.recommended import (
    NOT_ASKED,
    apply_recommended,
    load,
    recommended_selection,
    recommended_state,
)
from fai_linop.core.registry import DEFERRED
from fai_linop.optimize.catalog import items_for

ROOT = Path(__file__).resolve().parents[2]
ON = {"system.base", "apps.install", "terminal.terminator", "terminal.zsh", "optimize.steps",
      "optimize.cleanup"}
OFF = {"terminal.kitty", "terminal.alacritty", "terminal.gnome_terminal", "terminal.fish", "terminal.bash",
       "terminal.starship", "debloat.gnome", "hardware.drivers", "security.blackarch",
       "optimize.snapshot"}  # snapshot off since v4.4.0 (K-1)


def empty(tmp_path) -> Profile:
    return Profile.load(tmp_path / "profile.toml")


def test_a_empty_profile_gets_the_full_set(tmp_path):
    p = empty(tmp_path)
    apply_recommended(p, "desktop.gnome")
    for module_id in ON | {"desktop.gnome"}:
        assert p.module_enabled(module_id), module_id
    for module_id in OFF | {"desktop.kde", "desktop.xfce"}:
        assert p.get("modules", module_id) is False, module_id
    assert p.get("terminal", "emulator") == "terminator"
    assert p.get("shell", "name") == "zsh"
    assert p.get("shell", "ohmyzsh") is True and p.get("shell", "zsh_theme") == "agnoster"  # K-3
    assert p.get("shell", "starship") is False
    assert p.get("packages", "groups") == ["base", "recommended"] and p.get("packages", "extra") == []
    assert p.section("debloat.gnome") == {}  # K-8: the list opens with its recommended entries (default_selection)
    for item in items_for("optimize.steps"):
        assert p.get("optimize.steps", item.id) is item.default
    assert recommended_state(p, "desktop.gnome") == "match"
    assert recommended_state(p, "desktop.kde") == "differs"


def test_fresh_profile_drops_the_module_sections_and_keeps_the_rest(tmp_path):
    from fai_linop.core.recommended import fresh_profile

    text = ('[terminal]\nemulator = "kitty"\nkitty_theme = "dracula"\n\n'
            '["desktop.gnome"]\nclipboard_indicator = false\n\n[wallpaper]\nmode = "file"\n')
    saved = Profile(tmp_path / "p.toml", text)
    scratch = fresh_profile(saved, {"terminal", "desktop.gnome"}, "desktop.gnome")
    assert scratch.get("terminal", "emulator") == "terminator" and scratch.get("terminal", "kitty_theme") is None
    assert scratch.section("desktop.gnome") == {} and scratch.get("wallpaper", "mode") == "file"
    assert recommended_state(scratch, "desktop.gnome") == "match"
    assert saved.dumps() == text  # the saved profile object is not changed


def test_b_no_one_way_step(tmp_path):
    p = empty(tmp_path)
    apply_recommended(p, "desktop.gnome")
    assert not p.module_enabled("optimize.snapshot")
    # Oh-My-Zsh is in the set and not ONE-WAY since K-6 (its clone: test_zsh)
    assert p.get("shell", "ohmyzsh") is True and p.setting("shell", "zsh_theme") == "agnoster"
    assert p.module_enabled("security.blackarch") is False
    assert "security.blackarch" in recommended_selection("desktop.gnome")
    assert not recommended_selection("desktop.gnome")["security.blackarch"]


def test_c_deferred_never_on_and_untouched(tmp_path):
    sel = recommended_selection("desktop.gnome")
    assert not any(sel.get(m) for m in DEFERRED)
    assert not (set(sel) & (set(DEFERRED) | NOT_ASKED))
    p = empty(tmp_path)
    for module_id in (*DEFERRED, *NOT_ASKED):
        p.set("modules", module_id, True)
    apply_recommended(p, "desktop.gnome")
    for module_id in (*DEFERRED, *NOT_ASKED):
        assert p.get("modules", module_id) is True, module_id
    assert recommended_state(p, "desktop.gnome") == "match"


def test_d_owner_profile_differs_and_file_unchanged(tmp_path):
    src = ROOT / "profiles" / "mrfedai.toml"
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    copy = tmp_path / "mrfedai.toml"
    copy.write_bytes(src.read_bytes())
    p = Profile.load(copy)
    assert p.get("shell", "ohmyzsh") is True
    assert recommended_state(p, "desktop.gnome") == "differs"
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before


def test_d2_older_profile_without_oh_my_zsh_differs_and_keeps_its_keys(tmp_path):
    """K-3: ohmyzsh = false (theme agnoster) reads as none -> [~]; applying the set writes both keys."""
    path = tmp_path / "profile.toml"
    path.write_text('[shell]\nname = "zsh"\nohmyzsh = false\nzsh_theme = "agnoster"\n', encoding="utf-8")
    p = Profile.load(path)
    assert p.setting("shell", "zsh_theme") == "none"
    apply_recommended(p, "desktop.gnome")
    p.set("shell", "ohmyzsh", False)  # only the Oh-My-Zsh answer differs from the set
    assert recommended_state(p, "desktop.gnome") == "differs"
    apply_recommended(p, "desktop.gnome")
    assert recommended_state(p, "desktop.gnome") == "match"
    p.set("modules", "optimize.snapshot", True)
    assert recommended_state(p, "desktop.gnome") == "differs"
    p.set("modules", "optimize.snapshot", False)
    assert recommended_state(p, "desktop.gnome") == "match"
    p.save()
    again = Profile.load(path)
    assert again.get("shell", "ohmyzsh") is True and again.get("shell", "zsh_theme") == "agnoster"


def test_e_desktop_choice():
    kde = recommended_selection("desktop.kde")
    assert kde["desktop.kde"] and not kde["desktop.gnome"] and not kde["desktop.xfce"]
    none = recommended_selection(None)
    assert not any(none[m] for m in ("desktop.gnome", "desktop.kde", "desktop.xfce"))


def test_f_applicable_filters():
    sel = recommended_selection("desktop.gnome", applicable={"system.base", "desktop.gnome"})
    assert set(sel) == {"system.base", "desktop.gnome"}
    assert "security.blackarch" not in recommended_selection("desktop.gnome", applicable=ON)


def test_f2_state_ignores_inapplicable(tmp_path):
    p = empty(tmp_path)
    apply_recommended(p, "desktop.gnome", applicable=ON | {"desktop.gnome"})
    assert p.get("modules", "security.blackarch") is None
    assert recommended_state(p, "desktop.gnome", applicable=ON | {"desktop.gnome"}) == "match"


def test_g_other_keys_untouched(tmp_path):
    p = empty(tmp_path)
    p.set("display", "layout", "x")
    p.set("wallpaper", "mode", "file")
    p.set("approved_repos", "aur", True)
    p.set("shell", "zsh_plugins", ["git"])
    p.set("fonts", "sans", ["Foo"])
    before = {s: dict(p.section(s)) for s in ("display", "wallpaper", "approved_repos", "fonts")}
    plugins = p.get("shell", "zsh_plugins")
    apply_recommended(p, "desktop.gnome")
    assert {s: dict(p.section(s)) for s in before} == before
    assert p.get("shell", "zsh_plugins") == plugins  # zsh_theme is part of the set since K-3


def test_h_template_lists_the_same_modules():
    text = (ROOT / "fai_linop" / "data" / "profile.template.toml").read_text(encoding="utf-8")
    block = text.split("# Recommended set", 1)[1].split("[modules]", 1)[0]
    on_text, off_text = block.split("off =", 1)
    on_text = on_text.split("on =", 1)[1]
    off_text = off_text.split("Answers:", 1)[0]
    ids = re.compile(r"[a-z]+\.[a-z_]+")
    spec = load()["modules"]
    assert set(ids.findall(on_text)) == set(spec["on"])
    assert set(ids.findall(off_text)) == set(spec["off"])
