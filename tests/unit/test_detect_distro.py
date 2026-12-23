"""Distribution detection (SYS-006, SYS-007): os-release fixtures -> family + support tier; package manager."""

from __future__ import annotations

import pytest

from fai_linop.core.runner import FakeRunner
from fai_linop.detect.distro import classify, detect_distribution, detect_package_manager, parse_os_release
from sysroot import SysRoot

# fixture, ID, family, tier, version shown
CASES = [
    ("arch", "arch", "arch", "supported", "rolling"),
    ("debian-13", "debian", "debian", "supported", "13"),
    ("ubuntu-24.04", "ubuntu", "debian", "supported", "24.04"),
    ("ubuntu-26.04", "ubuntu", "debian", "supported", "26.04"),
    ("fedora", "fedora", "fedora", "supported", "43"),
    ("endeavouros", "endeavouros", "arch", "experimental", "rolling"),
    ("manjaro", "manjaro", "arch", "experimental", "rolling"),
    ("linuxmint", "linuxmint", "debian", "experimental", "22.2"),
    ("pop", "pop", "debian", "experimental", "24.04"),
    ("unknown-opensuse", "opensuse-tumbleweed", None, "unknown", "20251120"),
]


@pytest.mark.parametrize(("fixture", "os_id", "family", "tier", "version"), CASES, ids=[c[0] for c in CASES])
def test_fixture_family_and_tier(tmp_path, fixture, os_id, family, tier, version):
    root = SysRoot(tmp_path).os_release(fixture).path
    d = detect_distribution(root)
    assert (d.id, d.family, d.tier, d.version) == (os_id, family, tier, version)
    assert d.source == "/etc/os-release" and d.reason


def test_derivative_reason_names_id_like(tmp_path):
    d = detect_distribution(SysRoot(tmp_path).os_release("linuxmint").path)
    assert d.id_like == ("ubuntu", "debian") and d.reason == "derivative of ubuntu (ID_LIKE)"
    assert d.name == "Linux Mint" and d.display_name == "Linux Mint"


def test_family_comes_from_id_like_not_from_the_name():
    # a name that mentions Arch, but nothing in ID / ID_LIKE: no guess
    d = classify({"ID": "archcraftish", "NAME": "Arch Linux Remix"})
    assert d.family is None and d.tier == "unknown"
    # an unfamiliar ID with ID_LIKE=arch: arch family
    assert classify({"ID": "garuda", "ID_LIKE": "arch", "NAME": "Garuda Linux"}).family == "arch"
    assert classify({"ID": "rocky", "ID_LIKE": "rhel centos fedora"}).family == "fedora"


@pytest.mark.parametrize(("values", "tier"), [
    ({"ID": "debian", "VERSION_ID": "12"}, "experimental"),
    ({"ID": "debian"}, "experimental"),  # testing / sid: no VERSION_ID
    ({"ID": "ubuntu", "VERSION_ID": "22.04", "ID_LIKE": "debian"}, "experimental"),
    ({"ID": "ubuntu", "VERSION_ID": "25.10", "ID_LIKE": "debian"}, "experimental"),
    ({"ID": "fedora", "VERSION_ID": "41"}, "experimental"),
    ({"ID": "fedora", "VERSION_ID": "42"}, "experimental"),  # the two releases at the limit (FEDORA_MIN)
    ({"ID": "fedora", "VERSION_ID": "43"}, "supported"),
    ({"ID": "fedora", "VERSION_ID": "44"}, "supported"),
    ({"ID": "fedora", "VERSION_ID": "rawhide"}, "experimental"),
])
def test_supported_release_set(values, tier):
    d = classify(values)
    assert d.tier == tier and d.family is not None


def test_unsupported_version_reason():
    d = classify({"ID": "debian", "VERSION_ID": "12"})
    assert "version 12" in d.reason and "13" in d.reason


def test_broken_file_is_unknown_not_a_crash(tmp_path):
    d = detect_distribution(SysRoot(tmp_path).os_release("broken").path)
    assert d.family is None and d.tier == "unknown" and "empty or unreadable" in d.reason
    assert d.display_name == "unknown Linux"


def test_missing_file_is_unknown(tmp_path):
    d = detect_distribution(tmp_path)
    assert d.family is None and d.tier == "unknown" and d.source == "" and "no /etc/os-release" in d.reason


def test_usr_lib_fallback(tmp_path):
    root = SysRoot(tmp_path).os_release("fedora", where="/usr/lib/os-release").path
    d = detect_distribution(root)
    assert d.family == "fedora" and d.source == "/usr/lib/os-release"


def test_unreadable_file_falls_back(tmp_path, monkeypatch):
    sr = SysRoot(tmp_path).os_release("arch").os_release("debian-13", where="/usr/lib/os-release")
    import pathlib

    real = pathlib.Path.read_bytes
    denied = sr.path / "etc" / "os-release"

    def read_bytes(self):
        if self == denied:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(pathlib.Path, "read_bytes", read_bytes)
    assert detect_distribution(sr.path).id == "debian"


def test_parser_unquotes_and_skips_bad_lines():
    values = parse_os_release('A="x y"\nB=\'z\'\nC=plain\n# c\nD="unbalanced\nbad line\nE="esc \\"q\\""\n')
    assert values == {"A": "x y", "B": "z", "C": "plain", "E": 'esc "q"'}


@pytest.mark.parametrize(("family", "programs", "name", "consistent"), [
    ("arch", {"pacman": "/usr/bin/pacman"}, "pacman", True),
    ("debian", {"apt-get": "/usr/bin/apt-get"}, "apt", True),
    ("fedora", {"dnf": "/usr/bin/dnf"}, "dnf", True),
    ("arch", {"apt-get": "/usr/bin/apt-get"}, "", False),  # ID_LIKE says arch, only apt present
    ("debian", {}, "", False),  # minimal container: tool missing
    (None, {"pacman": "/usr/bin/pacman"}, "", False),  # unknown family: nothing selected
])
def test_package_manager_presence_and_family_consistency(family, programs, name, consistent):
    pm = detect_package_manager(FakeRunner(programs=programs), family)
    assert pm.name == name and pm.consistent is consistent
    assert set(pm.present) <= {"pacman", "apt", "dnf"}


def test_package_manager_probe_runs_no_command():
    runner = FakeRunner(programs={"pacman": "/usr/bin/pacman"})
    detect_package_manager(runner, "arch")
    assert runner.calls == []


def test_ubuntu_derivative_uses_ubuntu_packages_and_its_ubuntu_base_version():
    """Owner 2026-11-30: Mint / Pop!_OS use Ubuntu's mapping column and ubuntu-drivers, not Debian's."""
    from fai_linop.package.mapping import column_for

    mint = classify({"ID": "linuxmint", "ID_LIKE": "ubuntu debian", "VERSION_ID": "22", "UBUNTU_CODENAME": "noble"})
    assert mint.family == "debian" and mint.tier == "experimental"
    assert mint.package_id == "ubuntu" and mint.package_version == "24.04"
    assert column_for(mint.family, mint.package_id) == "ubuntu"
    debian = classify({"ID": "debian", "VERSION_ID": "13"})
    assert debian.package_id == "debian" and debian.package_version == "13"
    ubuntu = classify({"ID": "ubuntu", "ID_LIKE": "debian", "VERSION_ID": "26.04", "UBUNTU_CODENAME": "resolute"})
    assert ubuntu.package_id == "ubuntu" and ubuntu.package_version == "26.04"
