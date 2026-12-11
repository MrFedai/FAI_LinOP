"""Third-party repository isolation + Arch-only actions (SYS-001, SYS-041…SYS-043, SYS-045)."""

from __future__ import annotations

from pathlib import Path

import pytest
from m5kit import context, runner_for

from fai_linop.core.runner import FakeRunner, Result
from fai_linop.package.base import PathAction, run_actions
from fai_linop.package.system import BaseSystemModule
from fai_linop.package.pacman import (
    BLACKARCH_KEY,
    PACMAN_GNUPG,
    blackarch_enabled,
    disable_blackarch,
    keyring_repair_actions,
    lock_actions,
    lock_question,
    lock_state,
    mirror_actions,
    top_mirrors,
)
from fai_linop.package.repos import (
    KNOWN,
    RepoState,
    enable_actions,
    enable_multilib,
    gate,
    multilib_enabled,
    repo_for,
    summary_lines,
)

PACMAN_CONF = """[options]
HoldPkg     = pacman glibc
Architecture = auto

[core]
Include = /etc/pacman.d/mirrorlist

[extra]
Include = /etc/pacman.d/mirrorlist

#[multilib-testing]
#Include = /etc/pacman.d/mirrorlist

#[multilib]
#Include = /etc/pacman.d/mirrorlist
"""
BLACKARCH_CONF = PACMAN_CONF + "\n[blackarch]\nInclude = /etc/pacman.d/blackarch-mirrorlist\n"


# ----------------------------------------------------------------- multilib

def test_enable_multilib_uncomments_only_multilib():
    new = enable_multilib(PACMAN_CONF)
    assert multilib_enabled(new) and not multilib_enabled(PACMAN_CONF)
    assert "#[multilib-testing]" in new and "\n[multilib]\nInclude = /etc/pacman.d/mirrorlist\n" in new
    assert enable_multilib(new) == new  # idempotent


def test_enable_multilib_appends_when_section_missing():
    new = enable_multilib("[options]\n")
    assert new.endswith("[multilib]\nInclude = /etc/pacman.d/mirrorlist\n")


def test_multilib_actions_back_up_and_diff(tmp_path):
    conf = tmp_path / "pacman.conf"
    conf.write_text(PACMAN_CONF)
    edit, sync = enable_actions("multilib", distro="arch", state_dir=tmp_path, pacman_conf=conf)
    assert isinstance(edit, PathAction) and edit.kind == "file" and edit.path == str(conf)
    assert "+[multilib]" in edit.diff and "-#[multilib]" in edit.diff and edit.reversible
    assert sync.argv == ("pacman", "-Syu", "--noconfirm")


# ----------------------------------------------------------------- gate

def test_gate_refuses_unapproved_and_adds_approved(tmp_path):
    conf = tmp_path / "pacman.conf"
    conf.write_text(PACMAN_CONF)
    state = RepoState(FakeRunner(), pacman_conf=conf, apt_root=tmp_path)
    refused = gate(["multilib"], set(), state, distro="arch", state_dir=tmp_path)
    assert refused.actions == [] and refused.refused == ["multilib"] and "not approved" in refused.messages[0]
    ok = gate(["multilib", "multilib", ""], {"multilib"}, state, distro="arch", state_dir=tmp_path)
    assert ok.approved == ["multilib"] and [a.id for a in ok.actions] == ["repo.multilib", "repo.multilib-sync"]
    assert summary_lines(ok.actions)[0].startswith("Enable [multilib]")


def test_gate_skips_already_enabled(tmp_path):
    conf = tmp_path / "pacman.conf"
    conf.write_text(enable_multilib(PACMAN_CONF))
    state = RepoState(FakeRunner(), pacman_conf=conf)
    assert gate(["multilib"], set(), state, distro="arch", state_dir=tmp_path).actions == []


