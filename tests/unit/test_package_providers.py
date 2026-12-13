"""Providers with FakeRunner: commands, batching, idempotency, dry run, selection (SYS-008, SYS-034…SYS-038, SYS-046)."""

from __future__ import annotations

from pathlib import Path

import pytest

from fai_linop.core.errors import UnsupportedSystem
from fai_linop.core.registry import Registry
from fai_linop.core.runner import FakeRunner
from fai_linop.package import NATIVE_PROVIDERS, register_providers, select_provider
from fai_linop.package.apt import AptProvider, UbuntuAptProvider
from fai_linop.package.aur import AurProvider, bootstrap_actions
from fai_linop.package.dnf import DnfProvider
from fai_linop.package.flatpak import FlatpakProvider
from fai_linop.package.pacman import PacmanProvider

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "package"
SUDO = {"sudo": "/usr/bin/sudo"}


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def mutating(runner: FakeRunner) -> list[tuple[str, ...]]:
    return [c.argv for c in runner.calls if c.mutating]


# --------------------------------------------------------------- selection

@pytest.mark.parametrize(("family", "distro_id", "cls"), [
    ("arch", "arch", PacmanProvider),
    ("arch", "endeavouros", PacmanProvider),
    ("debian", "debian", AptProvider),
    ("debian", "ubuntu", UbuntuAptProvider),
    ("fedora", "fedora", DnfProvider),
])
def test_select_provider_by_family(family, distro_id, cls):
    provider = select_provider(family, FakeRunner(), distro_id)
    assert type(provider) is cls


def test_select_provider_unknown_family_is_unsupported_not_a_crash():
    with pytest.raises(UnsupportedSystem):
        select_provider("gentoo", FakeRunner())


def test_core_registry_selects_package_provider():
    registry = Registry()
    register_providers(registry, FakeRunner())
    assert len(registry.providers("package")) == len(NATIVE_PROVIDERS)
    assert isinstance(registry.select_provider("package", {"family": "debian", "distro_id": "ubuntu"}),
                      UbuntuAptProvider)
    assert registry.select_provider("package", {"family": "suse"}) is None


def test_debian_and_ubuntu_share_commands():
    deb, ubu = AptProvider(FakeRunner()), UbuntuAptProvider(FakeRunner())
    assert deb.install_argv(["zsh"]) == ubu.install_argv(["zsh"])
    assert (deb.column, ubu.column) == ("debian", "ubuntu") and ubu.supports_ppa and not deb.supports_ppa


# ------------------------------------------------------------------ pacman

def test_pacman_install_is_batched_and_skips_installed():
    runner = FakeRunner(programs=SUDO)
    runner.on(["pacman", "-Q", "zsh", "btop", "git"], stdout="zsh 5.9-5\n", returncode=1,
              stderr="error: package 'btop' was not found\nerror: package 'git' was not found")
    PacmanProvider(runner).install(["zsh", "btop", "git"])
    assert mutating(runner) == [("sudo", "--", "pacman", "-S", "--needed", "--noconfirm", "btop", "git")]


def test_pacman_install_nothing_when_all_installed():
    runner = FakeRunner(programs=SUDO)
    runner.on(["pacman", "-Q", "zsh"], stdout="zsh 5.9-5\n")
    assert PacmanProvider(runner).install(["zsh"]) is None
    assert mutating(runner) == []


def test_pacman_remove_only_installed():
    runner = FakeRunner()
    runner.on(["pacman", "-Q", "zsh", "nope"], stdout="zsh 5.9-5\n", returncode=1)
    PacmanProvider(runner).remove(["zsh", "nope"])
    assert mutating(runner) == [("sudo", "--", "pacman", "-Rs", "--noconfirm", "zsh")]


def test_pacman_queries_are_read_only_and_parsed():
    runner = FakeRunner()
    runner.on(["pacman", "-Si", "zsh", "btop", "ghost"], stdout=fx("pacman_Si_multi.txt"), returncode=1)
    runner.on(["pacman", "-Ss", "zsh"], stdout=fx("pacman_Ss_zsh.txt"))
    runner.on(["pacman", "-Qdtq"], stdout="libfoo\nlibbar\n")
    p = PacmanProvider(runner)
    assert p.available(["zsh", "btop", "ghost"]) == {"zsh", "btop"}
    assert [h.name for h in p.search("zsh")][:1] == ["zsh"]
    assert p.orphans() == ["libfoo", "libbar"]
    runner.on(["pacman", "-Si", "zsh", "btop"], stdout=fx("pacman_Si_multi.txt"))
    sizes = p.sizes(["zsh", "btop"])
    assert sizes["zsh"][0] == round(2.97 * 1024**2)
    assert mutating(runner) == []


