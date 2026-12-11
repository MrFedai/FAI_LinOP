"""PackageManager planning (SYS-008, SYS-038…SYS-041, SYS-044, SYS-046; M3 gate item 4).

Planning only reads; third-party repositories are added only with approval; Flathub fallback is labelled.
"""

from __future__ import annotations

import pytest

from fai_linop.core.runner import FakeRunner, Result
from fai_linop.package import PackageManager
from fai_linop.package.repos import RepoState

PACMAN_CONF = "[options]\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n\n#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n"


def fake(family: str, *, installed=(), offered=(), programs=None, flatpaks=()) -> FakeRunner:
    """A FakeRunner that answers the read-only queries of one family from two sets."""
    inst, offer = set(installed), set(offered)
    r = FakeRunner(programs=programs or {})

    def bare(argv):
        return argv[2:] if argv[:2] == ("sudo", "--") else argv

    def pacman_q(argv):
        names = bare(argv)[2:]
        found = [n for n in names if n in inst]
        return Result(argv, 0 if len(found) == len(names) else 1, "".join(f"{n} 1.0-1\n" for n in found))

    def pacman_si(argv):
        return Result(argv, 0, "".join(f"Repository : extra\nName : {n}\nVersion : 1\n\n"
                                       for n in bare(argv)[2:] if n in offer))

    def pacman_rsp(argv):
        return Result(argv, 0, "".join(f"{n}\n" for n in bare(argv)[4:]))

    def dpkg(argv):
        names = bare(argv)[4:]
        return Result(argv, 0, "".join(f"{n}\tinstall ok installed\t1.0\n" for n in names if n in inst))

    def policy(argv):
        out = ""
        for n in bare(argv)[2:]:
            out += f"{n}:\n  Installed: (none)\n  Candidate: {'1.0' if n in offer else '(none)'}\n"
        return Result(argv, 0, out)

    def apt_sim(argv):
        names = [a for a in bare(argv)[4:]]
        return Result(argv, 0, "".join(f"Remv {n} [1.0]\n" for n in names) + "After this operation, 1 MB disk space will be freed.\n")

    def rpm_q(argv):
        names = bare(argv)[4:]
        lines = [f"{n}\t1.0-1" if n in inst else f"package {n} is not installed" for n in names]
        return Result(argv, 0, "\n".join(lines) + "\n")

    def repoquery(argv):
        return Result(argv, 0, "".join(f"{n}\n" for n in bare(argv)[5:] if n in offer))

    r.on(["pacman", "-Q"], prefix=True, respond=pacman_q)
    r.on(["pacman", "-Si"], prefix=True, respond=pacman_si)
    r.on(["pacman", "-Rsp"], prefix=True, respond=pacman_rsp)
    r.on(["dpkg-query"], prefix=True, respond=dpkg)
    r.on(["apt-cache", "policy"], prefix=True, respond=policy)
    r.on(["apt-get", "-s"], prefix=True, respond=apt_sim)
    r.on(["rpm", "-q"], prefix=True, respond=rpm_q)
    r.on(["dnf", "repoquery"], prefix=True, respond=repoquery)
    r.on(["flatpak", "list", "--app", "--columns=application"], stdout="".join(f"{f}\n" for f in flatpaks))
    r.on(["flatpak", "remotes", "--columns=name"], stdout="flathub\n" if flatpaks else "")
    return r


def manager(family, runner, tmp_path, **kw):
    conf = tmp_path / "pacman.conf"
    conf.write_text(PACMAN_CONF)
    state = RepoState(runner, pacman_conf=conf, apt_root=tmp_path)
    return PackageManager(runner, family, state_dir=tmp_path / "state", repo_state=state, **kw)


def ids(plan):
    return [a.id for a in plan.actions]


def only_reads(runner):
    return all(not c.mutating for c in runner.calls)


# ------------------------------------------------------------------ Arch

