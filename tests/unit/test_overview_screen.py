"""The overview screen (D39, v4.3.0 #3): ui/overview.py produces the selection only; nothing is written to disk.

Modules here are test doubles with the real module ids (the recommended set in data/recommended.toml names them);
the arrow keys come from a scripted key source, the numbered answers from a stream (ConsoleUI)."""

from __future__ import annotations

import io
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console

from fai_linop.core.module import Module, Plan, Question
from fai_linop.core.recommended import recommended_selection
from fai_linop.core.registry import DEFERRED
from fai_linop.optimize.catalog import items_for
from fai_linop.optimize.snapshot import NOT_INSTALLED
from fai_linop.ui.keys import DOWN, ENTER, ESC, SPACE, UP
from fai_linop.ui.menu import ConsoleUI
from fai_linop.ui.overview import Overview, overview, short_reason


class Fake(Module):
    def plan(self, ctx, answers):  # pragma: no cover - the screen never plans
        return Plan(self.id)


class Base(Fake):
    id, title, order, default_on = "system.base", "Base system", 100, True


class Drivers(Fake):
    id, title, order = "hardware.drivers", "Missing drivers", 120

    def skip_reason(self, ctx):
        return "no missing driver"


class BlackArch(Fake):
    id, title, order = "security.blackarch", "BlackArch", 140

    def skip_reason(self, ctx):
        return "Arch only (pacman repository)"


class Apps(Fake):
    id, title, order, summary = "apps.install", "Applications", 150, "pick by category"

    @property
    def profile_section(self):
        return "packages"

    def questions(self, ctx):
        return [Question("demo", "Add a demo app?", default=False)]


class Group(Fake):
    choice_section = ""
    value = ""

    @property
    def profile_section(self):
        return self.choice_section

    def chosen_answers(self) -> dict[str, Any]:
        return {("emulator" if self.choice_group == "terminal" else "name"): self.value}


class Terminator(Group):
    id, title, order, choice_label, value = "terminal.terminator", "Terminator", 300, "Terminator", "terminator"
    choice_group, choice_section, choice_prompt = "terminal", "terminal", "Which terminal emulator?"


class Kitty(Group):
    id, title, order, choice_label, value = "terminal.kitty", "Kitty", 310, "Kitty", "kitty"
    choice_group, choice_section, choice_prompt = "terminal", "terminal", "Which terminal emulator?"

    def questions(self, ctx):
        return [Question("kitty_theme", "Which Kitty theme?", kind="choice", default="none",
                         choices=("none", "dracula"))]


class Zsh(Group):
    id, title, order, choice_label, value = "terminal.zsh", "Zsh + Oh-My-Zsh", 410, "Zsh", "zsh"
    choice_group, choice_section, choice_prompt = "shell", "shell", "Which shell?"


class Fish(Group):
    id, title, order, choice_label, value = "terminal.fish", "Fish + Starship", 420, "Fish", "fish"
    choice_group, choice_section, choice_prompt = "shell", "shell", "Which shell?"


class Starship(Fake):
    id, title, order = "terminal.starship", "Starship prompt", 435

    def skip_reason(self, ctx):
        picked = ctx.facts.get("choice:shell")
        if picked is None or picked in ("terminal.fish", "terminal.bash"):
            return ""
        return "for Fish / Bash only (Zsh uses its own theme)" if picked else "no shell chosen"


class Kde(Fake):
    id, title, order = "desktop.kde", "KDE Plasma", 420


class Gnome(Fake):
    id, title, order, default_on = "desktop.gnome", "GNOME settings", 500, True

    def questions(self, ctx):
        return [Question("clipboard_indicator", "Add the clipboard history extension?", default=True)]


class Firewall(Fake):  # Deferred (D38 e): never a row, even when a caller passes it in
    id, title, order = "security.firewall", "Firewall", 610


class Fonts(Fake):  # not asked in the flow (K-2): never a row
    id, title, order = "fonts.manager", "Fonts", 200


class Debloat(Fake):
    id, title, order = "debloat.gnome", "GNOME debloat", 750

    def questions(self, ctx):
        return [Question("remove", "Pick GNOME apps to remove", kind="text", default="")]


class Steps(Fake):  # like OptimizeModule: no questions; its steps come from data/optimizations.toml
    id, title, order = "optimize.steps", "System optimisation", 800


