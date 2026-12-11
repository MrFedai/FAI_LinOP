"""gaming.setup (GAM-001, GAM-002, GAM-006, GAM-007, GAM-009): gaming apps per distro through data/packages.toml
(Flathub fallback, multilib / AUR each with its own yes), GameMode config (diff + backup, rollback), gamemode group
(added only where it exists, rollback removes only what was added), picker, dry run, idempotency, no desktop.
FakeRunner + tmp_path only."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fai_linop.core.registry import default_registry
from fai_linop.core.state import COMPLETED
from fai_linop.detect.distro import Distribution
from fai_linop.gaming.base import APPROVED, UNATTENDED, approve
from fai_linop.gaming.gaming import CONFIG, HEADER, SetupModule, with_governor
from gamekit import NAME, answers, drive, game_ctx, home_of, ids, mutated, notes, tokens, yes

ITEMS = {"items": ["steam", "gamemode"]}


def setup(make_ctx, tmp_path, distro="arch", **kw):
    ctx, runner = game_ctx(make_ctx, tmp_path, distro=distro, gpus=(), **kw)
    return SetupModule(), ctx, runner


# ----------------------------------------------------------------------------------------- packages
def test_arch_steam_gamemode_with_multilib_yes(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, members=[])
    yes(ctx, "multilib")
    plan = module.plan(ctx, ITEMS)
    assert ids(plan) == ["repo.multilib", "repo.multilib-sync", "pacman.install", "gamemode.config", "gamemode.group"]
    assert {"steam", "gamemode", "lib32-gamemode"} <= tokens(plan)
    assert notes(plan).startswith("2 gaming application(s): Steam, GameMode")


def test_arch_without_the_multilib_yes_skips_the_32_bit_packages(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, members=[])
    plan = module.plan(ctx, ITEMS)
    assert "steam" not in tokens(plan) and "lib32-gamemode" not in tokens(plan) and "gamemode" in tokens(plan)
    assert not [i for i in ids(plan) if i.startswith("repo.")]
    assert f"Arch [multilib] repository (32-bit libraries): {UNATTENDED} — steam, lib32-gamemode" in notes(plan)


def test_heroic_on_arch_needs_the_aur_yes(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, multilib=True)
    plan = module.plan(ctx, {"items": ["heroic"]})
    assert plan.empty and "Arch User Repository" in notes(plan) and "heroic" in notes(plan)
    yes(ctx, "aur")
    plan = module.plan(ctx, {"items": ["heroic"]})
    assert "heroic-games-launcher-bin" in tokens(plan)
    aur_steps = [a for a in plan.actions if a.id.startswith("aur.")]
    assert aur_steps and all(a.review is not None for a in aur_steps)  # K-201: PKGBUILD review asked by the flow


@pytest.mark.parametrize("distro", ["debian", "ubuntu", "fedora"])
def test_steam_and_heroic_fall_back_to_flathub_outside_arch(make_ctx, tmp_path, distro):
    module, ctx, _ = setup(make_ctx, tmp_path, distro, version="41" if distro == "fedora" else "")
    items = {"items": ["steam", "heroic", "lutris", "wine", "gamemode", "mangohud"]}
    assert "repo.flathub" not in ids(module.plan(ctx, items))  # D38 g: no Flathub without the one yes
    ctx.facts["package_manager"].approvals = lambda: ["flathub"]  # the shared yes (apps.install approved_repos)
    plan = module.plan(ctx, items)
    got = tokens(plan)
    assert {"com.valvesoftware.Steam", "com.heroicgameslauncher.hgl"} <= got  # D22, labelled Flatpak
    lutris = "net.lutris.Lutris" if distro == "debian" else "lutris"  # debian-13 has no lutris (CI run 46255446750)
    assert {lutris, "wine", "gamemode", "mangohud"} <= got
    assert not {"steam", "lib32-gamemode", "lib32-mangohud", "heroic-games-launcher-bin"} & got
    assert "32-bit variants (lib32-gamemode, lib32-mangohud)" in notes(plan)
    assert "no 'gamemode' group on this system: membership not needed" in notes(plan)
    assert "repo.flathub" in ids(plan) and "gamemode.group" not in ids(plan)


def test_no_selection_plans_nothing(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path)
    plan = module.plan(ctx, {"items": []})
    assert plan.empty and "no gaming application selected" in notes(plan)


# ----------------------------------------------------------------------------------------- picker + profile
def test_picker_asks_the_sources_the_selection_needs(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path)
    question = module.questions(ctx)[0]
    assert [q.key for q in module.questions(ctx)] == ["items"]  # only items is saved ([gaming] items)
    assert question.default == ["steam", "gamemode"]  # the v2.5 set (GAM-002)
    assert drive(question.picker, "bogus\n1 5\ny\n", []) == ["steam", "gamemode"]
    assert ctx.facts[APPROVED] == {"multilib": True}
    plan = module.plan(ctx, ITEMS)
    assert "steam" in tokens(plan)


def test_picker_does_not_ask_again_what_the_drivers_module_asked(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path)
    approve(ctx, "multilib", False)
    assert drive(module.questions(ctx)[0].picker, "\n", ["steam", "heroic"]) == ["steam", "heroic"]
    assert ctx.facts[APPROVED] == {"multilib": False, "aur": False}  # the second answer came from the empty input


def test_items_are_saved_in_the_gaming_section_of_the_profile(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, profile='[gaming]\nitems = ["lutris"]\n')
    assert module.profile_section == "gaming"
    assert module.default_answers(ctx) == {"items": ["lutris"]}
    ctx.profile.update(module.profile_section, {"items": ["steam", "gamemode"]})
    assert ctx.profile.validate(known_modules=[m.id for m in default_registry().modules()]) == []


# ----------------------------------------------------------------------------------------- GameMode config
def test_with_governor_new_file():
    assert with_governor(None) == HEADER + "[general]\ndesiredgov=performance\nigpu_desiredgov=performance\n"


def test_with_governor_keeps_the_rest_of_the_file():
    old = "[general]\nreaper_freq=5\ndesiredgov=powersave\n\n[gpu]\napply_gpu_optimisations=0\n"
    new = with_governor(old)
    assert new == ("[general]\nreaper_freq=5\ndesiredgov=performance\nigpu_desiredgov=performance\n\n"
                   "[gpu]\napply_gpu_optimisations=0\n")
    assert with_governor(new) == new
    assert with_governor("[custom]\nstart=notify-send go") == \
        "[custom]\nstart=notify-send go\n\n[general]\ndesiredgov=performance\nigpu_desiredgov=performance\n"


def test_config_diff_backup_and_rollback(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, members=["someone"], installed=("gamemode",))
    path = home_of(ctx) / CONFIG
    path.parent.mkdir(parents=True)
    original = "[general]\ndesiredgov=powersave\n"
    path.write_text(original)
    plan = module.plan(ctx, {"items": ["gamemode"]})
    config = next(a for a in plan.actions if a.id == "gamemode.config")
    assert "-desiredgov=powersave" in config.diff and "+desiredgov=performance" in config.diff
    group = next(a for a in plan.actions if a.id == "gamemode.group")
    assert group.argv == ("usermod", "-aG", "gamemode", NAME) and group.sudo
    result = module.apply(ctx, plan)
    assert result.status == COMPLETED
    assert path.read_text() == with_governor(original)
    assert ("usermod", "-aG", "gamemode", NAME) in mutated(runner)
    before = len(mutated(runner))
    back = module.rollback(ctx, ctx.journal.entries)
    assert back.status == COMPLETED
    assert path.read_text() == original  # the backup is restored
    assert mutated(runner)[before:] == [("gpasswd", "-d", NAME, "gamemode")]


def test_created_config_is_removed_by_rollback(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, members=[NAME], installed=("gamemode",))
    plan = module.plan(ctx, {"items": ["gamemode"]})
    assert ids(plan) == ["gamemode.config"]  # already a member: no group step
    module.apply(ctx, plan)
    path = home_of(ctx) / CONFIG
    assert path.read_text().startswith(HEADER)
    assert [c.ok for c in module.verify(ctx, plan)] == [True]
    module.rollback(ctx, ctx.journal.entries)
    assert not path.exists() and not mutated(runner)  # nothing to undo in the group


def test_group_is_planned_on_arch_when_the_package_creates_it(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, members=None)
    plan = module.plan(ctx, {"items": ["gamemode"]})
    group = next(a for a in plan.actions if a.id == "gamemode.group")
    assert "the Arch gamemode package creates the group" in group.details


# ----------------------------------------------------------------------------------------- D12, dry run, idempotency
def test_works_without_any_desktop(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, members=[])
    ctx.facts["system"] = SimpleNamespace(distribution=Distribution(id="arch", family="arch"))  # no session at all
    assert module.validate(ctx, ITEMS) == []
    assert "gamemode" in tokens(module.plan(ctx, ITEMS))


def test_dry_run_changes_nothing(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, dry_run=True, members=[])
    yes(ctx, "multilib")
    plan = module.plan(ctx, ITEMS)
    result = module.apply(ctx, plan)
    assert result.status == COMPLETED
    assert mutated(runner) == [] and mutated(runner, executed=False)
    assert not (home_of(ctx) / CONFIG).exists()


def test_idempotent_re_run_plans_nothing(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, multilib=True, members=[NAME],
                           installed=("steam", "gamemode", "lib32-gamemode"))
    path = home_of(ctx) / CONFIG
    path.parent.mkdir(parents=True)
    path.write_text(with_governor(None))
    yes(ctx, "multilib")
    assert module.plan(ctx, answers(**ITEMS)).empty
