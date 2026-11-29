"""Parsers of real-format package-manager output (M3 gate item 1). Fixtures: tests/fixtures/package/."""

from __future__ import annotations

from pathlib import Path

import pytest

from fai_linop.package import apt, dnf, flatpak, pacman
from fai_linop.package.base import Impact, human_size, none_list, parse_key_values, parse_size

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "package"
MiB = 1024**2


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


@pytest.mark.parametrize(("text", "expected"), [
    ("7.82 MiB", round(7.82 * MiB)),
    ("489.71 KiB", round(489.71 * 1024)),
    ("3.2 M", round(3.2 * MiB)),  # dnf4: binary
    ("120 k", 120 * 1024),
    ("18.9 MB", 18_900_000),  # apt / flatpak: SI
    ("1,650 kB", 1_650_000),
    ("0 B", 0),
    ("512", 512),
    ("1.5 GiB", round(1.5 * 1024**3)),
    ("", None),
    ("about 3 MiB", None),
    ("3 parsecs", None),
])
def test_parse_size(text, expected):
    assert parse_size(text) == expected


def test_human_size_and_none_list():
    assert human_size(None) == "unknown size"
    assert human_size(512) == "512 B"
    assert human_size(3 * MiB) == "3.0 MiB"
    assert none_list("None") == ()
    assert none_list("pcre2  libcap>=2.0  gdbm") == ("pcre2", "libcap", "gdbm")


def test_key_values_continuations():
    kv = parse_key_values("Optional Deps   : a: x\n                  b: y\nName : z\n")
    assert kv["Optional Deps"] == "a: x b: y" and kv["Name"] == "z"


# ------------------------------------------------------------------ pacman

def test_pacman_qi():
    (info,) = pacman.parse_info(fx("pacman_Qi_zsh.txt"), installed=True)
    assert info.name == "zsh" and info.version == "5.9-5" and info.installed
    assert info.installed_size == round(7.82 * MiB) and info.download_size is None
    assert info.depends == ("pcre2", "libcap", "gdbm") and info.repository == "local"


def test_pacman_si_multiple_records_and_sizes():
    zsh, btop = pacman.parse_info(fx("pacman_Si_multi.txt"), installed=False)
    assert (zsh.name, zsh.repository, zsh.download_size) == ("zsh", "extra", round(2.97 * MiB))
    assert btop.name == "btop" and btop.installed_size == round(1610.36 * 1024)
    assert btop.depends == ("gcc-libs", "glibc")


def test_pacman_search_and_query():
    hits = pacman.parse_search(fx("pacman_Ss_zsh.txt"))
    assert [h.name for h in hits] == ["zsh", "zsh-autosuggestions", "zsh-completions"]
    assert hits[0].installed and not hits[1].installed and hits[0].repository == "extra"
    assert hits[2].description == "Additional completion definitions for Zsh"
    assert pacman.parse_query("zsh 5.9-5\ngit 2.47.1-1\n") == {"zsh": "5.9-5", "git": "2.47.1-1"}
    assert pacman.not_found("error: package 'foo' was not found\nerror: target not found: bar") == {"foo", "bar"}


def test_aur_helper_output_uses_pacman_format():
    (info,) = pacman.parse_info(fx("yay_Si_aur.txt"), installed=False)
    assert info.name == "google-chrome" and info.repository == "aur" and info.download_size is None
    hits = pacman.parse_search(fx("yay_Ss_aur.txt"))
    assert [h.name for h in hits] == ["google-chrome", "google-chrome-beta"]
    assert hits[0].installed and hits[0].repository == "aur"


# --------------------------------------------------------------------- apt

def test_apt_policy():
    policy = apt.parse_policy(fx("apt_cache_policy.txt"))
    assert policy["zsh"] == ("5.9-6ubuntu2", "5.9-6ubuntu2")
    assert policy["btop"] == ("", "1.3.0-1")
    assert policy["fastfetch"] == ("", "")


def test_dpkg_query_ignores_config_files_state():
    assert apt.parse_dpkg_query(fx("dpkg_query.txt")) == {"zsh": "5.9-6ubuntu2", "git": "1:2.43.0-1ubuntu7.1"}


def test_apt_show_sizes():
    (info,) = apt.parse_show(fx("apt_cache_show_zsh.txt"), installed={"zsh"})
    assert info.name == "zsh" and info.installed and info.description == "shell with lots of features"
    assert info.download_size == 818938 and info.installed_size == 2524 * 1024
    assert info.depends[:2] == ("zsh-common", "libc6")


def test_apt_search():
    hits = apt.parse_search(fx("apt_cache_search.txt"))
    assert [h.name for h in hits] == ["zsh", "zsh-autosuggestions", "zsh-common"]


@pytest.mark.parametrize(("fixture", "removed", "freed"), [
    ("apt_get_s_remove.txt", ("zsh", "zsh-common"), 18_900_000),
    ("apt3_get_s_remove.txt", ("btop",), 1_650_000),  # apt 3 "Summary:" layout (Debian 13)
])
def test_apt_simulation(fixture, removed, freed):
    assert apt.parse_simulation(fx(fixture)) == (removed, freed)


# --------------------------------------------------------------------- dnf

def test_dnf5_info_installed_and_available():
    installed, available = dnf.parse_info(fx("dnf5_info_zsh.txt"))
    assert installed.installed and installed.version == "5.9-15.fc41" and installed.repository == "fedora"
    assert installed.installed_size == round(8.4 * MiB)
    assert not available.installed and available.download_size == round(3.3 * MiB)
    assert available.repository == "updates" and available.description == "Powerful interactive shell"


def test_dnf4_info_size_is_download_size_when_available():
    (info,) = dnf.parse_info(fx("dnf4_info_btop.txt"))
    assert info.name == "btop" and not info.installed and info.download_size == round(1.0 * MiB)
    assert info.version == "1.3.2-1.fc40"


def test_rpm_query():
    assert dnf.parse_rpm_query(fx("rpm_q.txt")) == {"zsh": "5.9-15.fc41", "git": "2.47.1-1.fc41"}


def test_dnf_search_both_formats():
    hits = dnf.parse_search(fx("dnf_search.txt"))
    assert [h.name for h in hits] == ["zsh", "zsh-syntax-highlighting", "zsh-lovers"]


@pytest.mark.parametrize(("fixture", "removed", "freed"), [
    ("dnf5_remove_assumeno.txt", ("zsh", "zsh-syntax-highlighting"), 9 * MiB),
    ("dnf4_remove_assumeno.txt", ("btop", "libgcc-extra"), round(3.2 * MiB)),
])
def test_dnf_assumeno(fixture, removed, freed):
    assert dnf.parse_assumeno(fx(fixture)) == (removed, freed)


# ----------------------------------------------------------------- flatpak

def test_flatpak_remote_info():
    info = flatpak.parse_remote_info(fx("flatpak_remote_info.txt"))
    assert info is not None and info.name == "org.gimp.GIMP" and info.version == "2.10.38"
    assert info.download_size == 135_400_000 and info.installed_size == 405_100_000
    assert info.description.startswith("GIMP")
    assert flatpak.parse_remote_info("error: nothing") is None


def test_flatpak_columns():
    rows = flatpak.parse_columns(fx("flatpak_search.txt") + "No matches found\n")
    assert rows[0] == ["org.gimp.GIMP", "GNU Image Manipulation Program", "Create images and edit photographs"]
    assert len(rows) == 2


def test_impact_extra():
    impact = Impact(("zsh",), ("zsh", "zsh-common"), 10)
    assert impact.extra == ("zsh-common",)