def test_gate_reports_impossible_repo(tmp_path):
    state = RepoState(FakeRunner(), apt_root=tmp_path)
    out = gate(["debian-contrib"], {"debian-contrib"}, state, distro="debian", state_dir=tmp_path)
    assert out.refused == ["debian-contrib"] and "does not edit apt sources" in out.messages[0]
    runner = FakeRunner().on(["rpm", "-q", "rpmfusion-free-release"], returncode=1)
    out = gate(["rpmfusion-free"], {"rpmfusion-free"}, RepoState(runner), distro="fedora", state_dir=tmp_path)
    assert out.refused == ["rpmfusion-free"] and "release number" in out.messages[0]


def test_blackarch_has_one_verified_path_not_the_repo_gate(tmp_path):
    assert KNOWN["blackarch"].one_way
    with pytest.raises(ValueError, match="security.blackarch"):
        enable_actions("blackarch", distro="arch", state_dir=tmp_path)
    with pytest.raises(ValueError):
        enable_actions("blackarch", distro="fedora", state_dir=tmp_path)
    out = gate(["blackarch"], {"blackarch"}, RepoState(FakeRunner(), pacman_conf=tmp_path / "none"),
               distro="arch", state_dir=tmp_path)
    assert out.actions == [] and out.refused == ["blackarch"] and "security.blackarch" in out.messages[0]


@pytest.mark.parametrize(("repo_id", "distro", "argv0"), [
    ("ppa:zhangsongcui3371/fastfetch", "ubuntu", ("add-apt-repository", "-y", "ppa:zhangsongcui3371/fastfetch")),
    ("copr:atim/starship", "fedora", ("dnf", "copr", "enable", "-y", "atim/starship")),
    ("flathub", "debian", ("flatpak", "remote-add", "--if-not-exists", "flathub")),
])
def test_third_party_enable_commands(tmp_path, repo_id, distro, argv0):
    actions = enable_actions(repo_id, distro=distro, state_dir=tmp_path)
    assert actions[0].argv[:len(argv0)] == argv0 and actions[0].kind == "repo"
    assert "third-party" in actions[0].description


def test_rpmfusion_needs_version(tmp_path):
    (action,) = enable_actions("rpmfusion-nonfree", distro="fedora", state_dir=tmp_path, version="41")
    assert action.argv[-1].endswith("rpmfusion-nonfree-release-41.noarch.rpm")


def test_aur_enable_is_helper_bootstrap(tmp_path):
    actions = enable_actions("aur", distro="arch", state_dir=tmp_path, aur_helper="paru")
    assert any("paru-bin.git" in " ".join(a.argv) for a in actions)


def test_repo_for_rejects_unknown_and_bad_ids():
    for bad in ("chaotic-aur", "ppa:Bad Name/x", "copr:"):
        with pytest.raises(ValueError):
            repo_for(bad)
    assert repo_for("ppa:a/b").distros == ("ubuntu",)


def test_repo_state_probes(tmp_path):
    (tmp_path / "sources.list.d").mkdir()
    (tmp_path / "sources.list.d" / "x.sources").write_text(
        "Types: deb\nURIs: https://ppa.launchpadcontent.net/atim/starship/ubuntu/\nComponents: main contrib\n")
    runner = FakeRunner(programs={"flatpak": "/f", "yay": "/y"})
    runner.on(["flatpak", "remotes", "--columns=name"], stdout="flathub\n")
    runner.on(["dnf", "copr", "list"], stdout="copr.fedorainfracloud.org/atim/starship\n")
    runner.on(["rpm", "-q", "rpmfusion-free-release"], returncode=1)
    state = RepoState(runner, pacman_conf=tmp_path / "missing.conf", apt_root=tmp_path)
    assert state.enabled("flathub") and state.enabled("aur") and state.enabled("ppa:atim/starship")
    assert state.enabled("copr:atim/starship") and state.enabled("debian-contrib")
    assert not state.enabled("rpmfusion-free") and not state.enabled("multilib") and not state.enabled("blackarch")
    assert not state.enabled("ppa:other/thing") and not state.enabled("debian-non-free")
    assert all(not c.mutating for c in runner.calls)
    with pytest.raises(ValueError):
        state.enabled("chaotic")


# ----------------------------------------------------------------- lock (SYS-001)

