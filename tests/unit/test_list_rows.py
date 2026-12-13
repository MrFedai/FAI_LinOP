"""Checklist rows (owner 2026-12-12): one terminal line per row at 80 columns, level colours from one place, a
one-line echo after the list, Esc goes back and never quits, the debloat number = the rows listed."""

from __future__ import annotations

import io

import pytest
from rich.console import Console, Group
from rich.text import Text

from fai_linop.optimize.catalog import SHORT_MAX, TITLE_MAX, items_for
from fai_linop.ui import keys
from fai_linop.ui.keys import DOWN, ENTER, ESC, SPACE

WIDTH = 80


def script(*seq):
    it = iter(seq)
    return lambda: next(it)


def lines_at(width: int, rows: list[Text]) -> list[str]:
    out = Console(file=io.StringIO(), force_terminal=False, width=width, highlight=False)
    out.print(Group(*rows))
    return out.file.getvalue().splitlines()  # type: ignore[attr-defined]


def assert_one_line_each(choices: list[keys.Choice]) -> None:
    widths = keys.columns(choices)
    for active in (False, True):  # the cursor row too
        rows = [keys.choice_line(c, i % 2 == 0, widths, active and i == 0) for i, c in enumerate(choices)]
        shown = lines_at(WIDTH, rows)
        assert len(shown) == len(choices), "\n".join(shown)  # no row wraps onto a second line
        assert all(len(s) <= WIDTH for s in shown)


# ------------------------------------------------------------------ (1) one line at 80 columns
@pytest.mark.parametrize("module_id", ["optimize.steps", "optimize.cleanup"])
def test_optimize_and_cleanup_rows_fit_80_columns_without_cutting(module_id):
    items = items_for(module_id)
    choices = [keys.Choice(i.title, i.short, i.level) for i in items]
    assert_one_line_each(choices)
    shown = lines_at(WIDTH, [keys.choice_line(c, True, keys.columns(choices), False) for c in choices])
    assert not any("…" in s for s in shown)  # the data fits: nothing is cut
    assert all(len(i.title) <= TITLE_MAX and len(i.short) <= SHORT_MAX for i in items)


def test_debloat_rows_fit_80_columns():
    from fai_linop.debloat.gnome import catalogue

    assert_one_line_each([keys.Choice(pid, desc) for pid, desc in catalogue()])


def test_every_application_category_fits_80_columns(make_ctx, tmp_path):
    from fai_linop.apps.catalog import AppCatalog, Selection
    from fai_linop.apps.checklist import Checklist
    from fai_linop.fonts.manager import package_manager
    from test_apps_module import setup

    _, ctx, _ = setup(make_ctx, tmp_path, text="")
    catalog = AppCatalog.load()
    cl = Checklist(catalog, Selection.from_profile(catalog, ["base"], []), package_manager(ctx), Console())
    for key in catalog.categories:
        apps = cl.shown(key)
        if apps:
            assert_one_line_each([cl.choice(a) for a in apps])


def test_a_too_long_note_is_cut_with_an_ellipsis():
    choice = keys.Choice("Name", "word " * 40, "safe")
    (shown,) = lines_at(WIDTH, [keys.choice_line(choice, True, keys.columns([choice]), False)])
    assert shown.endswith("…") and len(shown) == WIDTH


# ------------------------------------------------------------------ (2) colours: one place, three levels
def styles_of(row: Text) -> dict[str, str]:
    """plain text of each span -> its style."""
    return {row.plain[s.start:s.end].strip(): str(s.style) for s in row.spans}


def test_levels_have_three_colours_name_bold_note_dim():
    assert keys.LEVEL_STYLES["safe"] == "green"
    assert keys.LEVEL_STYLES["recommended"] == "cyan"
    assert keys.LEVEL_STYLES["advanced"] == "yellow"
    choices = [keys.Choice("A", "does a", "safe"), keys.Choice("B", "does b", "recommended"),
               keys.Choice("C", "does c", "advanced")]
    widths = keys.columns(choices)
    for choice in choices:
        body, _ = keys.choice_text(choice, False, widths)
        st = styles_of(body)
        assert st[choice.tag] == keys.LEVEL_STYLES[choice.tag]
        assert st[choice.name] == "bold" and st[choice.note] == "dim"


def test_ticked_and_unticked_marks_look_different():
    on, off = keys.mark(True), keys.mark(False)
    assert on.plain == "[x]" and off.plain == "[ ]" and on.style != off.style
    assert on.style == "bold green" and off.style == "dim"


def test_the_cursor_does_not_reverse_the_level_tag():
    choice = keys.Choice("Auto-nice daemon", "lowers background task priority", "advanced")
    row = keys.choice_line(choice, False, keys.columns([choice]), True)
    reversed_text = "".join(row.plain[s.start:s.end] for s in row.spans if "reverse" in str(s.style))
    assert "Auto-nice daemon" in reversed_text and "advanced" not in reversed_text


# ------------------------------------------------------------------ (3) the echo: one short line
def echo(verbose: bool) -> str:
    out = Console(file=io.StringIO(), force_terminal=False, width=WIDTH)
    keys.pick_many(out, "Optimize", [keys.Choice(n) for n in ("a", "b", "c")], {0, 1}, keys=script(ENTER),
                   verbose=verbose)
    return out.file.getvalue()  # type: ignore[attr-defined]


def test_after_the_list_one_line_names_only_with_v():
    assert echo(False).strip().splitlines()[-1] == "Optimize 2 of 3 selected"
    assert echo(True).strip().splitlines()[-1] == "Optimize 2 of 3 selected: a, b"


# ------------------------------------------------------------------ (4) Esc goes back, keeps the selection
def test_esc_in_a_list_goes_back_with_the_ticks():
    out = Console(file=io.StringIO(), width=WIDTH)
    assert keys.pick_many(out, "t", ["a", "b"], {0}, keys=script(DOWN, SPACE, ESC)) == {0, 1}


def test_esc_in_a_single_pick_keeps_the_answer():
    out = Console(file=io.StringIO(), width=WIDTH)
    assert keys.pick_one(out, "t", ["Zsh", "Fish", "Bash"], {}, 1, keys=script(DOWN, ESC)) == "Fish"


def test_two_esc_then_arrow_keys_are_read_apart():
    assert keys._SEQUENCES["\x1b"] == ESC and keys._SEQUENCES["\x1b[A"] == keys.UP


# ------------------------------------------------------------------ (5) debloat: the number = the rows listed
def test_debloat_row_counts_the_listed_apps_not_the_catalogue(make_ctx, tmp_path):
    from test_debloat import m9_ctx
    from test_overview_screen import modules, row

    from fai_linop.debloat.gnome import GnomeDebloatModule, candidates, catalogue
    from fai_linop.ui.menu import ConsoleUI
    from fai_linop.ui.overview import Overview

    ctx, _ = m9_ctx(make_ctx, tmp_path, installed={"gnome-tour", "seahorse", "gnome-maps"},
                    profile='[modules]\n"debloat.gnome" = true\n\n'
                            '["debloat.gnome"]\nremove = ["gnome-maps", "epiphany"]\n')  # saved: not read (K-8)
    listed = candidates(ctx)
    assert len(listed) == 3 and len(catalogue()) == 13
    ov = Overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO()), [*modules(), GnomeDebloatModule()])
    ov.prepare()
    # the recommended entries listed here (seahorse is not one); epiphany is not installed: neither counted nor shown
    assert ov.status(row(ov, "Remove apps")) == "2/3"
    assert "/13" not in ov.text(row(ov, "Remove apps"))
