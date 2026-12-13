"""V411 403 + 408 / owner 2026-12-11: the one "recommended" preset, the three-state category box (↑/↓ and numbered), the ``default = true`` data
field (Google Chrome) and the security.tools categories as Cybersecurity apps (D38 h). FakeRunner + tmp_path only."""

from __future__ import annotations

import io
import re

import pytest
from rich.console import Console

from fai_linop.apps.catalog import BASE, PACKAGE_GROUPS, RECOMMENDED, AppCatalog, Selection
from fai_linop.apps.checklist import Checklist
from fai_linop.fonts.manager import package_manager
from fai_linop.security.tools import load_categories
from fai_linop.ui.keys import DOWN, ENTER, ESC, SPACE
from test_apps_module import ids, notes, plan_of, profile, setup

FIRST = "essential"  # the first category row; the cursor starts on it
NO_SELECTION = "[modules]\n"  # a profile without packages.groups / packages.extra


def script(*seq):
    it = iter(seq)
    return lambda: next(it)


@pytest.fixture
def catalog():
    return AppCatalog.load()


def checklist(make_ctx, tmp_path, catalog, *, stream=None, family="arch"):
    _, ctx, _ = setup(make_ctx, tmp_path, family=family)
    console = Console(file=io.StringIO(), force_terminal=stream is None, width=140)
    sel = Selection.from_profile(catalog, ["base"], [])
    return Checklist(catalog, sel, package_manager(ctx), console, stream), sel


def text(cl):
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", cl.console.file.getvalue())  # without terminal escapes


# ------------------------------------------------------------------ ↑/↓ (D37)
def test_recommended_ticks_the_eight_apps_then_none(make_ctx, tmp_path, catalog):
    cl, sel = checklist(make_ctx, tmp_path, catalog)
    cl.run_keys(script(DOWN, SPACE, ESC))  # from Done down to the one preset row
    assert sel.preset_state(catalog) == "all" and len(catalog.preset(RECOMMENDED)) == 8
    assert "timeshift" not in catalog.preset(RECOMMENDED)  # unstarred again (v4.4.0 K-1)
    assert sel.apps == set(catalog.preset(BASE)) | set(catalog.preset(RECOMMENDED))
    screen = text(cl)
    assert "[x] ★ recommended (8 apps)" in screen
    assert "preset" not in screen and not [g for g in PACKAGE_GROUPS if f" {g} (" in screen]
    cl.run_keys(script(DOWN, SPACE, ESC))
    assert sel.preset_state(catalog) == "none"
    assert all(sel.is_selected(a) for a in catalog.preset(BASE))  # base stays


def test_category_space_ticks_the_whole_category_and_base_stays(make_ctx, tmp_path, catalog):
    cl, sel = checklist(make_ctx, tmp_path, catalog)
    shown = cl.shown(FIRST)
    assert cl.category_state(FIRST) == "some"  # base apps are always selected
    cl.run_keys(script(DOWN, DOWN, SPACE, ESC))
    assert cl.category_state(FIRST) == "all" and all(sel.is_selected(a.id) for a in shown)
    assert f"{len(shown)}/{len(shown)}" in text(cl) and "[x] Essential" in text(cl)
    cl.run_keys(script(DOWN, DOWN, SPACE, ESC))
    locked = [a for a in shown if a.locked]
    assert locked and all(sel.is_selected(a.id) for a in locked)
    assert not [a for a in shown if not a.locked and sel.is_selected(a.id)]


def test_category_enter_opens_the_category_screen(make_ctx, tmp_path, catalog, monkeypatch):
    cl, _ = checklist(make_ctx, tmp_path, catalog)
    opened = []
    monkeypatch.setattr(cl, "category_keys", lambda key, source=None: opened.append(key))
    cl.run_keys(script(DOWN, DOWN, ENTER, ESC))
    assert opened == [FIRST]


def test_done_row_first_cursor_on_it_one_enter_continues(make_ctx, tmp_path, catalog):
    cl, sel = checklist(make_ctx, tmp_path, catalog)
    before = set(sel.apps)
    cl.run_keys(script(ENTER))
    assert sel.apps == before
    rows = [r for r in text(cl).splitlines() if "Done — continue" in r or "★ recommended" in r]
    assert rows[0].lstrip().startswith("❯") and "Done" in rows[0]  # the cursor is on Done, which is the first row


