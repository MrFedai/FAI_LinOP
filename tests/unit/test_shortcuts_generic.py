"""Generic / unknown desktop (DSK-028): correct manual instructions, nothing changed, never a crash."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fai_linop.core.registry import default_registry
from fai_linop.desktop.generic import GenericDesktopModule
from fai_linop.detect.session import detect_session


def ctx_for(make_ctx, env, profile=""):
    ctx = make_ctx(profile_text=profile)
    ctx.facts["system"] = SimpleNamespace(session=detect_session(env))
    return ctx


@pytest.mark.parametrize("env", [{"XDG_CURRENT_DESKTOP": "X-Cinnamon"}, {"XDG_CURRENT_DESKTOP": "MATE"},
                                 {"XDG_CURRENT_DESKTOP": "Enlightenment"}, {"XDG_CURRENT_DESKTOP": "sway"}])
def test_unknown_desktops_get_manual_steps(make_ctx, env):
    module = GenericDesktopModule()
    ctx = ctx_for(make_ctx, env)
    assert module.validate(ctx, {}) == []
    plan = module.plan(ctx, {})
    texts = [a.description for a in plan.actions]
    assert all(a.kind == "manual" and not a.mutating and not a.argv for a in plan.actions)
    assert "Shortcut Alt+W: close window" in " ".join(texts)
    assert any(t.startswith("Shortcut Alt+Return: start terminator") for t in texts)
    assert any("adw-gtk3-dark" in t for t in texts) and any("QT_QPA_PLATFORMTHEME=gtk3" in t for t in texts)
    assert any("EDID identity" in t for t in texts) and any("solid black" in t for t in texts)


def test_known_desktop_locations_are_named(make_ctx):
    plan = GenericDesktopModule().plan(ctx_for(make_ctx, {"XDG_CURRENT_DESKTOP": "X-Cinnamon"}), {})
    assert any("System Settings → Keyboard → Shortcuts" in a.description for a in plan.actions)
    plan = GenericDesktopModule().plan(ctx_for(make_ctx, {"XDG_CURRENT_DESKTOP": "Enlightenment"}), {})
    assert any("your desktop's keyboard-shortcut settings" in a.description for a in plan.actions)


@pytest.mark.parametrize(("env", "word"), [({"XDG_CURRENT_DESKTOP": "GNOME"}, "own module"),
                                           ({"XDG_CURRENT_DESKTOP": "KDE"}, "own module"),
                                           ({}, "no desktop session")])
def test_adapted_or_missing_desktop_is_blocked_not_crashed(make_ctx, env, word):
    problems = GenericDesktopModule().validate(ctx_for(make_ctx, env), {})
    assert problems and problems[0].blocking and word in problems[0].message


def test_apply_only_prints_and_light_mode_and_file_wallpaper(make_ctx):
    profile = '[theme]\nmode = "light"\n[wallpaper]\nmode = "file"\nfile = "~/Pictures/wallp/a.jpg"\n'
    ctx = ctx_for(make_ctx, {"XDG_CURRENT_DESKTOP": "LXQt"}, profile)
    module = GenericDesktopModule()
    plan = module.plan(ctx, {})
    texts = " ".join(a.description for a in plan.actions)
    assert "GTK theme adw-gtk3 " in texts and "a.jpg" in texts and "lxqt-config-globalkeyshortcuts" in texts
    result = module.apply(ctx, plan)
    assert result.done == [a.id for a in plan.actions] and not ctx.runner.calls
    assert "nothing on the system was changed" in result.messages[0]


def test_generated_desktop_modules_are_registered():
    registry = default_registry()
    for mid in ("desktop.kde", "desktop.xfce", "desktop.generic"):
        module = registry.get(mid)
        assert module is not None and module.menu == "desktop"
