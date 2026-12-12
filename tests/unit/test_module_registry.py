"""Module lifecycle + explicit registry (SYS-024)."""

from __future__ import annotations

import pytest

from fai_linop.core.errors import PlanError
from fai_linop.core.module import Action, Module, Plan
from fai_linop.core.registry import MODULES, Registry, default_registry
from fai_linop.core.runner import FakeRunner
from helpers import BlockedModule, DemoModule, EmptyModule


def test_registry_orders_modules_and_rejects_duplicates():
    reg = Registry([EmptyModule, DemoModule, BlockedModule])
    assert [m.id for m in reg.modules()] == ["demo.echo", "demo.empty", "demo.blocked"]
    assert reg.get("demo.echo").title == "Demo"
    assert [m.id for m in reg.for_menu("terminal")] == ["demo.echo", "demo.empty"]
    with pytest.raises(ValueError, match="twice"):
        reg.register(DemoModule)


def test_module_without_id_is_rejected():
    class Nameless(Module):
        def plan(self, ctx, answers):
            return Plan("x")

    with pytest.raises(ValueError):
        Registry([Nameless])


def test_registry_lists_the_m5_modules_explicitly():
    """M1 shipped the core only; M5 registers the font, terminal and shell modules, M6a the GNOME / Hyprland
    adapters and the display module (one line each, in execution order)."""
    ids = [m.id for m in default_registry().all_modules()]
    assert len(MODULES) == len(ids)
    m5 = ["fonts.manager", "terminal.terminator", "terminal.kitty", "terminal.alacritty",
          "terminal.gnome_terminal", "terminal.zsh", "terminal.fish", "terminal.bash",
          "terminal.starship"]  # Starship after the shell pick (D37)
    m6a = ["desktop.gnome", "desktop.hyprland", "display.monitors"]
    assert [i for i in ids if i in m5] == m5  # later milestones add their own lines (M6b: tests/unit/test_m6b_rows.py)
    assert [i for i in ids if i in m6a] == m6a and ids.index("display.monitors") > ids.index("desktop.hyprland")


D38_DEFERRED = {"gaming.setup", "gaming.drivers", "desktop.hyprland", "display.monitors", "security.firewall",
                "security.hardening", "security.ssh", "security.hardened", "security.scan",
                "security.tools"}  # D38 h (v4.1.1)


def test_d38_deferred_modules_leave_the_flow_but_stay_registered():
    """D38 e: one set in the registry; deferred modules are in no flow / menu / -m list, yet `get` still finds
    them (rollback of an older run) and every one carries a reason."""
    reg = default_registry()
    active = {m.id for m in reg.modules()}
    assert len(reg.all_modules()) == 32 and len(active) == 22 and len(reg) == 22  # + optimize.snapshot (K-1)
    assert {m.id for m, _ in reg.deferred()} == D38_DEFERRED and not (active & D38_DEFERRED)
    for module_id in D38_DEFERRED:
        assert reg.get(module_id) is not None and reg.deferred_reason(module_id)
    assert reg.for_menu("gaming") == [] and {m.id for m, _ in reg.deferred_for_menu("gaming")} == {
        "gaming.setup", "gaming.drivers"}
    assert {"desktop.gnome", "system.base", "debloat.review", "apps.install"} <= active


def test_deferred_id_must_be_registered():
    with pytest.raises(ValueError, match="not registered"):
        Registry([DemoModule], {"demo.nosuch": "why"})
    reg = Registry([DemoModule, EmptyModule], {"demo.echo": "parked"})
    assert [m.id for m in reg.modules()] == ["demo.empty"] and reg.deferred_reason("demo.echo") == "parked"


def test_provider_selection_first_supporting_wins():
    class Apt:
        name = "apt"

        def supports(self, facts):
            return "debian" in facts.get("like", ())

    class Pacman:
        name = "pacman"

        def supports(self, facts):
            return facts.get("id") == "arch"

    reg = Registry()
    reg.register_provider("package", Pacman())
    reg.register_provider("package", Apt())
    assert reg.select_provider("package", {"id": "arch"}).name == "pacman"
    assert reg.select_provider("package", {"id": "ubuntu", "like": ("debian",)}).name == "apt"
    assert reg.select_provider("package", {"id": "gentoo"}) is None  # unsupported, never a crash
    assert len(reg.providers("package")) == 2


def test_default_apply_runs_argv_actions_and_journals(make_ctx):
    ctx = make_ctx()
    module = DemoModule()
    answers = module.default_answers(ctx)
    assert answers == {"word": "hello"}
    plan = module.plan(ctx, answers)
    assert plan.mutating and not plan.empty
    result = module.execute(ctx, plan)  # brief name == apply
    assert result.status == "completed" and result.done == ["say", "tune"] and result.needs_reboot
    assert [c.argv for c in ctx.runner.calls] == [("echo", "hello"), ("sudo", "--", "sysctl", "-w", "vm.demo=1")]
    statuses = [(e["action"], e["status"]) for e in ctx.journal.entries]
    assert statuses == [("say", "started"), ("say", "completed"), ("tune", "started"), ("tune", "completed")]


def test_default_apply_reports_failures(make_ctx):
    runner = FakeRunner().on(["sysctl"], prefix=True, returncode=1)
    ctx = make_ctx(runner=runner)
    result = DemoModule().apply(ctx, DemoModule().plan(ctx, {"word": "x"}))
    assert result.status == "partial" and result.failed == ["tune"] and not result.needs_reboot


def test_action_without_argv_needs_own_apply(make_ctx):
    class FileModule(Module):
        id, title = "demo.file", "File"

        def plan(self, ctx, answers):
            return Plan(self.id, [Action("write", "write a file", kind="file")])

    ctx = make_ctx()
    with pytest.raises(PlanError):
        FileModule().apply(ctx, FileModule().plan(ctx, {}))


def test_rollback_default_claims_nothing(make_ctx):
    result = EmptyModule().rollback(make_ctx(), [])
    assert result.status == "skipped" and "nothing recorded" in result.messages[0]


def test_lifecycle_defaults(make_ctx):
    ctx = make_ctx()
    m = EmptyModule()
    assert m.detect(ctx) == {} and m.validate(ctx, {}) == [] and m.questions(ctx) == [] and m.verify(ctx, Plan("x")) == []
    assert m.plan(ctx, {}).empty and m.reversible is True