class Cleanup(Fake):
    id, title, order = "optimize.cleanup", "System cleanup", 990


class Snapshot(Fake):
    id, title, order = "optimize.snapshot", "System snapshot", 995


CLASSES = (Base, Drivers, BlackArch, Apps, Terminator, Kitty, Zsh, Fish, Starship, Kde, Gnome, Firewall, Fonts,
           Debloat, Steps, Cleanup, Snapshot)
RECOMMENDED = ["system.base", "apps.install", "terminal.terminator", "terminal.zsh", "desktop.gnome",
               "optimize.steps", "optimize.cleanup"]  # optimize.snapshot off since v4.4.0 (K-1)
SAVED = """[modules]
"system.base" = true
"apps.install" = false
"terminal.kitty" = true
"terminal.zsh" = true
"desktop.gnome" = true
"hardware.drivers" = true

[terminal]
emulator = "kitty"
"""


def modules(*swap: type[Module]) -> list[Module]:
    """The fakes; a class in ``swap`` replaces the fake with the same module id."""
    by_id = {cls.id: cls for cls in CLASSES} | {cls.id: cls for cls in swap}
    return sorted((cls() for cls in by_id.values()), key=lambda m: (m.order, m.id))


def context(make_ctx, profile_text=""):
    ctx = make_ctx(profile_text=profile_text)
    ctx.facts["system"] = SimpleNamespace(session=SimpleNamespace(desktop="gnome", desktop_name="GNOME"))
    return ctx


def script(*seq: str):
    it = iter(seq)
    return lambda: next(it)


def screen(ctx, answers="", *swap: type[Module]) -> Overview:
    ov = Overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO(answers)), modules(*swap))
    ov.prepare()
    return ov


def names(ov: Overview) -> list[str]:
    return [r.name for r in ov.rows]


def row(ov: Overview, name: str):
    return next(r for r in ov.rows if r.name == name)


def down_to(ov: Overview, name: str) -> list[str]:
    return [DOWN] * (2 + names(ov).index(name))


def rendered(ov: Overview, cursor: int = 0) -> str:
    out = Console(file=io.StringIO(), force_terminal=False, width=200, highlight=False)
    out.print(ov.render(cursor))
    return out.file.getvalue()  # type: ignore[attr-defined]


def test_a_enter_starts_with_the_opening_ticks(make_ctx):
    ctx = context(make_ctx, SAVED)  # a saved profile: the screen still opens with the recommended set (K-2)
    ov = screen(ctx)
    opening = ov.selected()
    result = overview(ctx, ov.ui, modules(), key_source=script(ENTER))
    assert result.started
    assert result.selected == opening == RECOMMENDED
    assert result.answers["terminal.terminator"] == {"emulator": "terminator"}
    assert result.answers["terminal.zsh"] == {"name": "zsh"}


def test_b_empty_profile_gets_the_recommended_set(make_ctx):
    ctx = context(make_ctx)
    assert not ctx.profile.exists
    ov = screen(ctx)
    assert ov.star() == "match"
    assert "[x] ★ recommended settings" in rendered(ov)
    assert ov.selected() == RECOMMENDED
    on = {m for m, v in recommended_selection("desktop.gnome").items() if v}
    assert set(ov.selected()) == on & set(ov.applicable())
    assert ov.status(row(ov, "Terminal")) == "Terminator" and ov.status(row(ov, "Shell")) == "Zsh"


def test_c_untick_shows_tilde_and_star_space_restores(make_ctx):
    ctx = context(make_ctx)
    ov = screen(ctx)
    ov.toggle(row(ov, "Clean up"))
    assert ov.star() == "differs"
    assert "[~] ★ recommended settings" in rendered(ov)
    assert "optimize.cleanup" not in ov.selected()
    ov.key_source = script(DOWN, SPACE, UP, ENTER)  # ★ row: Space -> recommended; Start
    result = ov.run_keys()
    assert ov.star() == "match" and "[x] ★ recommended settings" in rendered(ov)
    assert result.started and result.selected == RECOMMENDED