def test_arch_without_approval_adds_no_third_party_source(tmp_path):
    runner = fake("arch", installed={"btop"}, offered={"zsh", "btop", "metasploit", "cmake"})
    pm = manager("arch", runner, tmp_path)
    plan = pm.plan_install(["zsh", "btop", "google-chrome", "steam", "metasploit", "not-a-pkg"],
                           custom=["cmake", "ghostpkg"])
    assert ids(plan) == ["pacman.install"]
    assert plan.actions[0].argv[-3:] == ("zsh", "metasploit", "cmake")  # btop installed: skipped
    assert sorted(plan.refused_repos) == ["aur", "multilib"]
    text = "\n".join(plan.notes)
    assert "steam (multilib)" in text and "google-chrome (aur)" in text
    assert "not-a-pkg" in text and "ghostpkg: not in the arch repositories (custom list; not sent to the AUR)" in text
    assert not any(a.kind == "repo" for a in plan.actions) and plan.aur_review == []
    assert only_reads(runner)


def test_arch_with_approval_adds_repo_lines_then_packages(tmp_path):
    runner = fake("arch", offered={"zsh", "steam"})
    pm = manager("arch", runner, tmp_path)
    plan = pm.plan_install(["zsh", "google-chrome", "steam"], approved={"multilib", "aur"})
    order = ids(plan)
    assert order[:2] == ["repo.multilib", "repo.multilib-sync"]
    assert "aur.clone" in order and order[-2:] == ["pacman.install", "aur.install"]
    assert plan.actions[order.index("pacman.install")].argv[-2:] == ("zsh", "steam")
    aur = plan.actions[-1]
    assert aur.argv[0] == "yay" and not aur.sudo and aur.details == ["google-chrome (AUR)"]
    assert plan.aur_review == ["google-chrome"] and plan.refused_repos == []
    assert only_reads(runner)


def test_arch_name_missing_from_repos_is_reported_not_sent_to_aur(tmp_path):
    runner = fake("arch", offered=set())
    plan = manager("arch", runner, tmp_path, flatpak_fallback=False).plan_install(["zsh"])
    assert plan.actions == [] and "zsh: zsh is not in the arch repositories" in plan.notes[0]


# ------------------------------------------------------------------ Fedora + Flathub (D22)

def test_fedora_flatpak_fallback_labelled_and_flathub_line(tmp_path):
    runner = fake("fedora", offered={"flatpak"})  # vlc missing from the repos here
    plan = manager("fedora", runner, tmp_path).plan_install(["code", "vlc", "gobuster"], approved={"flathub"})
    assert ids(plan) == ["dnf.install", "repo.flathub", "flatpak.install"]  # the remote needs flatpak (v4.1.2 #2)
    assert plan.actions[0].argv[-1] == "flatpak"  # flatpak itself first, the remote after it
    flat = plan.actions[2]
    assert flat.argv[-2:] == ("com.visualstudio.code", "org.videolan.VLC")
    assert all(d.endswith("(Flatpak)") for d in flat.details) and "Flatpak" in flat.description
    text = "\n".join(plan.notes)
    assert "vlc → org.videolan.VLC" in text and "gobuster on fedora: not packaged in Fedora" in text
    assert only_reads(runner)


def test_fedora_without_flatpak_fallback(tmp_path):
    runner = fake("fedora", offered=set())
    plan = manager("fedora", runner, tmp_path, flatpak_fallback=False).plan_install(["code", "vlc"])
    assert plan.actions == [] and plan.refused_repos == ["flathub"]
    assert any("code" in n and "flathub" in n.lower() for n in plan.notes)  # one Flathub note (v4.1.1 406)