def test_pacman_info_merges_local_and_sync():
    runner = FakeRunner()
    runner.on(["pacman", "-Qi", "zsh"], stdout=fx("pacman_Qi_zsh.txt"))
    runner.on(["pacman", "-Si", "zsh"], stdout=fx("pacman_Si_multi.txt"))
    info = PacmanProvider(runner).info("zsh")
    assert info.installed and info.repository == "extra" and info.download_size and info.installed_size
    runner.on(["pacman", "-Qi", "btop"], returncode=1)
    runner.on(["pacman", "-Si", "btop"], stdout=fx("pacman_Si_multi.txt"))
    assert PacmanProvider(runner).info("btop").name == "btop"


def test_pacman_dependency_impact():
    runner = FakeRunner()
    runner.on(["pacman", "-Rsp", "--print-format", "%n", "zsh"], stdout=fx("pacman_Rsp_zsh.txt"))
    runner.on(["pacman", "-Qi", "zsh", "zsh-autosuggestions"],
              stdout=fx("pacman_Qi_zsh.txt") + "\nName : zsh-autosuggestions\nInstalled Size : 40.00 KiB\n")
    impact = PacmanProvider(runner).dependency_impact(["zsh"])
    assert impact.removed == ("zsh", "zsh-autosuggestions") and impact.extra == ("zsh-autosuggestions",)
    assert impact.freed_bytes == round(7.82 * 1024**2) + 40 * 1024
    runner.on(["pacman", "-Rsp", "--print-format", "%n", "base"], returncode=1,
              stderr="error: failed to prepare transaction (could not satisfy dependencies)")
    bad = PacmanProvider(runner).dependency_impact(["base"])
    assert not bad.ok and "could not satisfy" in bad.message


def test_pacman_clean_cache_is_paccache_never_scc():
    with_paccache = PacmanProvider(FakeRunner(programs={"paccache": "/usr/bin/paccache"}))
    assert with_paccache.clean_cache_argv() == ("paccache", "-rk2")
    assert with_paccache.clean_cache_argv(keep=3) == ("paccache", "-rk3")
    without = PacmanProvider(FakeRunner())
    assert without.clean_cache_argv() == () and without.clean_cache() is None


def test_pacman_refresh_is_never_a_bare_sync():
    p = PacmanProvider(FakeRunner())
    assert p.refresh_argv() == ("pacman", "-Syu", "--noconfirm")


# --------------------------------------------------------------------- AUR

def test_aur_install_runs_as_user_never_sudo():
    runner = FakeRunner(programs={"yay": "/usr/bin/yay"})
    runner.on(["pacman", "-Q", "google-chrome"], returncode=1)
    AurProvider(runner, "yay").install(["google-chrome"])
    (call,) = [c for c in runner.calls if c.mutating]
    assert not call.sudo and call.argv[:4] == ("yay", "-S", "--aur", "--needed")


def test_aur_paru_flags_and_queries():
    runner = FakeRunner(programs={"paru": "/usr/bin/paru"})
    runner.on(["paru", "-Si", "--aur", "google-chrome", "ghost"], stdout=fx("yay_Si_aur.txt"))
    runner.on(["paru", "-Ss", "--aur", "chrome"], stdout=fx("yay_Ss_aur.txt"))
    runner.on(["paru", "-Gp", "google-chrome"], stdout="pkgname=google-chrome\n")
    aur = AurProvider(runner, "paru")
    assert "--skipreview" in aur.install_argv(["x"])
    assert aur.available(["google-chrome", "ghost"]) == {"google-chrome"}
    assert aur.search("chrome")[0].name == "google-chrome"
    assert aur.pkgbuild("google-chrome").startswith("pkgname=")
    assert aur.clean_cache_argv() == ()
    assert AurProvider.review_question(["google-chrome"]).default is False


def test_aur_helper_detection_and_unknown_helper():
    assert AurProvider.detect_helper(FakeRunner(programs={"paru": "/x"})) == "paru"
    assert AurProvider.detect_helper(FakeRunner()) is None
    with pytest.raises(ValueError):
        AurProvider(FakeRunner(), "pikaur")