def test_cursor_returns_to_the_opened_category(make_ctx, tmp_path, catalog, monkeypatch):
    cl, _ = checklist(make_ctx, tmp_path, catalog)
    monkeypatch.setattr(cl, "category_keys", lambda key, source=None: None)
    cl.run_keys(script(DOWN, DOWN, ENTER, ESC))
    assert any("❯" in r and cl.catalog.categories[FIRST] in r for r in text(cl).splitlines())


def test_key_help_names_the_category_box(make_ctx, tmp_path, catalog):
    cl, _ = checklist(make_ctx, tmp_path, catalog)
    cl.run_keys(script(ESC))
    assert "Space tick category · Enter open" in text(cl) and "Esc back · Ctrl+C quit" in text(cl)


# ------------------------------------------------------------------ numbered (LINOP_NUMBERED / no terminal)
def test_numbered_r_and_t_category(make_ctx, tmp_path, catalog):
    cl, sel = checklist(make_ctx, tmp_path, catalog, stream=io.StringIO("r\n\n"))
    cl.run()
    assert sel.preset_state(catalog) == "all" and "recommended: selected" in text(cl)
    assert "[ ] ★ recommended (8 apps)" in text(cl) and "r = recommended" in text(cl)
    assert not [g for g in PACKAGE_GROUPS if f" {g} (" in text(cl)] and "p all" not in text(cl)
    cl, sel = checklist(make_ctx, tmp_path, catalog, stream=io.StringIO("t 1\n\n"))
    cl.run()
    assert cl.category_state(FIRST) == "all" and "all selected" in text(cl)
    cl, sel = checklist(make_ctx, tmp_path, catalog, stream=io.StringIO("t 1\nt 1\n\n"))
    cl.run()
    assert cl.category_state(FIRST) == "some" and all(sel.is_selected(a) for a in catalog.preset(BASE))


# ------------------------------------------------------------------ default = true (Chrome)
def test_default_app_is_a_data_field_not_base(catalog):
    defaults = [a for a in catalog.apps.values() if a.default]
    assert [a.id for a in defaults] == ["google-chrome"] and not defaults[0].locked
    sel = Selection.from_profile(catalog, ["base"], ["google-chrome"])
    sel.toggle(catalog.apps["google-chrome"])
    assert not sel.is_selected("google-chrome")  # removable


def test_default_app_is_ticked_without_a_saved_selection(make_ctx, tmp_path, catalog):
    module, ctx, _ = setup(make_ctx, tmp_path, text=NO_SELECTION)
    assert module.selection(ctx, module.default_answers(ctx), catalog).is_selected("google-chrome")


def test_a_saved_selection_wins_over_the_default(make_ctx, tmp_path, catalog):
    module, ctx, _ = setup(make_ctx, tmp_path, text=profile(["base"]))
    assert not module.selection(ctx, module.default_answers(ctx), catalog).is_selected("google-chrome")


def test_default_chrome_without_the_flathub_yes_is_reported_not_installed(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, family="debian", text=NO_SELECTION)
    plan = plan_of(module, ctx)
    assert "flatpak.install" not in ids(plan) and "repo.flathub" not in ids(plan)
    assert "skipped: Flathub not approved" in notes(plan) and "com.google.Chrome" in notes(plan)


# ------------------------------------------------------------------ security.tools → Cybersecurity (408)
def test_every_security_tool_is_a_cybersecurity_app_exactly_once(catalog):
    owners: dict[str, list[str]] = {}
    for app in catalog.apps.values():
        for pid in app.packages:
            owners.setdefault(pid, []).append(app.id)
    for category in load_categories().values():
        for tool in category.tools:
            assert len(owners.get(tool, [])) == 1, tool
            app = catalog.apps[owners[tool][0]]
            assert app.category == "cyber", tool
    assert catalog.problems() == []


def test_new_security_apps_are_unticked(make_ctx, tmp_path, catalog):
    module, ctx, _ = setup(make_ctx, tmp_path, text=NO_SELECTION)
    sel = module.selection(ctx, module.default_answers(ctx), catalog)
    tools = {t for c in load_categories().values() for t in c.tools}
    assert not [t for t in tools if t in catalog.apps and sel.is_selected(t)]
    added = ("tcpdump", "nethogs", "whois", "dnsutils", "sleuthkit", "binwalk", "testdisk", "gdb", "clamav",
             "rkhunter", "firejail", "lynis", "kismet", "arch-audit", "debsecan", "theharvester")
    assert all(catalog.apps[t].optional and not catalog.apps[t].groups for t in added)
