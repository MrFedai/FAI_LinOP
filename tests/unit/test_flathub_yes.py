"""D38 g (V411 item 1): one Flathub yes, shared by every module. The D22 fallback setting alone never adds the
Flathub remote; the yes saved in ``[apps.install] approved_repos`` does, for fonts, terminals and desktops alike.
FakeRunner + tmp_path only."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fai_linop.core.profile import approved_repos
from fai_linop.detect.distro import Distribution
from fai_linop.fonts.manager import FontsModule, package_manager
from fai_linop.package.mapping import Package
from fai_linop.terminal.kitty import KittyModule
from m5kit import USER, Fonts, context
from test_package_manager import fake

PROGRAMS = {"sudo": "/usr/bin/sudo", "git": "/usr/bin/git", "fc-list": "/usr/bin/fc-list",
            "fc-match": "/usr/bin/fc-match", "fc-cache": "/usr/bin/fc-cache"}
OWNER = ('[modules]\n"terminal.terminator" = true\n"fonts.manager" = true\n[terminal]\nemulator = "terminator"\n'
         '[desktop]\nprimary = "none"\n')


@pytest.fixture(autouse=True)
def user(monkeypatch):
    monkeypatch.setenv("LOGNAME", USER)


def flatpak_only(make_ctx, tmp_path, family="arch", profile=""):
    """Nothing is in the distro repositories and every package has a Flathub fallback (D22)."""
    runner = fake(family, offered=set(), programs=PROGRAMS)
    Fonts(["Some Sans"]).attach(runner)
    runner.on(["getent", "passwd", USER], stdout=f"{USER}:x:1000:1000::/home/{USER}:/bin/bash\n")
    ctx = context(make_ctx, tmp_path, family=family, runner=runner, profile=profile)
    pm = ctx.facts["package_manager"]
    pm.catalog.packages = {pid: Package(pid, {**p.data, "flatpak": f"org.example.{pid}"})
                           for pid, p in pm.catalog.packages.items()}
    pm.approvals = lambda: approved_repos(ctx.profile)  # what package_manager(ctx) wires
    return ctx


def ids(plan):
    return [a.id for a in plan.actions]


@pytest.mark.parametrize("module, family, profile", [
    (FontsModule(), "arch", OWNER),
    (KittyModule(), "fedora", ""),
], ids=["fonts.manager", "terminal.kitty"])
def test_no_flathub_remote_without_the_one_yes(make_ctx, tmp_path, module, family, profile):
    ctx = flatpak_only(make_ctx, tmp_path, family, profile)
    plan = module.plan(ctx, module.default_answers(ctx))
    assert "repo.flathub" not in ids(plan) and "flatpak.install" not in ids(plan)
    assert any("needs your yes to Flathub" in n for n in plan.notes)
    ctx.profile.set("apps.install", "approved_repos", ["flathub"])
    plan = module.plan(ctx, module.default_answers(ctx))
    assert "repo.flathub" in ids(plan) and "flatpak.install" in ids(plan)


def test_the_run_package_manager_reads_the_yes_at_plan_time(make_ctx, tmp_path):
    ctx = make_ctx()
    ctx.facts["system"] = SimpleNamespace(distribution=Distribution(id="fedora", family="fedora"))
    pm = package_manager(ctx)
    assert pm.approvals is not None and list(pm.approvals()) == []
    ctx.profile.set("apps.install", "approved_repos", ["flathub"])
    assert list(pm.approvals()) == ["flathub"] and package_manager(ctx) is pm