def test_stale_lock_detected_and_removed_only_when_no_pacman(tmp_path):
    lock = tmp_path / "db.lck"
    runner = FakeRunner()
    assert not lock_state(runner, lock).exists and lock_actions(lock_state(runner, lock), lock) == []
    lock.write_text("")
    runner.on(["pgrep", "-x", "pacman"], returncode=1)
    state = lock_state(runner, lock)
    assert state.stale and not state.busy
    (action,) = lock_actions(state, lock)
    assert action.argv == ("rm", "-f", str(lock)) and action.sudo
    runner.on(["pgrep", "-x", "pacman"], returncode=0)
    busy = lock_state(runner, lock)
    assert busy.busy and lock_actions(busy, lock) == []
    assert lock_question().default is True


@pytest.mark.parametrize("code", [127, 2])
def test_unknown_pgrep_result_never_deletes_the_lock(tmp_path, code):
    """v4.1.2 #8: only exit code 1 means "no pacman running"; 127 (no pgrep) / >= 2 (error) = unknown."""
    lock = tmp_path / "db.lck"
    lock.write_text("")
    runner = FakeRunner()
    runner.on(["pgrep", "-x", "pacman"], returncode=code)
    state = lock_state(runner, lock)
    assert state.busy and lock_actions(state, lock) == []


# ----------------------------------------------------------------- keyring (SYS-042)

def test_keyring_repair_never_deletes_gnupg():
    actions = keyring_repair_actions(PACMAN_CONF)
    argvs = [a.argv for a in actions]
    assert ("pacman-key", "--init") in argvs and ("pacman-key", "--populate", "archlinux") in argvs
    assert ("pacman", "-Sy", "--needed", "--noconfirm", "archlinux-keyring") in argvs
    assert argvs.index(("pacman", "-Su", "--noconfirm")) > argvs.index(("pacman", "-Sy", "--needed", "--noconfirm",
                                                                         "archlinux-keyring"))
    for argv in argvs:
        assert not (argv and argv[0] == "rm"), argv
    assert ("gpgconf", "--homedir", PACMAN_GNUPG, "--kill", "all") in argvs


def test_keyring_repair_disables_and_restores_blackarch():
    assert blackarch_enabled(BLACKARCH_CONF) and not blackarch_enabled(disable_blackarch(BLACKARCH_CONF))
    assert "#Include = /etc/pacman.d/blackarch-mirrorlist" in disable_blackarch(BLACKARCH_CONF)
    actions = keyring_repair_actions(BLACKARCH_CONF)
    off, on = actions[0], [a for a in actions if a.id == "keyring.blackarch-on"][0]
    assert isinstance(off, PathAction) and off.kind == "file" and "-[blackarch]" in off.diff
    assert on.content == BLACKARCH_CONF
    assert actions[-1].argv == ("pacman-key", "--lsign-key", BLACKARCH_KEY)


# ----------------------------------------------------------------- reflector (SYS-043)

def test_mirror_actions_back_up_first_and_top10(tmp_path):
    mirrorlist = tmp_path / "mirrorlist"
    backup, rank = mirror_actions(mirrorlist)
    assert backup.kind == "backup" and backup.path == str(mirrorlist)
    assert rank.argv[:3] == ("reflector", "--protocol", "https") and rank.argv[-2:] == ("--save", str(mirrorlist))
    text = "# header\n" + "".join(f"Server = https://m{i}.example/$repo/os/$arch\n" for i in range(15))
    top = top_mirrors(text)
    assert len(top) == 10 and top[0] == "https://m0.example/$repo/os/$arch"


# ----------------------------------------------------------------- execution

def test_run_actions_backs_up_writes_and_journals(make_ctx, tmp_path):
    target = tmp_path / "pacman.conf"
    target.write_text(PACMAN_CONF)
    ctx = make_ctx()
    edit, sync = enable_actions("multilib", distro="arch", state_dir=tmp_path, pacman_conf=target)
    result = run_actions(ctx, "test.repos", [edit, sync])
    assert result.done == ["repo.multilib", "repo.multilib-sync"] and result.status == "completed"
    record = ctx.backup.get(target)
    assert record is not None and ctx.backup.verify(record)
    install = [c.argv for c in ctx.runner.calls if c.argv[2:3] == ("install",)][0]
    assert install[:5] == ("sudo", "--", "install", "-m", "0644") and install[-1] == str(target)
    statuses = [(e["action"], e["status"]) for e in ctx.journal.entries]
    assert ("repo.multilib", "completed") in statuses and ("repo.multilib-sync", "completed") in statuses


