"""Progress of long steps (v4.3.2 K-4): the package managers' / tools' output lines -> ``Step`` (phase, percent,
where, the tool's own speed). Nothing is made up: no percent / speed unless the tool printed one."""

from __future__ import annotations

import pytest

from fai_linop.package.apt import STATUS_FD, AptProvider, parse_status
from fai_linop.package.aur import parse_build
from fai_linop.package.base import Step, parse_git, program_of, progress_parser
from fai_linop.package.dnf import parse_progress as parse_dnf
from fai_linop.package.flatpak import parse_progress as parse_flatpak
from fai_linop.package.pacman import parse_progress as parse_pacman
from fai_linop.recovery.snapshot import parse_timeshift
from fai_linop.core.runner import FakeRunner


# ------------------------------------------------------------------ apt (status-fd)
@pytest.mark.parametrize(("line", "step"), [
    ("dlstatus:1:9.05654:Retrieving file 1 of 3", Step("Downloading", 9.05654, "Retrieving file 1 of 3")),
    ("pmstatus:dpkg-exec:0:Running dpkg", Step("Installing", 0.0, "Running dpkg")),
    ("pmstatus:libc6:20.0000:Preparing libc6", Step("Installing", 20.0, "Preparing libc6")),
    ("pmstatus:libc6:amd64:40.0000:Unpacking libc6:amd64 (2.39-0ubuntu8)",
     Step("Installing", 40.0, "Unpacking libc6:amd64 (2.39-0ubuntu8)")),
    ("Fetched 45.2 MB in 12s (3,800 kB/s)", Step("Downloading", 100.0, "fetched 45.2 MB", "3,800 kB/s")),
])
def test_apt_status_lines(line, step):
    assert parse_status(line) == step


@pytest.mark.parametrize("line", ["Reading package lists...", "Get:1 http://archive.ubuntu.com/ubuntu noble/main "
                                  "amd64 zsh amd64 5.9-6 [893 kB]", "Setting up zsh (5.9-6) ...", ""])
def test_apt_other_lines_are_not_progress(line):
    assert parse_status(line) is None


def test_apt_progress_has_no_speed_of_its_own():
    """status-fd carries no bytes: only apt's own "Fetched … (N kB/s)" average is a speed."""
    for line in ("dlstatus:3:55.5:Retrieving file 3 of 9", "pmstatus:zsh:70:Installing zsh"):
        assert parse_status(line).speed == ""


def test_apt_commands_ask_for_status_lines():
    apt = AptProvider(FakeRunner())
    for argv in (apt.install_argv(["zsh"]), apt.upgrade_argv(), apt.refresh_argv()):
        start = argv.index("apt-get") + 1
        assert argv[start:start + 2] == STATUS_FD


# ------------------------------------------------------------------ pacman / AUR
@pytest.mark.parametrize(("line", "step"), [
    ("( 3/12) installing zsh", Step("Installing", 16.7, "zsh")),
    ("(12/12) upgrading linux", Step("Upgrading", 91.7, "linux")),
    ("(1/1) removing gnome-tour", Step("Removing", 0.0, "gnome-tour")),
    ("( 2/12) checking package integrity", Step("Checking", 8.3, "checking package integrity")),
    (" zsh-5.9-5-x86_64 downloading...", Step("Downloading", None, "zsh-5.9-5-x86_64")),
])
def test_pacman_counters(line, step):
    assert parse_pacman(line) == step


def test_pacman_other_lines_are_not_progress():
    for line in (":: Synchronizing package databases...", "resolving dependencies...", "warning: zsh is up to date"):
        assert parse_pacman(line) is None


def test_aur_build_stages_have_no_percent_and_pass_pacman_counters():
    assert parse_build("==> Making package: yay-bin 12.4.2-1 (Sat 13 Dec 2026)") == Step("Building", None, "yay-bin")
    assert parse_build("==> Retrieving sources...") == Step("Downloading sources", None, "")
    assert parse_build("(1/1) installing yay-bin") == Step("Installing", 0.0, "yay-bin")