def test_d_open_row_changes_answer_and_row_text(make_ctx):
    ctx = context(make_ctx)
    ov = screen(ctx, "2\n\n")  # pick: 2 = Kitty; Kitty theme: Enter keeps "none"
    assert "Terminator" in ov.text(row(ov, "Terminal"))
    ov.key_source = script(*down_to(ov, "Terminal"), ENTER, "q")
    result = ov.run_keys()
    assert not result.started
    assert "Kitty" in ov.text(row(ov, "Terminal")) and "›" in ov.text(row(ov, "Terminal"))
    assert ov.profile.get("terminal", "emulator") == "kitty"
    assert ov.profile.get("terminal", "kitty_theme") == "none"
    assert ov.profile.module_enabled("terminal.kitty") and not ov.profile.module_enabled("terminal.terminator")
    assert "Kitty" in rendered(ov)


def test_d_shell_pick_makes_starship_tickable(make_ctx):
    ctx = context(make_ctx)
    ov = screen(ctx, "2\n")  # Fish
    assert not row(ov, "Starship").tickable
    ov.open(row(ov, "Shell"))
    assert ov.status(row(ov, "Shell")) == "Fish" and row(ov, "Starship").tickable
    ov.toggle(row(ov, "Starship"))
    assert "terminal.starship" in ov.selected() and "terminal.fish" in ov.selected()


def test_e_inapplicable_row_is_dim_not_tickable_with_reason(make_ctx):
    ctx = context(make_ctx, SAVED)  # the profile ticks hardware.drivers: still not selectable here
    ov = screen(ctx)
    drivers = row(ov, "Missing drivers")
    assert not drivers.tickable and names(ov)[-1] in ("Missing drivers", "BlackArch", "Starship")
    ov.toggle(drivers)
    ov.open(drivers)
    assert "hardware.drivers" not in ov.selected()
    text = rendered(ov)
    assert "Missing drivers — no missing driver" in text and "BlackArch — Arch only" in text
    assert "[x] Missing drivers" not in text and "[ ] Missing drivers" not in text


def ctrl_c(*seq: str):
    """The keys, then Ctrl+C (cbreak mode keeps it a KeyboardInterrupt)."""
    it = iter(seq)

    def next_key() -> str:
        for key in it:
            return key
        raise KeyboardInterrupt

    return next_key


@pytest.mark.parametrize("quit_keys", [script(DOWN, DOWN, SPACE, DOWN, SPACE, "q"),
                                       ctrl_c(DOWN, DOWN, SPACE, DOWN, SPACE)], ids=["q", "ctrl-c"])
def test_f_quit_writes_nothing(make_ctx, quit_keys):
    ctx = context(make_ctx, SAVED)
    before = ctx.profile.path.read_bytes()
    result = overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO()), modules(), key_source=quit_keys)
    assert not result.started and result.selected == [] and result.answers == {}
    assert ctx.profile.path.read_bytes() == before
    assert not ctx.profile.dirty and ctx.profile.dumps() == SAVED  # the caller's profile object is untouched too


def test_f_esc_never_quits_the_screen(make_ctx):
    """Owner 2026-12-12: two Esc in a row closed linop; Esc never quits, only Ctrl+C / q do."""
    ctx = context(make_ctx, SAVED)
    ov = screen(ctx)
    ov.key_source = script(ESC, ESC, DOWN, ESC, UP, ENTER)  # Esc on Start, Esc on ★: nothing; Enter starts
    result = ov.run_keys()
    assert result.started
    assert "Esc" not in rendered(ov).splitlines()[-1] and "Ctrl+C quit" in rendered(ov)


def test_f_esc_on_first_run_creates_no_file(make_ctx):
    empty = context(make_ctx)
    overview(empty, ConsoleUI(empty.log, stream=io.StringIO()), modules(), key_source=script("q"))
    assert not empty.profile.path.exists()


def test_g_boxes_are_not_swallowed_as_markup(make_ctx):
    ov = screen(context(make_ctx))
    text = rendered(ov)
    assert "[x] System update" in text
    assert "[ ] Remove apps" in text
    assert "✔ Start — 7 selected" in text


