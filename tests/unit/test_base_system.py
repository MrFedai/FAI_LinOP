"""Base system module ``system.base`` (SYS-042/043/044): v2.5's first step, FakeRunner only."""

from __future__ import annotations

import pytest

from fai_linop.core.registry import default_registry
from fai_linop.package.system import BUSY, ROOT, BaseSystemModule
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


# ------------------------------------------------------------------ SYS-001: the pacman database lock
def locked(make_ctx, tmp_path, *, pacman_running=False, lock=True, reflector=False):
    runner = runner_for("arch", programs={"reflector": "/usr/bin/reflector"} if reflector else {})
    runner.on(["pgrep", "-x", "pacman"], returncode=0 if pacman_running else 1)
    ctx = context(make_ctx, tmp_path, family="arch", runner=runner)
    ctx.facts[ROOT] = str(tmp_path / "root")
    if lock:
        path = tmp_path / "root/var/lib/pacman/db.lck"
        path.parent.mkdir(parents=True)
        path.write_text("")
    return ctx


@pytest.mark.parametrize("reflector", [False, True])
@pytest.mark.parametrize("keyring", [False, True])
def test_stale_lock_is_asked_and_removed_before_everything(make_ctx, tmp_path, reflector, keyring):
    ctx = locked(make_ctx, tmp_path, reflector=reflector)
    m = module(tmp_path)
    assert [q.key for q in m.questions(ctx)] == ["remove_stale_lock", "mirrors", "keyring"]
    actions = m.plan(ctx, {"remove_stale_lock": True, "mirrors": True, "keyring": keyring}).actions
    assert actions[0].id == "pacman.unlock"
    assert actions[0].argv == ("rm", "-f", str(tmp_path / "root/var/lib/pacman/db.lck"))
    declined = m.plan(ctx, {"remove_stale_lock": False, "mirrors": True, "keyring": keyring}).actions
    assert "pacman.unlock" not in [a.id for a in declined]


@pytest.mark.parametrize("reflector", [False, True])
@pytest.mark.parametrize("keyring", [False, True])
def test_busy_lock_skips_the_upgrade_with_a_note(make_ctx, tmp_path, reflector, keyring):
    ctx = locked(make_ctx, tmp_path, pacman_running=True, reflector=reflector)
    m = module(tmp_path)
    assert "remove_stale_lock" not in [q.key for q in m.questions(ctx)]
    plan = m.plan(ctx, {"remove_stale_lock": True, "mirrors": True, "keyring": keyring})
    assert BUSY in plan.notes
    assert [a.id for a in plan.actions] == (["mirrors.backup", "mirrors.rank"] if reflector else [])
    assert not any("-Syu" in a.argv for a in plan.actions)


def test_no_lock_means_no_question(make_ctx, tmp_path):
    ctx = locked(make_ctx, tmp_path, lock=False)
    m = module(tmp_path)
    assert [q.key for q in m.questions(ctx)] == ["mirrors", "keyring"]
    assert "pacman.unlock" not in [a.id for a in m.plan(ctx, {"remove_stale_lock": True}).actions]


# ------------------------------------------------------------------ v4.1.2 #7: a failed reflector never stops the upgrade
def test_reflector_failure_keeps_old_mirrorlist_and_still_upgrades(make_ctx, tmp_path):
    from fai_linop.core.runner import Result

    ctx = locked(make_ctx, tmp_path, lock=False, reflector=True)
    m = module(tmp_path)
    m.mirrorlist.write_text("Server = https://old.example/$repo\n")

    def broken_reflector(argv):  # reflector fails after having truncated the file
        m.mirrorlist.write_text("")
        return Result(argv, 1, "", "reflector: no mirrors")

    ctx.runner.on(["reflector"], prefix=True, respond=broken_reflector)
    plan = m.plan(ctx, {"mirrors": True, "keyring": False})
    assert [a.id for a in plan.actions[:2]] == ["mirrors.backup", "mirrors.rank"]
    result = m.apply(ctx, plan)
    assert any("-Syu" in c.argv for c in ctx.runner.calls), "the upgrade must still run"
    assert m.mirrorlist.read_text() == "Server = https://old.example/$repo\n"
    assert result.status == "partial" and "mirrors.rank" in result.failed
    assert any("keeping the old mirrorlist" in msg for msg in result.messages)


# ------------------------------------------------------------------ v4.5.0 V10: ranking optional, removing the lock required
def ran(ctx, word):
    return any(word in c.argv for c in ctx.runner.calls)


@pytest.mark.parametrize("keyring", [False, True])
def test_reflector_failure_after_a_stale_lock_still_upgrades(make_ctx, tmp_path, keyring):
    ctx = locked(make_ctx, tmp_path, reflector=True)
    m = module(tmp_path)
    m.mirrorlist.write_text("Server = https://old.example/$repo\n")
    ctx.runner.on(["reflector"], prefix=True, returncode=1, stderr="reflector: no mirrors")
    plan = m.plan(ctx, {"remove_stale_lock": True, "mirrors": True, "keyring": keyring})
    assert [a.id for a in plan.actions[:3]] == ["pacman.unlock", "mirrors.backup", "mirrors.rank"]
    result = m.apply(ctx, plan)
    assert ran(ctx, "-Su" if keyring else "-Syu"), "the upgrade must still run"
    assert m.mirrorlist.read_text() == "Server = https://old.example/$repo\n"
    assert result.status == "partial" and result.failed == ["mirrors.rank"]
    assert any("keeping the old mirrorlist" in msg for msg in result.messages)


@pytest.mark.parametrize("reflector", [False, True])
def test_a_lock_that_cannot_be_removed_stops_the_upgrade(make_ctx, tmp_path, reflector):
    ctx = locked(make_ctx, tmp_path, reflector=reflector)
    m = module(tmp_path)
    ctx.runner.on(["rm"], prefix=True, returncode=1, stderr="rm: Operation not permitted")
    plan = m.plan(ctx, {"remove_stale_lock": True, "mirrors": True, "keyring": False})
    result = m.apply(ctx, plan)
    assert not ran(ctx, "-Syu") and not any("--save" in c.argv for c in ctx.runner.calls)
    assert result.status == "failed" and result.failed == ["pacman.unlock"]
    left_out = [msg for msg in result.messages if "not run because pacman.unlock failed" in msg]
    assert len(left_out) == len(plan.actions) - 1


def test_reflector_failure_after_the_upgrade_restores_the_old_mirrorlist(make_ctx, tmp_path):
    from fai_linop.core.runner import Result

    ctx = locked(make_ctx, tmp_path, lock=False)  # reflector is installed by this run: ranking comes last
    m = module(tmp_path)
    m.mirrorlist.write_text("Server = https://old.example/$repo\n")

    def broken_reflector(argv):
        m.mirrorlist.write_text("")
        return Result(argv, 1, "", "reflector: no mirrors")

    ctx.runner.on(["reflector"], prefix=True, respond=broken_reflector)
    result = m.apply(ctx, m.plan(ctx, {"mirrors": True, "keyring": False}))
    assert m.mirrorlist.read_text() == "Server = https://old.example/$repo\n" and ran(ctx, "-Syu")
    assert result.failed == ["mirrors.rank"]