def test_run_actions_stops_after_failure(make_ctx, tmp_path):
    runner = FakeRunner()
    runner.on(["pacman-key", "--init"], returncode=1)
    ctx = make_ctx(runner=runner)
    result = run_actions(ctx, "test.keyring", keyring_repair_actions(PACMAN_CONF))
    assert result.failed == ["keyring.init"] and result.status == "partial"
    assert any("keyring.populate: not run" in m for m in result.messages)
    assert not any(c.argv[-2:] == ("--populate", "archlinux") for c in runner.calls)


def test_failed_keyring_repair_still_restores_blackarch(make_ctx, tmp_path):
    target = tmp_path / "pacman.conf"
    target.write_text(BLACKARCH_CONF)

    def install(argv):  # `sudo install -m MODE /dev/stdin TARGET`, the content on stdin
        assert argv[-2] == "/dev/stdin"
        Path(argv[-1]).write_text(runner.calls[-1].input)
        return Result(argv, 0)

    runner = FakeRunner()
    runner.on(["install"], prefix=True, respond=install)
    runner.on(["pacman", "-Sy", "--needed", "--noconfirm", "archlinux-keyring"], returncode=1)
    ctx = make_ctx(runner=runner)
    result = run_actions(ctx, "test.keyring", keyring_repair_actions(BLACKARCH_CONF, target))
    assert result.failed == ["keyring.update"] and result.status == "partial"
    assert "keyring.blackarch-on" in result.done and target.read_text() == BLACKARCH_CONF
    assert "keyring.upgrade: not run because keyring.update failed" in result.messages
    assert "keyring.blackarch-key: not run because keyring.update failed" in result.messages


@pytest.mark.parametrize(("programs", "before"), [({"reflector": "/usr/bin/reflector"}, True), ({}, False)])
def test_mirrors_are_ranked_before_the_upgrade_when_reflector_is_installed(make_ctx, tmp_path, programs, before):
    ctx = context(make_ctx, tmp_path, runner=runner_for("arch", programs=programs))
    order = [a.id for a in BaseSystemModule().plan(ctx, {"mirrors": True, "keyring": False}).actions]
    assert (order.index("mirrors.rank") < order.index("pacman.upgrade")) is before
    assert order.index("mirrors.backup") < order.index("mirrors.rank")


def test_run_actions_dry_run_changes_nothing(make_ctx, tmp_path):
    target = tmp_path / "pacman.conf"
    target.write_text(BLACKARCH_CONF)
    ctx = make_ctx(dry_run=True)
    actions = keyring_repair_actions(BLACKARCH_CONF, target) + mirror_actions(tmp_path / "mirrorlist")
    result = run_actions(ctx, "test.dry", actions)
    assert result.status == "completed"
    assert ctx.runner.executed_mutating == []
    assert target.read_text() == BLACKARCH_CONF and ctx.backup.records() == []


@pytest.mark.parametrize("sources, enabled", [
    ("Types: deb\nURIs: http://deb.debian.org/debian\nComponents: main non-free-firmware\n", False),  # Debian 13 default
    ("Types: deb\nURIs: http://deb.debian.org/debian\nComponents: main non-free non-free-firmware\n", True),
    ("deb http://deb.debian.org/debian trixie main non-free-firmware\n", False),
    ("deb http://deb.debian.org/debian trixie main non-free\n", True),
])
def test_debian_non_free_is_a_whole_word(tmp_path, sources, enabled):
    """v4.1.2: "non-free-firmware" alone is not the non-free component (nvidia-driver would be planned and fail)."""
    (tmp_path / "sources.list.d").mkdir()
    (tmp_path / "sources.list.d" / "debian.sources").write_text(sources)
    assert RepoState(FakeRunner(), pacman_conf=tmp_path / "missing.conf", apt_root=tmp_path).enabled("debian-non-free") is enabled
