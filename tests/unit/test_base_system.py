"""Base system module ``system.base`` (SYS-042/043/044): v2.5's first step, FakeRunner only."""

from __future__ import annotations

from fai_linop.core.registry import default_registry
from fai_linop.package.system import BaseSystemModule
from m5kit import context, runner_for


def module(tmp_path):
    m = BaseSystemModule()
    m.mirrorlist = tmp_path / "mirrorlist"
    m.pacman_conf = tmp_path / "pacman.conf"
    m.pacman_conf.write_text("[options]\n[core]\nInclude = /etc/pacman.d/mirrorlist\n")
    return m


def test_first_module_of_the_staged_run_with_a_described_question(make_ctx, tmp_path):
    first = default_registry().modules()[0]
    assert first.id == "system.base" and first.default_on
    arch = context(make_ctx, tmp_path, family="arch", runner=runner_for("arch"))
    debian = context(make_ctx, tmp_path, family="debian", runner=runner_for("debian"))
    assert first.ask_prompt(arch) == first.ask_prompt(debian) == "Update the system?"
    assert first.ask_detail(arch) == "full upgrade, git and build tools, fastest mirrors"
    assert first.ask_detail(debian) == "full upgrade, git and build tools"


def test_debian_family_refresh_install_upgrade_no_questions(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path, family="debian", runner=runner_for("debian"))
    m = module(tmp_path)
    assert m.questions(ctx) == []
    ids = [a.id for a in m.plan(ctx, {}).actions]
    assert ids[0].endswith(".refresh") and ids[-1].endswith(".upgrade")
    assert not any(i.startswith(("mirrors.", "keyring.")) for i in ids)


def test_debian_family_upgrade_takes_new_packages_and_removes_nothing(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path, family="debian", runner=runner_for("debian"), dry_run=True)
    actions = module(tmp_path).plan(ctx, {}).actions
    assert "--with-new-pkgs" in actions[-1].argv
    forbidden = {"remove", "purge", "autoremove", "--autoremove", "full-upgrade", "dist-upgrade"}
    assert not any(forbidden & set(a.argv) for a in actions)


def test_arch_mirrors_after_upgrade_and_keyring_only_on_request(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path, family="arch", runner=runner_for("arch"))
    m = module(tmp_path)
    assert [q.key for q in m.questions(ctx)] == ["mirrors", "keyring"]
    assert {q.key: q.default for q in m.questions(ctx)} == {"mirrors": True, "keyring": False}

    plain = [a.id for a in m.plan(ctx, {"mirrors": True, "keyring": False}).actions]
    assert plain[0].endswith(".upgrade") and plain[-2:] == ["mirrors.backup", "mirrors.rank"]
    assert not any(i.startswith("keyring.") for i in plain)

    repair = m.plan(ctx, {"mirrors": False, "keyring": True})
    ids = [a.id for a in repair.actions]
    assert ids[0] == "keyring.stop-agent" and "keyring.upgrade" in ids
    assert not any(i.endswith("pacman.upgrade") for i in ids)  # the repair's -Su is the one full upgrade
    argvs = [" ".join(a.argv) for a in repair.actions]
    assert not any("rm " in a and "gnupg" in a for a in argvs)  # Rule 2


def test_dry_run_changes_nothing(make_ctx, tmp_path):
    runner = runner_for("arch")
    ctx = context(make_ctx, tmp_path, family="arch", runner=runner, dry_run=True)
    m = module(tmp_path)
    plan = m.plan(ctx, {"mirrors": True, "keyring": False})
    m.apply(ctx, plan)
    assert runner.executed_mutating == []
    assert m.verify(ctx, plan) == []