def test_h_numbered_mode_gives_the_same_selection(make_ctx):
    ctx = context(make_ctx, SAVED)
    keyed = overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO()), modules(),
                     key_source=script(DOWN, DOWN, DOWN, SPACE, UP, UP, UP, ENTER))  # Applications off, Start
    numbered = overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO("2\n\n")), modules())  # row 2 = Applications
    assert numbered.started and numbered.selected == keyed.selected
    assert numbered.answers == keyed.answers
    assert "apps.install" not in numbered.selected
    plain = overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO("\n")), modules())  # empty Enter = Start
    assert plain.selected == RECOMMENDED  # the saved Kitty / Applications off are not read (K-2)
    recommended = overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO("r\n\n")), modules())
    assert recommended.selected == RECOMMENDED
    quit_ = overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO("q\n")), modules())
    assert not quit_.started


def test_i_no_deferred_or_unasked_row_and_one_desktop(make_ctx):
    ov = screen(context(make_ctx))
    ids = {m.id for r in ov.rows for m in r.members}
    assert not ids & set(DEFERRED)
    assert "fonts.manager" not in ids and "Firewall" not in names(ov) and "Fonts" not in names(ov)
    assert "desktop.kde" not in ids and "desktop.gnome" in ids  # only the running desktop's row
    assert names(ov)[:9] == ["System update", "Applications", "Terminal", "Shell", "GNOME settings", "Remove apps",
                             "Optimize", "Clean up", "Snapshot"]


def test_j_selected_count(make_ctx):
    ctx = context(make_ctx)
    ov = screen(ctx)
    assert "Start — 7 selected" in ov.start_text()
    ov.toggle(row(ov, "Clean up"))
    ov.toggle(row(ov, "Shell"))  # a group row off = Skip
    assert ov.status(row(ov, "Shell")) == "skip"
    assert len(ov.selected()) == 5 and "Start — 5 selected" in ov.start_text()
    ov.toggle(row(ov, "Shell"))  # back on: the last pick
    assert ov.status(row(ov, "Shell")) == "Zsh" and "Start — 6 selected" in ov.start_text()


# ------------------------------------------------------------------ fixes after the first review
class SnapshotNeedsTimeshift(Snapshot):  # optimize/snapshot.py with no snapshot tool and no Timeshift yet
    def skip_reason(self, ctx):
        return NOT_INSTALLED


def test_snapshot_is_tickable_when_applications_installs_timeshift(make_ctx):
    ctx = context(make_ctx)
    ov = screen(ctx, "\n", SnapshotNeedsTimeshift)  # Applications' own question: Enter keeps the default
    assert not row(ov, "Snapshot").tickable  # Timeshift is no ★ app since v4.4.0 (K-1)
    ov.profile.update("packages", {"groups": ["base", "recommended"], "extra": ["timeshift"]})  # ticked in the list
    ov.open(row(ov, "Applications"))
    snapshot = row(ov, "Snapshot")
    assert snapshot.tickable and not ov.ticked(snapshot)  # not in the recommended set since v4.4.0 (K-1)
    ov.toggle(snapshot)
    assert ov.ticked(snapshot) and "optimize.snapshot" in ov.selected()
    ov.toggle(row(ov, "Applications"))  # Applications off: nothing installs Timeshift -> dim again
    assert not row(ov, "Snapshot").tickable and "optimize.snapshot" not in ov.selected()
    assert "Snapshot — Timeshift is not installed" in rendered(ov)
    ov.toggle(row(ov, "Applications"))  # back on: tickable, its tick kept
    assert row(ov, "Snapshot").tickable and "optimize.snapshot" in ov.selected()


def test_snapshot_dim_when_timeshift_leaves_the_app_selection(make_ctx):
    ctx = context(make_ctx)
    ov = screen(ctx, "\n", SnapshotNeedsTimeshift)  # Applications' own question: Enter keeps the default
    ov.profile.update("packages", {"groups": ["base"], "extra": []})  # the checklist without Timeshift
    ov.open(row(ov, "Applications"))
    assert not row(ov, "Snapshot").tickable and "optimize.snapshot" not in ov.selected()


def test_snapshot_dim_when_the_saved_profile_skips_applications(make_ctx):
    ov = screen(context(make_ctx, SAVED), "", SnapshotNeedsTimeshift)  # "apps.install" = false
    assert not row(ov, "Snapshot").tickable


LONG = ("nothing to install — no package known, reported: Foxconn / Hon Hai Wireless_Device [0489:e0e4] "
        "(USB 001:004, Wireless): no kernel driver bound to the interface; the distribution has no firmware package "
        "for it")


