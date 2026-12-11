"""scripts/verify_catalog.py with FakeRunner (UNIT only: no real package manager is asked here)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from fai_linop.core.runner import FakeRunner, Result
from fai_linop.package.mapping import Catalog, Package

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_catalog.py"


@pytest.fixture(scope="module")
def vc():
    spec = importlib.util.spec_from_file_location("verify_catalog", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up while the class is created
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


def small_catalog() -> Catalog:
    rows = {
        "zsh": {"arch": "zsh", "debian": "zsh", "ubuntu": "zsh", "fedora": "zsh"},
        "ghost": {"arch": "ghost-pkg", "debian": "ghost-pkg", "ubuntu": "ghost-pkg", "fedora": "ghost-pkg"},
        "chrome": {"arch": {"aur": "google-chrome"}, "debian": {"flatpak": "com.google.Chrome"},
                   "ubuntu": {"flatpak": "com.google.Chrome"}, "fedora": {"flatpak": "com.google.Chrome"}},
        "steam": {"arch": {"repo": "steam", "requires": "multilib"}, "debian": {"unavailable": "i386"},
                  "ubuntu": {"unavailable": "i386"}, "fedora": {"unavailable": "rpmfusion"}},
    }
    return Catalog({pid: Package(pid, {"description": pid, **body}) for pid, body in rows.items()})


def test_arch_rows(vc, tmp_path, monkeypatch):
    runner = FakeRunner()
    runner.on(["pacman", "-Si", "zsh", "ghost-pkg"], stdout="Name : zsh\n")
    monkeypatch.setattr(vc, "RepoState", lambda r: _State(enabled=set()))
    rows = vc.verify(small_catalog(), "arch", runner, aur_lookup=lambda names: {"google-chrome"},
                     progress=lambda _m: None)
    got = {r.id: r.result for r in rows}
    assert got == {"zsh": vc.OK, "ghost": vc.MISSING, "chrome": vc.OK, "steam": vc.NOT_CHECKED}
    assert all(not c.mutating for c in runner.calls)


def test_debian_flatpak_and_unavailable_rows(vc, monkeypatch):
    runner = FakeRunner(programs={"flatpak": "/usr/bin/flatpak"})
    runner.on(["apt-cache", "policy", "zsh", "ghost-pkg"], stdout="zsh:\n  Installed: (none)\n  Candidate: 5.9\n")
    runner.on(["flatpak", "remotes", "--columns=name"], stdout="flathub\n")
    runner.on(["flatpak", "remote-ls", "--app", "--columns=application", "flathub"], stdout="com.google.Chrome\n")
    monkeypatch.setattr(vc, "RepoState", lambda r: _State(enabled=set()))
    rows = vc.verify(small_catalog(), "debian", runner, progress=lambda _m: None)
    got = {r.id: r.result for r in rows}
    assert got == {"zsh": vc.OK, "ghost": vc.MISSING, "chrome": vc.OK, "steam": vc.UNAVAILABLE}
    assert vc.summary(rows) == {vc.OK: 2, vc.MISSING: 1, vc.UNAVAILABLE: 1}
    md = vc.markdown(rows, "debian", "13")
    assert md.startswith("## debian 13 — verified") and "| ghost | repo | ghost-pkg | MISSING |" in md


def test_unreachable_aur_and_no_flatpak_are_not_checked(vc, monkeypatch):
    def boom(names):
        raise OSError("offline")

    monkeypatch.setattr(vc, "RepoState", lambda r: _State(enabled=set()))
    rows = vc.verify(small_catalog(), "arch", FakeRunner(), aur_lookup=boom, progress=lambda _m: None)
    chrome = [r for r in rows if r.id == "chrome"][0]
    assert chrome.result == vc.NOT_CHECKED and "offline" in chrome.detail
    rows = vc.verify(small_catalog(), "fedora", FakeRunner(), progress=lambda _m: None)
    assert [r for r in rows if r.id == "chrome"][0].result == vc.NOT_CHECKED


def test_drivers_toml_names_are_asked_per_distro(vc):
    from fai_linop.package.drivers import DriverTable, Rule

    table = DriverTable(rules=(
        Rule("a", "A", firmware=("x-",), packages={"debian": "firmware-a", "ubuntu": "linux-firmware"}),
        Rule("b", "B", firmware=("y-",), packages={"debian": "firmware-b", "arch": "linux-firmware-b"}),
    ))
    runner = FakeRunner()
    runner.on(["apt-cache", "policy", "firmware-a", "firmware-b"],
              stdout="firmware-a:\n  Installed: (none)\n  Candidate: 1\nfirmware-b:\n  Installed: (none)\n  Candidate: (none)\n")
    rows = vc.verify_drivers(table, "debian", runner, progress=lambda _m: None)
    assert [(r.id, r.name, r.result) for r in rows] == [("drivers:a", "firmware-a", vc.OK),
                                                        ("drivers:b", "firmware-b", vc.MISSING)]
    assert vc.verify_drivers(table, "fedora", runner, progress=lambda _m: None) == []
    real = DriverTable.load()
    names = {n for r in real.rules for d, n in r.packages.items() if d == "arch"}
    assert names, "the shipped drivers.toml has Arch packages to verify"


def test_os_release_parsing(vc, tmp_path):
    p = tmp_path / "os-release"
    p.write_text('ID=endeavouros\nID_LIKE="arch"\nVERSION_ID=2024\n')
    assert vc.os_release(p) == ("arch", "2024")
    p.write_text('ID=ubuntu\nID_LIKE=debian\nVERSION_ID="24.04"\n')
    assert vc.os_release(p) == ("ubuntu", "24.04")
    p.write_text("ID=gentoo\n")
    assert vc.os_release(p)[0] == ""
    assert vc.os_release(tmp_path / "missing") == ("", "")


def test_refresh_only_as_root_in_a_container(vc):
    runner = FakeRunner()
    assert "nothing refreshed" in vc.refresh_if_root("debian", runner, euid=1000) and runner.calls == []
    assert vc.refresh_if_root("debian", runner, euid=0) == "refreshed: apt-get update"
    assert vc.refresh_if_root("fedora", runner, euid=0) == "refreshed: dnf makecache"


def test_main_reports_and_exit_code(vc, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(vc, "os_release", lambda: ("debian", "13"))
    monkeypatch.setattr(vc, "refresh_if_root", lambda distro, runner: "not root")
    monkeypatch.setattr(vc.Catalog, "load", classmethod(lambda cls: small_catalog()))
    monkeypatch.setattr(vc, "RepoState", lambda r: _State(enabled=set()))
    runner = FakeRunner()
    runner.on(["apt-cache", "policy"], prefix=True, respond=lambda argv: Result(argv, 0, "zsh:\n  Candidate: 5\n"))
    report = tmp_path / "out.md"
    assert vc.main(["--report", str(report)], runner=runner) == 1  # ghost-pkg MISSING
    out = capsys.readouterr().out
    assert "verify_catalog: debian 13" in out and "MISSING" in out and report.is_file()
    assert vc.main(["--json"], runner=runner) == 1
    monkeypatch.setattr(vc, "os_release", lambda: ("", ""))
    assert vc.main([], runner=runner) == 2


class _State:
    def __init__(self, enabled):
        self._enabled = enabled

    def enabled(self, repo_id):
        return repo_id in self._enabled
