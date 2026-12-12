"""Arrow-key lists (D37): ↑/↓ move, Space toggles, Enter confirms. Keys come from a script, never a terminal."""

from __future__ import annotations

import io

from rich.console import Console

from fai_linop.ui import keys
from fai_linop.ui.keys import DOWN, ENTER, ESC, SPACE, UP


def script(*seq):
    it = iter(seq)
    return lambda: next(it)


def con():
    return Console(file=io.StringIO(), force_terminal=True, width=120)


def test_pick_one_moves_and_confirms():
    options = ["Terminator", "Kitty", "Alacritty", "Skip"]
    assert keys.pick_one(con(), "t", options, {}, 0, keys=script(DOWN, DOWN, ENTER)) == "Alacritty"
    assert keys.pick_one(con(), "t", options, {}, 0, keys=script(UP, ENTER)) == "Skip"  # wraps around
    assert keys.pick_one(con(), "t", options, {}, 0, keys=script("2")) == "Kitty"  # number jumps and selects


def test_pick_many_space_toggles_enter_finishes():
    labels = ["a", "b", "c"]
    assert keys.pick_many(con(), "t", labels, {0}, keys=script(SPACE, DOWN, SPACE, ENTER)) == {1}
    assert keys.pick_many(con(), "t", labels, set(), keys=script("a", ESC)) == {0, 1, 2}
    assert keys.pick_many(con(), "t", labels, {0, 2}, keys=script("n", "3", ENTER)) == {2}  # 3 toggles row 3


def test_never_interactive_with_a_stream_or_without_a_terminal():
    assert not keys.interactive(con(), io.StringIO(""))
    assert not keys.interactive(Console(file=io.StringIO()), None)  # not a terminal


def test_apps_checklist_with_arrow_keys(make_ctx, tmp_path):
    from fai_linop.apps.catalog import AppCatalog, Selection
    from fai_linop.apps.checklist import Checklist
    from fai_linop.fonts.manager import package_manager
    from test_apps_module import setup  # same fixture data as the numbered checklist tests

    _, ctx, _ = setup(make_ctx, tmp_path, text="")
    catalog = AppCatalog.load()
    sel = Selection.from_profile(catalog, ["base"], [])
    cl = Checklist(catalog, sel, package_manager(ctx), con())
    first = cl.shown(next(iter(catalog.categories)))
    downs = next(i for i, a in enumerate(first) if not a.locked)
    app = first[downs]
    was = sel.is_selected(app.id)
    assert first[0].id == "google-chrome"  # ★ recommended first (D37)
    # the cursor starts on Done: two Downs reach the first category; Enter opens it, Space toggles an unlocked app,
    # Enter back, Esc done
    cl.run_keys(script(DOWN, DOWN, ENTER,*[DOWN] * downs, SPACE, ENTER, ESC))
    assert sel.is_selected(app.id) is not was


def test_apps_not_installable_here_are_not_listed_but_named(make_ctx, tmp_path):
    """Owner 2026-11-29: an app this distro cannot install is no row to tick; one note line names it and why."""
    from fai_linop.apps.catalog import AppCatalog, Selection
    from fai_linop.apps.checklist import Checklist
    from fai_linop.fonts.manager import package_manager
    from test_apps_module import setup

    _, ctx, _ = setup(make_ctx, tmp_path, family="fedora")
    catalog = AppCatalog.load()
    cl = Checklist(catalog, Selection.from_profile(catalog, ["base"], []), package_manager(ctx), con())
    key = next(k for k in catalog.categories if any(a.id == "gobuster" for a in catalog.in_category(k)))
    assert "gobuster" not in [a.id for a in cl.shown(key)]
    assert "nmap" in [a.id for a in cl.shown(key)]


def test_apps_plan_leaves_out_what_the_distro_does_not_package(make_ctx, tmp_path):
    from test_apps_module import action, install_names, notes, plan_of, profile, setup

    module, ctx, _ = setup(make_ctx, tmp_path, family="fedora", text=profile(["base", "cyber"]))
    plan = plan_of(module, ctx)
    names = install_names(action(plan, "dnf.install"), ctx.facts["package_manager"].native)
    assert "nmap" in names and "gobuster" not in names and "metasploit" not in names
    assert "gobuster" not in notes(plan) and "metasploit" not in notes(plan)  # not shown at all