def test_yay_bootstrap_is_git_clone_and_makepkg(tmp_path):
    actions = bootstrap_actions(tmp_path, "yay", commit="0123456789abcdef")
    argvs = [a.argv for a in actions]
    assert ("git", "clone", "--", "https://aur.archlinux.org/yay-bin.git", str(tmp_path / "yay-bin")) in argvs
    assert ("git", "-C", str(tmp_path / "yay-bin"), "checkout", "--detach", "0123456789abcdef") in argvs
    build = actions[-1]
    assert build.argv[-3:] == ("makepkg", "-si", "--noconfirm") and not build.sudo
    assert all("curl" not in a.argv for a in actions)
    assert not any("checkout" in a.argv for a in bootstrap_actions(tmp_path, "paru"))


# --------------------------------------------------------------------- apt

def test_apt_commands_noninteractive_with_sudo():
    runner = FakeRunner()
    runner.on(["dpkg-query", "-W", "-f", "${Package}\\t${Status}\\t${Version}\\n", "zsh", "btop"],
              stdout=fx("dpkg_query.txt"), returncode=1)
    AptProvider(runner).install(["zsh", "btop"])
    assert mutating(runner) == [("sudo", "--", "env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "-o",
                                 "APT::Status-Fd=1", "install", "-y", "--no-remove", "btop")]


def test_apt_install_never_removes_other_packages():
    runner = FakeRunner()
    for cls in (AptProvider, UbuntuAptProvider):
        assert "--no-remove" in cls(runner).install_argv(["tlp"])
    assert "--no-remove" not in AptProvider(runner).upgrade_argv()


@pytest.mark.parametrize("cls", [AptProvider, UbuntuAptProvider])
def test_apt_upgrade_installs_new_dependencies_and_never_removes(cls):
    assert cls(FakeRunner()).upgrade_argv() == (
        "env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "-o", "APT::Status-Fd=1", "upgrade", "--with-new-pkgs",
        "-y")


def test_dnf_and_pacman_install_cannot_erase():
    runner = FakeRunner()
    for argv in (DnfProvider(runner).install_argv(["tlp"]), PacmanProvider(runner).install_argv(["tlp"])):
        assert "--allowerasing" not in argv
        assert not any(a.startswith("-R") or a == "--remove" for a in argv)


def test_apt_queries():
    runner = FakeRunner()
    runner.on(["apt-cache", "policy", "zsh", "btop", "fastfetch"], stdout=fx("apt_cache_policy.txt"))
    runner.on(["apt-cache", "search", "--names-only", "zsh"], stdout=fx("apt_cache_search.txt"))
    runner.on(["apt-cache", "show", "--no-all-versions", "zsh"], stdout=fx("apt_cache_show_zsh.txt"))
    runner.on(["dpkg-query"], prefix=True, stdout="zsh\tinstall ok installed\t5.9\n")
    runner.on(["apt-get", "-s", "remove", "zsh"], stdout=fx("apt_get_s_remove.txt"))
    runner.on(["apt-get", "-s", "autoremove"], stdout="Remv libold1 [1.0]\n")
    p = AptProvider(runner)
    assert p.available(["zsh", "btop", "fastfetch"]) == {"zsh", "btop"}
    assert len(p.search("zsh")) == 3
    info = p.info("zsh")
    assert info.installed and info.download_size == 818938
    assert p.sizes(["zsh"]) == {"zsh": (818938, 2524 * 1024)}
    impact = p.dependency_impact(["zsh"])
    assert impact.extra == ("zsh-common",) and impact.freed_bytes == 18_900_000
    assert p.orphans() == ["libold1"]
    assert p.clean_cache_argv() == ("apt-get", "autoclean")
    assert mutating(runner) == []


def test_apt_impact_error_is_reported():
    runner = FakeRunner()
    runner.on(["apt-get", "-s", "remove", "ghost"], returncode=100,
              stderr="E: Unable to locate package ghost")
    impact = AptProvider(runner).dependency_impact(["ghost"])
    assert not impact.ok and "Unable to locate" in impact.message


# --------------------------------------------------------------------- dnf