class LongDrivers(Drivers):
    def skip_reason(self, ctx):
        return LONG


def test_long_reason_is_one_short_line_and_full_in_details(make_ctx, console):
    assert len(LONG) > 200
    assert short_reason(LONG) == "nothing to install"
    assert short_reason("Arch only (pacman repository)") == "Arch only"
    assert short_reason("check failed: " + "x" * 80) == "check failed"
    words = short_reason("word " * 30)
    assert len(words) <= 50 and words.endswith("…")
    ov = screen(context(make_ctx), "", LongDrivers)
    out = Console(file=io.StringIO(), force_terminal=False, width=80, highlight=False)
    out.print(ov.render(0))
    text = out.file.getvalue()  # type: ignore[attr-defined]
    lines = [line for line in text.splitlines() if "Missing drivers" in line]
    assert len(lines) == 1 and lines[0].strip() == "Missing drivers — nothing to install" and len(lines[0]) <= 70
    assert "Foxconn" not in text
    ov.details(row(ov, "Missing drivers"))
    assert "Foxconn / Hon Hai" in " ".join(console.file.getvalue().split())


def test_optimize_rows_open_their_step_list(make_ctx):
    ctx = context(make_ctx)
    steps = items_for("optimize.steps")
    default_on = [i.id for i in steps if i.default]
    ov = screen(ctx, "1\n")  # numbered step list: "1" = only the first step
    optimize = row(ov, "Optimize")
    assert optimize.openable and "›" in ov.text(optimize)
    assert ov.status(optimize) == f"{len(default_on)}/{len(steps)}"
    assert row(ov, "Clean up").openable and "›" in ov.text(row(ov, "Clean up"))
    ov.open(optimize)
    assert ov.status(row(ov, "Optimize")) == f"1/{len(steps)}"
    assert ov.profile.get("optimize.steps", steps[0].id) is True
    assert all(ov.profile.get("optimize.steps", i.id) is False for i in steps[1:])
    assert ov.star() == "differs"
    ov.recommended()  # the ★ row puts the catalogue defaults back
    assert ov.status(row(ov, "Optimize")) == f"{len(default_on)}/{len(steps)}" and ov.star() == "match"


def test_optimize_step_list_with_arrow_keys(make_ctx):
    ov = screen(context(make_ctx))
    steps = items_for("optimize.steps")
    first_on = steps[0].default
    # Optimize: Enter opens the list, Space flips the first step, Enter closes it; q leaves the screen
    ov.key_source = script(*down_to(ov, "Optimize"), ENTER, SPACE, ENTER, "q")
    ov.run_keys()
    assert ov.profile.get("optimize.steps", steps[0].id) is (not first_on)
    on = sum(1 for i in steps if i.default) + (-1 if first_on else 1)
    assert f"{on}/{len(steps)}  ›" in ov.text(row(ov, "Optimize"))


# ------------------------------------------------------------------ K-2 / K-8 / K-5 (v4.4.0): every opening
def other_profile() -> str:
    """A saved profile far from the set: Kitty + Fish, debloat on, other apps, other steps, other answers."""
    flipped = "\n".join(f'"{i.id}" = {str(not i.default).lower()}' for i in items_for("optimize.steps"))
    return f"""[modules]
"system.base" = false
"apps.install" = true
"terminal.terminator" = false
"terminal.kitty" = true
"terminal.zsh" = false
"terminal.fish" = true
"debloat.gnome" = true
"optimize.steps" = true
"optimize.cleanup" = false

[terminal]
emulator = "kitty"
kitty_theme = "dracula"

[shell]
name = "fish"
zsh_theme = "robbyrussell"
zsh_plugins = ["git"]

[packages]
groups = ["base"]
extra = ["vlc"]
aur_helper = "paru"

["apps.install"]
approved_repos = ["flathub"]

["desktop.gnome"]
clipboard_indicator = false

["optimize.steps"]
{flipped}

[wallpaper]
mode = "file"
file = "/home/u/p.png"
"""


