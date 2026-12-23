"""Opening the overview reads every module's questions once (V18, v4.6.0): counted, not timed. FakeRunner + tmp_path only."""
from __future__ import annotations

import io
from collections import Counter

import pytest

from fai_linop.cli import main
from fai_linop.core.errors import LinopError
from fai_linop.core.registry import default_registry
from m5kit import runner_for
from sysroot import SysRoot
from test_gnome import PROGRAMS as GNOME_PROGRAMS
from test_gnome import Dconf
from test_overview_screen import RECOMMENDED, SAVED, Gnome, context, row, screen
from test_short_output import GNOME_WAYLAND, MACHINES, shells  # noqa: F401


@pytest.mark.parametrize("machine", sorted(MACHINES))
def test_the_real_flow_asks_each_module_once_and_runs_no_more_commands(console, paths, tmp_path, monkeypatch, isolated_home, machine):
    release, family, programs = MACHINES[machine]
    asked = Counter()
    for cls in {type(m) for m in default_registry().flow()}:
        def counted(self, ctx, _real=cls.questions):
            asked[self.id] += 1
            return _real(self, ctx)
        monkeypatch.setattr(cls, "questions", counted)
    runner = runner_for(family, programs={**GNOME_PROGRAMS, **programs})
    Dconf().attach(runner)
    main(["--dry-run"], console=console, runner=runner, system="Linux", euid=1000, stdin=io.StringIO("q\n"),
         root=SysRoot(tmp_path / "root").os_release(release).basics().nvme("0").path, machine="x86_64",
         env=dict(GNOME_WAYLAND, HOME=str(isolated_home)))
    assert {"apps.install", "desktop.gnome", "system.base"} <= set(asked)
    assert set(asked.values()) == {1}
    assert len(runner.calls) <= 5  # as many commands as v4.5.0 ran here, never more


def counting(cls, asked, fail=False):
    """The fake module ``cls`` that counts its ``questions()`` calls (and fails them)."""
    def questions(self, ctx):
        asked[self.id] += 1
        if fail:
            raise LinopError("cannot read the list")
        return cls.questions(self, ctx)
    return type(cls.__name__, (cls,), {"questions": questions})


def test_a_module_whose_questions_fail_is_dim_and_the_others_open_as_usual(make_ctx):
    ctx = context(make_ctx, SAVED + '\n["desktop.gnome"]\nclipboard_indicator = false\n')
    asked = Counter()
    ov = screen(ctx, "", counting(Gnome, asked, fail=True))
    gnome = row(ov, "GNOME settings")
    assert not gnome.tickable and gnome.reason == "check failed: cannot read the list"
    assert asked == {"desktop.gnome": 1}
    assert ov.selected() == [m for m in RECOMMENDED if m != "desktop.gnome"]
    assert ov.profile.get("desktop.gnome", "clipboard_indicator") is False  # its saved answer is left alone
    assert ov.profile.module_enabled("desktop.gnome")  # and so is its saved tick