def test_dnf_installed_with_groups():
    runner = FakeRunner()
    runner.on(["rpm", "-q", "--qf", "%{NAME}\\t%{VERSION}-%{RELEASE}\\n", "zsh", "fastfetch"],
              stdout=fx("rpm_q.txt"), returncode=1)
    runner.on(["dnf", "group", "list", "--installed"], stdout="ID                   Name        Installed\n"
              "development-tools    Development Tools  yes\n")
    p = DnfProvider(runner)
    assert p.installed(["zsh", "fastfetch", "@development-tools", "@c-development"]) == {"zsh", "@development-tools"}


def test_dnf_available_info_impact():
    runner = FakeRunner()
    runner.on(["dnf", "repoquery", "-q", "--qf", "%{name}\\n", "zsh", "ghost"], stdout="zsh\n\n")
    runner.on(["dnf", "group", "info", "development-tools"], stdout="Id : development-tools\n")
    runner.on(["dnf", "group", "info", "nope"], returncode=1)
    runner.on(["dnf", "info", "-q", "zsh"], stdout=fx("dnf5_info_zsh.txt"))
    runner.on(["env", "LC_ALL=C", "dnf", "remove", "--assumeno", "zsh"], stdout=fx("dnf5_remove_assumeno.txt"),
              returncode=1)
    runner.on(["dnf", "search", "-q", "zsh"], stdout=fx("dnf_search.txt"))
    p = DnfProvider(runner)
    assert p.available(["zsh", "ghost", "@development-tools", "@nope"]) == {"zsh", "@development-tools"}
    info = p.info("zsh")
    assert info.installed and info.download_size == round(3.3 * 1024**2) and info.repository == "updates"
    impact = p.dependency_impact(["zsh"])
    assert impact.extra == ("zsh-syntax-highlighting",) and impact.freed_bytes == 9 * 1024**2
    assert [c for c in runner.calls if "--assumeno" in c.argv][0].sudo  # dnf4 needs root even to preview
    assert p.search("zsh")[0].name == "zsh"
    assert p.clean_cache_argv() == ("dnf", "clean", "packages")
    assert mutating(runner) == []


def test_dnf_impact_unknown_package_reported():
    runner = FakeRunner()
    runner.on(["env", "LC_ALL=C", "dnf", "remove", "--assumeno", "ghost"], returncode=1,
              stderr="No packages to remove for argument: ghost")
    impact = DnfProvider(runner).dependency_impact(["ghost"])
    assert not impact.ok and "ghost" in impact.message


# ----------------------------------------------------------------- flatpak

def test_flatpak_install_from_flathub_with_sudo():
    runner = FakeRunner(programs={"flatpak": "/usr/bin/flatpak"})
    runner.on(["flatpak", "list", "--app", "--columns=application"], stdout="org.gimp.GIMP\n")
    FlatpakProvider(runner).install(["org.gimp.GIMP", "com.spotify.Client"])
    assert mutating(runner) == [("sudo", "--", "flatpak", "install", "-y", "--noninteractive", "flathub",
                                 "com.spotify.Client")]


def test_flatpak_queries():
    runner = FakeRunner(programs={"flatpak": "/usr/bin/flatpak"})
    runner.on(["flatpak", "remote-info", "flathub", "org.gimp.GIMP"], stdout=fx("flatpak_remote_info.txt"))
    runner.on(["flatpak", "remote-ls", "--app", "--columns=application", "flathub"], stdout="org.gimp.GIMP\n")
    runner.on(["flatpak", "info", "org.gimp.GIMP"], returncode=1)
    runner.on(["flatpak", "search", "--columns=application,name,description", "gimp"], stdout=fx("flatpak_search.txt"))
    runner.on(["flatpak", "remotes", "--columns=name"], stdout="flathub\nfedora\n")
    p = FlatpakProvider(runner)
    assert p.available(["org.gimp.GIMP", "org.ghost.App"]) == {"org.gimp.GIMP"}
    assert p.info("org.gimp.GIMP").installed_size == 405_100_000
    assert p.search("gimp")[0].name == "org.gimp.GIMP"
    assert p.remotes() == {"flathub", "fedora"}
    assert p.dependency_impact(["org.gimp.GIMP"]).removed == ("org.gimp.GIMP",)
    assert p.clean_cache_argv() == ("flatpak", "uninstall", "--unused", "-y", "--noninteractive")
    assert mutating(runner) == []


