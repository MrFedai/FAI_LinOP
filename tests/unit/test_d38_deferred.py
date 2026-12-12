"""D38 e (v4.1.0 1.2) + D38 h (v4.1.1, security.tools): ten modules leave the flow through ONE registry set (core/registry.py DEFERRED).

Deferred modules are in no staged run, menu, `plan` / `apply` or `-m list`; `linop -m <name>` prints the reason and
runs nothing; an older profile with their keys loads, the keys are ignored and a rewrite keeps them. FakeRunner and
tmp_path only — the real system is never touched.
"""

from __future__ import annotations

import io
import tomllib

import pytest

from fai_linop import cli
from fai_linop.cli import SHORT_NAMES, main
from fai_linop.core.flow import SKIP_CHOICE, OverviewFlow, StagedFlow
from fai_linop.core.log import plain
from fai_linop.core.preflight import Preflight
from fai_linop.core.registry import DEFERRED, default_registry
from fai_linop.core.runner import FakeRunner
from fai_linop.ui.menu import ConsoleUI
from helpers import DemoModule, output

D38 = ("gaming.setup", "gaming.drivers", "desktop.hyprland", "display.monitors", "security.firewall",
       "security.hardening", "security.ssh", "security.hardened", "security.scan", "security.tools")  # + D38 h

OLD_PROFILE = """\
[modules]
"desktop.gnome" = false
"desktop.hyprland" = true
"display.monitors" = true
"gaming.setup" = true
"gaming.drivers" = true
"security.firewall" = true
"security.hardening" = true
"security.ssh" = true
"security.hardened" = true
"security.scan" = true
"security.tools" = true

[display]
tie_break = "resolution"

[[display.monitors]]
vendor = "SAM"
product = 0x7255
serial = ""
x = 0
y = 0
scale = 1.0
primary = true

[security]
items = ["firewall", "ssh"]

[gaming]
items = ["steam"]

["security.ssh"]
root_login = false

["gaming.drivers"]
approved = ["modeset"]
"""


def write_profile(paths, text=OLD_PROFILE):
    paths.default_profile.parent.mkdir(parents=True, exist_ok=True)
    paths.default_profile.write_text(text, encoding="utf-8")


def deferred_titles():
    reg = default_registry()
    return [reg.get(i).title for i in D38]


def test_the_ten_modules_are_the_deferred_set_with_reasons():
    reg = default_registry()
    assert set(DEFERRED) == set(D38) and all(DEFERRED[i] for i in D38)
    assert "missing drivers: hardware.drivers" in DEFERRED["gaming.drivers"]
    assert "GNOME Settings" in DEFERRED["display.monitors"]
    assert [m.id for m in reg.modules() if m.id in D38] == []


def test_module_list_shows_the_22_modules_without_the_deferred_ones(console, paths):
    assert main(["-m", "list"], console=console, runner=FakeRunner(), system="Linux", euid=1000) == 0
    text = output(console)
    active = [m.id for m in default_registry().modules()]
    assert len(active) == 22 and all(i in text for i in active)  # + optimize.snapshot (K-1)
    assert not [i for i in D38 if i in text]


@pytest.mark.parametrize("module_id", D38)
def test_dash_m_on_a_deferred_module_prints_the_reason_and_runs_nothing(console, paths, module_id):
    for name in (module_id, SHORT_NAMES.get(module_id, module_id.split(".")[-1])):
        runner = FakeRunner()
        assert main(["-m", name], console=console, runner=runner, system="Linux", euid=1000) == 0
        assert runner.calls == [], name  # zero commands, read-only ones included
        # the console shows it without the decision code (v4.1.1 406); the log file keeps it
        assert plain(f"deferred (D38): {DEFERRED[module_id]}") in " ".join(output(console).split()), name
    assert not paths.runs_dir.exists()  # no journal, no snapshot


def test_full_dry_run_asks_nothing_about_deferred_modules(console, paths, monkeypatch):
    """`linop --dry-run` walks every module in order; the old profile enables all ten deferred ones."""
    write_profile(paths)
    prompts: list[str] = []
    walked: list[str] = []

    class NoUI(ConsoleUI):
        def confirm(self, prompt, default):
            prompts.append(prompt)
            return False

        def ask(self, question, default):
            prompts.append(question.prompt)
            return SKIP_CHOICE if question.choices else default

    class Recording(OverviewFlow):
        def run(self, modules, selection=None):
            walked.extend(selection.selected)
            return super().run(modules, selection)

    monkeypatch.setattr(cli, "ConsoleUI", NoUI)
    monkeypatch.setattr(cli, "OverviewFlow", Recording)
    runner = FakeRunner()
    code = main(["--dry-run"], console=console, runner=runner, system="Linux", euid=1000, stdin=io.StringIO("\n"))
    assert code == 0, output(console)
    flow_ids = {m.id for m in default_registry().flow()}
    assert walked and set(walked) <= flow_ids  # D39: the screen (numbered, empty line = Start) hands on the ticked ones
    assert "fonts.manager" not in walked and not [p for p in prompts if "font" in p.lower()]
    assert not [p for p in prompts for t in deferred_titles() if t in p]
    assert runner.executed_mutating == []


def test_plan_and_apply_ignore_the_deferred_keys_of_an_old_profile(console, paths):
    write_profile(paths)
    runner = FakeRunner()
    # rc 0: the old keys pass profile validation (an invalid profile exits 1 before any flow)
    assert main(["plan"], console=console, runner=runner, system="Linux", euid=1000) == 0
    assert main(["apply", "--yes"], console=console, runner=runner, system="Linux", euid=1000) == 0
    text = output(console)
    assert not [t for t in deferred_titles() if t in text]
    assert "Nothing to do." in text and runner.executed_mutating == []
    assert paths.default_profile.read_text(encoding="utf-8") == OLD_PROFILE  # untouched


def test_a_rewritten_profile_keeps_the_deferred_keys(make_ctx):
    """The staged flow saves after each module (D30); the deferred answers stay, never deleted (D38 e)."""
    ctx = make_ctx(profile_text=OLD_PROFILE)
    known = [m.id for m in default_registry().all_modules()]
    assert ctx.profile.validate(known_modules=known) == []
    ui = ConsoleUI(ctx.log, stream=io.StringIO("n\n"))
    StagedFlow(ctx, ui, Preflight(ctx.runner, ctx.log)).run([DemoModule()])
    data = tomllib.loads(ctx.profile.path.read_text(encoding="utf-8"))
    assert data["modules"]["demo.echo"] is False  # the save really happened
    assert all(data["modules"][i] is True for i in D38)
    assert data["display"]["monitors"][0]["vendor"] == "SAM" and data["display"]["tie_break"] == "resolution"
    assert data["security"]["items"] == ["firewall", "ssh"] and data["gaming"]["items"] == ["steam"]
    assert data["security.ssh"] == {"root_login": False} and data["gaming.drivers"] == {"approved": ["modeset"]}