def test_flathub_needs_the_one_yes(tmp_path):
    """D38 g: the D22 setting alone never adds the remote; the shared yes (profile approved_repos) or an explicit
    approval does."""
    runner = fake("fedora", offered={"flatpak"})
    pm = manager("fedora", runner, tmp_path)
    plan = pm.plan_install(["code", "vlc"])
    assert plan.actions == [] and plan.refused_repos == ["flathub"]
    assert plan.report.needs_repo == ["com.visualstudio.code (flathub)", "org.videolan.VLC (flathub)"]
    assert any("needs your yes" in n for n in plan.notes)
    approved = pm.plan_install(["code", "vlc"], approved=["flathub"])
    assert ids(approved) == ["dnf.install", "repo.flathub", "flatpak.install"]
    shared = manager("fedora", runner, tmp_path, approvals=lambda: ["flathub", "aur"])
    assert ids(shared.plan_install(["code", "vlc"])) == ["dnf.install", "repo.flathub", "flatpak.install"]
    assert only_reads(runner)


def test_shared_approvals_carry_only_flathub(tmp_path):
    """The shared yes is Flathub's alone: an AUR yes given in Applications does not approve AUR elsewhere."""
    runner = fake("arch", offered={"zsh"})
    pm = manager("arch", runner, tmp_path, approvals=lambda: ["aur"])
    assert pm.plan_install(["zsh", "google-chrome"]).refused_repos == ["aur"]


def test_fedora_copr_needs_approval(tmp_path):
    runner = fake("fedora", offered={"starship"})
    runner.on(["dnf", "copr", "list"], stdout="")
    pm = manager("fedora", runner, tmp_path)
    assert pm.plan_install(["starship"]).refused_repos == ["copr:atim/starship"]
    plan = pm.plan_install(["starship"], approved={"copr:atim/starship"})
    assert ids(plan) == ["repo.copr", "dnf.install"]


# ------------------------------------------------------------------ Debian / Ubuntu

def test_ubuntu_release_specific_and_already_installed(tmp_path):
    runner = fake("debian", installed={"btop"}, offered={"btop"})
    pm = manager("debian", runner, tmp_path, distro_id="ubuntu", version="24.04", flatpak_fallback=False)
    assert pm.column == "ubuntu"
    plan = pm.plan_install(["btop", "fastfetch"])
    assert plan.actions == []  # btop installed (idempotent), fastfetch not packaged for 24.04
    assert any("fastfetch on ubuntu" in n for n in plan.notes)


def test_debian_contrib_package_is_gated(tmp_path):
    runner = fake("debian", offered={"torbrowser-launcher"})
    plan = manager("debian", runner, tmp_path).plan_install(["torbrowser-launcher"], approved={"debian-contrib"})
    assert plan.actions == [] and plan.refused_repos == ["debian-contrib"]
    assert any("sources" in n for n in plan.notes)


def test_remove_plan_shows_impact_and_skips_absent(tmp_path):
    runner = fake("debian", installed={"btop"}, programs={"flatpak": "/usr/bin/flatpak"},
                  flatpaks=("com.visualstudio.code",))
    runner.on(["flatpak", "info", "com.visualstudio.code"], stdout="  ID: com.visualstudio.code\nInstalled: 1 MB\n")
    plan = manager("debian", runner, tmp_path).plan_remove(["btop", "vim", "code", "ghost"])
    assert ids(plan) == ["apt.remove", "flatpak.remove"]
    assert plan.actions[0].argv[-1] == "btop" and "frees" in " ".join(plan.actions[0].details)
    assert any("ghost" in n for n in plan.notes) and only_reads(runner)


# ------------------------------------------------------------------ cache, upgrade, base

def test_clean_plan_is_safe(tmp_path):
    plan = manager("arch", fake("arch"), tmp_path).plan_clean()
    assert plan.actions == [] and "pacman -Scc is never used" in plan.notes[0]
    runner = fake("arch", programs={"paccache": "/usr/bin/paccache", "flatpak": "/usr/bin/flatpak"})
    plan = manager("arch", runner, tmp_path).plan_clean(keep=3)
    assert [a.argv for a in plan.actions] == [("paccache", "-rk3"),
                                              ("flatpak", "uninstall", "--unused", "-y", "--noninteractive")]