# ------------------------------------------------------------------ dnf
@pytest.mark.parametrize(("line", "step"), [
    ("(3/12): zsh-5.9-1.fc40.x86_64.rpm   1.2 MB/s | 300 kB     00:00",
     Step("Downloading", 25.0, "zsh-5.9-1.fc40.x86_64.rpm", "1.2 MB/s")),
    ("  Installing       : zsh-5.9-1.fc40.x86_64                         3/12 ",
     Step("Installing", 16.7, "zsh-5.9-1.fc40.x86_64")),
    ("  Running scriptlet: zsh-5.9-1.fc40.x86_64                         3/12 ",
     Step("Running scriptlets", 16.7, "zsh-5.9-1.fc40.x86_64")),
    ("[ 3/12] Installing zsh-0:5.9-1.fc41.x86_64  100% |  12.3 MiB/s | 300.0 KiB |  00m00s",
     Step("Installing", 25.0, "zsh-0:5.9-1.fc41.x86_64")),
    ("[ 2/12] zsh-0:5.9-1.fc41.x86_64  100% |   1.2 MiB/s | 300.0 KiB |  00m00s",
     Step("Downloading", 16.7, "zsh-0:5.9-1.fc41.x86_64", "1.2 MiB/s")),
])
def test_dnf_counters(line, step):
    assert parse_dnf(line) == step


def test_dnf_other_lines_are_not_progress():
    for line in ("Dependencies resolved.", "Transaction Summary", "Complete!"):
        assert parse_dnf(line) is None


# ------------------------------------------------------------------ flatpak / git / timeshift
def test_flatpak_percent_or_step_counter():
    assert parse_flatpak("Installing 2/5… 45%  1.2 MB/s  00:12") == Step("Installing", 45.0, "2/5", "1.2 MB/s")
    assert parse_flatpak("Installing 2/5…") == Step("Installing", 20.0, "2/5")
    assert parse_flatpak("Looking for matches…") is None


def test_git_progress_with_its_own_speed():
    line = "Receiving objects:  45% (450/1000), 1.20 MiB | 2.30 MiB/s"
    assert parse_git(line) == Step("Downloading", 45.0, "", "2.30 MiB/s")
    assert parse_git("remote: Counting objects: 100% (12/12), done.") == Step("Counting objects", 100.0)
    assert parse_git("Resolving deltas:  10% (1/10)") == Step("Resolving deltas", 10.0)
    assert parse_git("From https://github.com/ohmyzsh/ohmyzsh") is None


def test_timeshift_percent_and_stages():
    assert parse_timeshift("45.23% complete (2m 10s remaining)") == Step("Copying files", 45.23)
    assert parse_timeshift("Synching files with rsync...") == Step("Copying files")
    assert parse_timeshift("Estimating system size...") == Step("Estimating size")
    assert parse_timeshift("Tagged snapshot '2026-12-13_12-00-01': ondemand") is None


# ------------------------------------------------------------------ which parser for which command
@pytest.mark.parametrize(("argv", "program"), [
    (("sudo", "--", "env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install"), "apt-get"),
    (("env", "-C", "/tmp/build", "makepkg", "-si"), "makepkg"),
    (("pacman", "-Syu"), "pacman"),
    (("/usr/bin/git", "fetch"), "git"),
])
def test_program_of(argv, program):
    assert program_of(argv) == program


def test_every_long_tool_has_a_parser_and_others_none():
    for argv, parser in ((("apt-get", "upgrade"), parse_status), (("pacman", "-Syu"), parse_pacman),
                         (("yay", "-S"), parse_build), (("dnf", "upgrade"), parse_dnf),
                         (("flatpak", "install"), parse_flatpak), (("timeshift", "--create"), parse_timeshift)):
        assert progress_parser(argv) is parser
    assert progress_parser(("rm", "-rf", "x")) is None
