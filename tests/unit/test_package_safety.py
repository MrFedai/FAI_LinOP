"""Rule 2 / rule 4 scans (M3 gate item 4): no ``pacman -Scc`` and no keyring deletion on any path; dry-run plans
execute nothing; third-party sources never appear without approval."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from fai_linop.core.runner import FakeRunner
from fai_linop.package import PackageManager
from fai_linop.package.aur import bootstrap_actions
from fai_linop.package.mapping import Catalog
from fai_linop.package.pacman import keyring_repair_actions, lock_actions, LockState, mirror_actions
from fai_linop.package.repos import KNOWN, RepoState, enable_actions

REPO = Path(__file__).resolve().parents[2]
SOURCES = sorted((REPO / "fai_linop").rglob("*.py")) + [REPO / "scripts" / "verify_catalog.py", REPO / "main.py"]
FORBIDDEN_FLAGS = {"-Scc", "-Sccc", "--clean --clean"}


def literal_sequences(path: Path):
    """Every tuple / list literal of string constants in a source file (argv candidates)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Tuple, ast.List)):
            items = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if items:
                yield node.lineno, items


def bad_argv(argv) -> str:
    argv = [str(a) for a in argv]
    if FORBIDDEN_FLAGS & set(argv):
        return "pacman -Scc (rule 2)"
    if "rm" in argv and any("gnupg" in a for a in argv):
        return "keyring deletion (rule 2)"
    if "sync" in " ".join(argv) and "rm" in argv and any("/var/lib/pacman/sync" in a for a in argv):
        return "sync database deletion"
    return ""


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: str(p.relative_to(REPO)))
def test_no_forbidden_argv_literals_in_sources(path):
    for lineno, items in literal_sequences(path):
        assert not bad_argv(items), f"{path.relative_to(REPO)}:{lineno}: {bad_argv(items)}"


def test_scanner_catches_forbidden_argv():
    assert bad_argv(["pacman", "-Scc", "--noconfirm"])
    assert bad_argv(["rm", "-rf", "/etc/pacman.d/gnupg"])
    assert not bad_argv(["paccache", "-rk2"])


def every_planned_argv(tmp_path) -> list[tuple[str, ...]]:
    """argv of every Action the package domain can plan, on every family, with every repo approved."""
    argvs: list[tuple[str, ...]] = []
    catalog = Catalog.load()
    conf = tmp_path / "pacman.conf"
    conf.write_text("[options]\n#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n[blackarch]\nInclude = x\n")
    approved = set(KNOWN) | {"copr:atim/starship"}
    programs = {"paccache": "/x", "flatpak": "/x", "yay": "/x"}
    for family, distro_id in (("arch", None), ("debian", "debian"), ("debian", "ubuntu"), ("fedora", None)):
        runner = FakeRunner(dry_run=True, programs=programs)
        pm = PackageManager(runner, family, distro_id=distro_id, version="41", catalog=catalog,
                            state_dir=tmp_path / "s", repo_state=RepoState(runner, pacman_conf=conf, apt_root=tmp_path))
        everything = list(catalog.packages)
        plans = [pm.plan_install(everything, approved=approved, custom=["cmake"]), pm.plan_remove(everything),
                 pm.plan_clean(), pm.plan_upgrade(), pm.plan_base()]
        for plan in plans:
            argvs += [a.argv for a in plan.actions if a.argv]
        assert runner.executed_mutating == [], family  # planning never runs a changing command
        assert all(not c.mutating for c in runner.calls), family
    actions = (keyring_repair_actions(conf.read_text(), conf) + mirror_actions(tmp_path / "m")
               + lock_actions(LockState(True, False)) + bootstrap_actions(tmp_path, "yay", "abc")
               + bootstrap_actions(tmp_path, "paru"))
    for repo_id, distro in (("multilib", "arch"), ("aur", "arch"), ("flathub", "fedora"),
                            ("rpmfusion-free", "fedora"), ("rpmfusion-nonfree", "fedora"),
                            ("ppa:a/b", "ubuntu"), ("copr:a/b", "fedora")):
        actions += enable_actions(repo_id, distro=distro, state_dir=tmp_path, version="41", pacman_conf=conf)
    with pytest.raises(ValueError, match="security.blackarch"):  # one verified BlackArch path (security/blackarch.py)
        enable_actions("blackarch", distro="arch", state_dir=tmp_path, version="41", pacman_conf=conf)
    argvs += [a.argv for a in actions if a.argv]
    return argvs


def test_no_planned_command_is_forbidden(tmp_path):
    argvs = every_planned_argv(tmp_path)
    assert len(argvs) > 30
    offenders = [(a, bad_argv(a)) for a in argvs if bad_argv(a)]
    assert offenders == []


def test_install_plans_without_approval_have_no_repo_lines(tmp_path):
    catalog = Catalog.load()
    conf = tmp_path / "pacman.conf"
    conf.write_text("[options]\n#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n")
    for family, distro_id in (("arch", None), ("debian", "ubuntu"), ("fedora", None)):
        runner = FakeRunner(dry_run=True)
        pm = PackageManager(runner, family, distro_id=distro_id, catalog=catalog, flatpak_fallback=False,
                            state_dir=tmp_path / "s", repo_state=RepoState(runner, pacman_conf=conf, apt_root=tmp_path))
        plan = pm.plan_install(list(catalog.packages))
        assert [a for a in plan.actions if a.kind == "repo" or a.id.startswith(("repo.", "aur."))
                and a.id != "aur.install"] == [], family
        assert not any(a.id in ("aur.install", "flatpak.install") for a in plan.actions), family
        assert plan.refused_repos, family  # the needs are reported, not silently dropped