def test_upgrade_plan_covers_helpers(tmp_path):
    runner = fake("arch", programs={"yay": "/usr/bin/yay", "flatpak": "/usr/bin/flatpak"})
    plan = manager("arch", runner, tmp_path).plan_upgrade()
    assert ids(plan) == ["pacman.upgrade", "aur.upgrade", "flatpak.upgrade"]


@pytest.mark.parametrize(("family", "first", "last"), [
    ("arch", "pacman.upgrade", "pacman.install"),
    ("debian", "apt.refresh", "apt.upgrade"),
    ("fedora", "dnf.refresh", "dnf.upgrade"),
])
def test_base_plan(tmp_path, family, first, last):
    runner = fake(family, offered={"bc", "git", "base-devel", "build-essential", "@development-tools", "reflector"})
    runner.on(["dnf", "group", "info"], prefix=True)
    plan = manager(family, runner, tmp_path).plan_base()
    assert ids(plan)[0] == first and ids(plan)[-1] == last
    install = [a for a in plan.actions if a.id.endswith(".install")][0]
    assert "git" in install.argv and "bc" not in install.argv  # bc: no longer needed (SYS-044, M0)
    assert {"base-devel", "build-essential", "@development-tools"} & set(install.argv)
    if family == "arch":
        assert "reflector" in install.argv


def test_apply_in_dry_run_runs_nothing(make_ctx, tmp_path):
    runner = fake("arch", offered={"zsh"})
    ctx = make_ctx(dry_run=True, runner=runner)
    pm = manager("arch", runner, tmp_path)
    plan = pm.plan_install(["zsh"])
    result = pm.apply(ctx, plan)
    assert result.done == ["pacman.install"] and runner.executed_mutating == []
    assert any("not rolled back" in m for m in result.messages)


# ------------------------------------------------------------------ v4.1.2 #2 / #101
def test_flathub_remote_follows_the_flatpak_install_when_flatpak_is_missing(tmp_path):
    """#2: `flatpak remote-add` needs the binary, so the native step (it installs flatpak) comes first."""
    runner = fake("debian", offered={"flatpak"})
    plan = manager("debian", runner, tmp_path).plan_install(["code"], approved={"flathub"})
    order = ids(plan)
    assert order == ["apt.install", "repo.flathub", "flatpak.install"]
    assert plan.actions[0].argv[-1] == "flatpak" and order.index("repo.flathub") > order.index("apt.install")
    assert only_reads(runner)


def test_flathub_remote_stays_first_when_flatpak_is_installed(tmp_path):
    runner = fake("debian", offered={"flatpak"}, programs={"flatpak": "/usr/bin/flatpak"})
    plan = manager("debian", runner, tmp_path).plan_install(["code"], approved={"flathub"})
    assert ids(plan) == ["repo.flathub", "flatpak.install"]


@pytest.mark.parametrize("failure", [
    {"returncode": 1, "stderr": "Failed to download metadata for repo 'fedora'"},
    {"returncode": 124, "timed_out": True},
])
def test_dnf_query_failure_is_not_read_as_not_in_the_repositories(tmp_path, failure):
    """#101: a failed `dnf repoquery` (no network, mirror, lock, timeout) neither reports "not in the repositories"
    nor falls back to Flathub."""
    runner = fake("fedora", offered={"flatpak"})
    runner.on(["dnf", "repoquery"], prefix=True, **failure)
    plan = manager("fedora", runner, tmp_path).plan_install(["vlc"], approved={"flathub"})
    text = "\n".join(plan.notes)
    assert "could not check the fedora repositories:" in text
    assert plan.report.unavailable == [] and plan.report.flatpak == []
    assert "not in the fedora repositories" not in text and "flatpak.install" not in ids(plan)
    assert "dnf.install" not in ids(plan)