@pytest.mark.parametrize("failure", [
    {"timed_out": True, "returncode": 124},
    {"returncode": 1, "stderr": "error: Could not resolve hostname"},
    {"returncode": 1, "stderr": "error: Unable to load summary from remote flathub"},
])
def test_flatpak_unreachable_is_one_call(failure):
    runner = FakeRunner(programs={"flatpak": "/usr/bin/flatpak"})
    runner.on(["flatpak", "remote-ls"], prefix=True, **failure)
    p = FlatpakProvider(runner)
    assert p.available(["a.b.One", "a.b.Two", "a.b.Three"]) == set()
    assert p.unreachable and len(runner.calls) == 1


def test_flatpak_not_found_is_unavailable_not_unreachable():
    runner = FakeRunner(programs={"flatpak": "/usr/bin/flatpak"})
    runner.on(["flatpak", "remote-ls"], prefix=True, stdout="org.gimp.GIMP\norg.other.App\n")
    p = FlatpakProvider(runner)
    assert p.available(["org.ghost.App", "org.gimp.GIMP"]) == {"org.gimp.GIMP"}
    assert not p.unreachable and len(runner.calls) == 1


def test_flatpak_sizes_and_impact_are_one_call_each():
    runner = FakeRunner(programs={"flatpak": "/usr/bin/flatpak"})
    runner.on(["flatpak", "remote-ls"], prefix=True,
              stdout="a.b.One\t1.0 MB\t2.0 MB\na.b.Two\t3 MB\t4 MB\nx.y.Other\t1 MB\t1 MB\n")
    runner.on(["flatpak", "list", "--app", "--columns=application,size"], stdout="a.b.One\t2 MB\na.b.Two\t4 MB\n")
    p = FlatpakProvider(runner)
    assert p.sizes(["a.b.One", "a.b.Two"]) == {"a.b.One": (1_000_000, 2_000_000), "a.b.Two": (3_000_000, 4_000_000)}
    assert len(runner.calls) == 1
    assert p.dependency_impact(["a.b.One", "a.b.Two"]).freed_bytes == 6_000_000
    assert len(runner.calls) == 2


def test_flatpak_absent_answers_without_running():
    runner = FakeRunner()
    p = FlatpakProvider(runner)
    assert p.installed(["x"]) == set() and p.available(["x"]) == set() and p.search("x") == []
    assert p.info("x") is None and p.clean_cache_argv() == () and runner.calls == []


# ------------------------------------------------------------- dry run

@pytest.mark.parametrize("cls", [PacmanProvider, AptProvider, DnfProvider])
def test_dry_run_mutations_do_not_execute(cls):
    runner = FakeRunner(dry_run=True, programs={"paccache": "/usr/bin/paccache"})
    p = cls(runner)
    p.install(["pkg"])
    p.remove_argv(["pkg"])
    p.refresh()
    p.upgrade()
    p.clean_cache()
    assert runner.executed_mutating == []
    assert any(not c.executed for c in runner.calls)  # recorded, not run


def test_actions_are_honest_about_rollback():
    runner = FakeRunner()
    runner.on(["pacman", "-Q", "zsh"], returncode=1)
    runner.on(["pacman", "-Q", "btop"], stdout="btop 1.3.2-1\n")
    runner.on(["pacman", "-Rsp", "--print-format", "%n", "btop"], stdout="btop\n")
    p = PacmanProvider(runner)
    install = p.install_action(["zsh"], label="AUR")
    assert install.kind == "package" and not install.reversible and install.details == ["zsh (AUR)"]
    remove = p.remove_action(["btop"])
    assert not remove.reversible and remove.argv[-1] == "btop"
    assert p.remove_action(["zsh"]) is None and p.install_action(["btop"]) is None
    assert p.upgrade_action().argv == ("pacman", "-Syu", "--noconfirm")
    assert p.refresh_action().needs_network


def test_dnf_available_query_failure_is_reported_not_read_as_missing():
    runner = FakeRunner()
    runner.on(["dnf", "repoquery"], prefix=True, returncode=1, stderr="Failed to download metadata")
    p = DnfProvider(runner)
    assert p.available(["zsh"]) == set() and "Failed to download metadata" in p.query_failure
    runner.on(["dnf", "repoquery"], prefix=True, timed_out=True, returncode=124)
    assert p.available(["zsh"]) == set() and "timed out" in p.query_failure
    runner.on(["dnf", "repoquery"], prefix=True, stdout="zsh\n")
    assert p.available(["zsh"]) == {"zsh"} and p.query_failure == ""