def test_k2_saved_profile_opens_with_the_recommended_set(make_ctx):
    ctx = context(make_ctx, other_profile())
    ov = screen(ctx)
    p = ov.profile
    assert ov.selected() == RECOMMENDED and ov.star() == "match"
    assert "[x] ★ recommended settings" in rendered(ov)
    assert ov.status(row(ov, "Terminal")) == "Terminator" and ov.status(row(ov, "Shell")) == "Zsh"
    assert not p.module_enabled("debloat.gnome") and not p.module_enabled("terminal.kitty")
    # K-8: the modules' own answers come from the set / the catalogue, never from the saved profile
    assert p.get("terminal", "emulator") == "terminator" and p.get("terminal", "kitty_theme") == "none"
    assert p.get("shell", "name") == "zsh" and p.get("shell", "zsh_theme") == "agnoster"
    assert p.get("packages", "groups") == ["base", "recommended"] and p.get("packages", "extra") == []
    assert p.get("desktop.gnome", "clipboard_indicator") is True
    steps = items_for("optimize.steps")
    assert all(p.get("optimize.steps", i.id) is i.default for i in steps)
    assert ov.status(row(ov, "Optimize")) == f"{sum(1 for i in steps if i.default)}/{len(steps)}"
    # not a module answer: kept as saved (Start saves it back unchanged)
    assert p.get("shell", "zsh_plugins") == ["git"] and p.get("packages", "aur_helper") == "paru"
    assert p.get("apps.install", "approved_repos") == ["flathub"]
    assert p.get("wallpaper", "mode") == "file" and p.get("wallpaper", "file") == "/home/u/p.png"
    assert ctx.profile.get("terminal", "emulator") == "kitty"  # the caller's profile is untouched
    # a change -> [~]; the ★ row puts the set back
    ov.toggle(row(ov, "Shell"))
    assert ov.star() == "differs" and "[~] ★ recommended settings" in rendered(ov)
    ov.recommended()
    assert ov.star() == "match" and ov.selected() == RECOMMENDED


def test_k2_numbered_mode_same_rule(make_ctx):
    ctx = context(make_ctx, other_profile())
    plain = overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO("\n")), modules())
    assert plain.started and plain.selected == RECOMMENDED
    assert plain.answers["terminal.terminator"] == {"emulator": "terminator"}
    assert plain.profile is not None and plain.profile.get("shell", "zsh_theme") == "agnoster"
    changed = overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO("4\nr\n\n")), modules())  # Shell off, r, Start
    assert changed.selected == RECOMMENDED


def test_k8_debloat_list_opens_with_its_recommended_entries(make_ctx, tmp_path):
    from m9kit import m9_ctx

    from fai_linop.debloat.gnome import GnomeDebloatModule, candidates, default_selection

    ctx, _ = m9_ctx(make_ctx, tmp_path, installed={"gnome-tour", "seahorse", "gnome-maps"},
                    profile='[modules]\n"debloat.gnome" = true\n\n["debloat.gnome"]\nremove = []\n')
    listed = [pid for pid, _ in candidates(ctx)]
    ov = Overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO()), modules(GnomeDebloatModule))
    ov.prepare()
    assert not ov.profile.module_enabled("debloat.gnome")  # off in the set: nothing is removed
    assert ov.profile.get("debloat.gnome", "remove") == default_selection(listed)
    assert ov.status(row(ov, "Remove apps")) == f"{len(default_selection(listed))}/{len(listed)}" == "2/3"
    assert ov.star() == "match"  # the list of a module that is off does not change the ★ row


class Spinner:
    def __init__(self) -> None:
        self.texts: list[str] = []

    def __call__(self, text: str) -> Spinner:
        self.texts.append(text)
        return self

    def __enter__(self) -> Spinner:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def update(self, text: str) -> None:
        self.texts.append(text)


@pytest.mark.parametrize("verbose", [False, True])
def test_k5_checking_line_has_no_counter_without_verbose(make_ctx, verbose):
    import dataclasses

    ctx = context(make_ctx)
    ov = Overview(ctx, ConsoleUI(ctx.log, stream=io.StringIO()), modules())
    spinner = Spinner()
    ov.console = SimpleNamespace(is_terminal=True, status=spinner)  # type: ignore[assignment]
    ov.ctx = dataclasses.replace(ov.ctx, verbose=verbose)
    ov.prepare()
    assert spinner.texts[0] == "Checking this system…"
    if verbose:
        assert spinner.texts[1].startswith("Checking this system… 1/") and "System update" in spinner.texts[1]
    else:
        assert spinner.texts == ["Checking this system…"]
