"""`linop check` / `--check` (SYS-019), the system header (SYS-014) and the detection facts handed to modules.

cli.main() is called directly (never a subprocess) with a fake root, a scripted environment and FakeRunner.
"""

from __future__ import annotations

import io

from fai_linop.cli import main
from fai_linop.core.log import read_log
from fai_linop.core.module import Module, Plan, Problem
from fai_linop.core.registry import Registry
from fai_linop.core.runner import FakeRunner
from fai_linop.detect.system import detect_system
from helpers import output
from sysroot import SysRoot, build_edid

GNOME_WAYLAND = {"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0",
                 "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}


def owner_like_machine(tmp_path):
    """Arch + NVIDIA + GNOME (D20), one EDID monitor, bare metal."""
    sr = SysRoot(tmp_path / "root").os_release("arch").basics().nvme("0")
    sr.pci("0000:01:00.0", 0x10DE, 0x2786, driver="nvidia", boot_vga=True)
    sr.connector("card1-DP-1", edid=build_edid())
    runner = FakeRunner(programs={"pacman": "/usr/bin/pacman", "systemd-detect-virt": "/usr/bin/systemd-detect-virt"})
    runner.on(["systemd-detect-virt"], prefix=True, stdout="none\n", returncode=1)
    return sr, runner


def check(console, root, runner, env, *args):
    return main(["check", *args], console=console, runner=runner, system="Linux", euid=1000, root=root, env=env,
                machine="x86_64")


def test_check_report_on_supported_system(console, tmp_path, paths):
    sr, runner = owner_like_machine(tmp_path)
    assert check(console, sr.path, runner, GNOME_WAYLAND) == 0
    text = output(console)
    for expected in ("Compatibility", "Operating System", "Arch Linux", "rolling", "GNOME", "primary", "wayland",
                     "pacman", "NVIDIA [10de:2786] (nvidia)", "NVIDIA open modules ok", "LG ULTRAGEAR 2560x1440@144",
                     "1 connected", "Support level: supported"):
        assert expected in text, expected
    assert "Kernel" not in text  # details only with -v (D30)
    assert runner.executed_mutating == [] and all(not c.mutating for c in runner.calls)
    events = read_log(sorted(paths.logs_dir.glob("*.jsonl"))[0])
    assert any(e["msg"] == "support" and e["support"] == "supported" for e in events)
    assert any(e["msg"] == "check detail" and e["item"] == "Kernel" for e in events)  # -v rows are in the log


def test_check_verbose_adds_hardware_rows(console, tmp_path):
    sr, runner = owner_like_machine(tmp_path)
    assert check(console, sr.path, runner, GNOME_WAYLAND, "-v") == 0
    text = output(console)
    for expected in ("Kernel", "6.17.9-arch1-1", "7800X3D", "31.2 GiB", "btrfs SSD", "D-Bus session", "bare metal",
                     "GSM 5bbf #203NTABC1234", "2560x1440@59.95"):
        assert expected in text, expected


def test_global_verbose_before_the_command(console, tmp_path):
    sr, runner = owner_like_machine(tmp_path)
    assert main(["-v", "check"], console=console, runner=runner, system="Linux", euid=1000, root=sr.path,
                env={}) == 0
    assert "Kernel" in output(console)


def test_dash_dash_check_is_the_same_report(console, tmp_path):
    sr, runner = owner_like_machine(tmp_path)
    assert main(["--check"], console=console, runner=runner, system="Linux", euid=1000, root=sr.path,
                env=GNOME_WAYLAND) == 0
    assert "Support level: supported" in output(console)


def test_check_on_unknown_system_still_reports(console, tmp_path):
    empty = tmp_path / "nothing"
    empty.mkdir()
    assert check(console, empty, FakeRunner(), {}) == 0
    text = output(console)
    assert "unknown Linux" in text and "Support level: unknown" in text
    assert "no /etc/os-release" in text and "none detected" in text
    assert "Unknown distribution" in text


def test_check_on_derivative_and_unknown_distro(console, tmp_path):
    sr = SysRoot(tmp_path / "eos").os_release("endeavouros")
    assert check(console, sr.path, FakeRunner(programs={"pacman": "/usr/bin/pacman"}), {}) == 0
    assert "Support level: experimental" in output(console) and "derivative of arch" in output(console)
    sr2 = SysRoot(tmp_path / "suse").os_release("unknown-opensuse")
    assert check(console, sr2.path, FakeRunner(), {}) == 0
    assert "openSUSE Tumbleweed" in output(console)


def test_check_in_container(console, tmp_path):
    sr = SysRoot(tmp_path / "root").os_release("debian-13").basics(root_mount="overlay / overlay rw 0 0")
    sr.write("/.dockerenv")
    runner = FakeRunner(programs={"apt-get": "/usr/bin/apt-get"})
    assert check(console, sr.path, runner, {}) == 0
    text = output(console)
    assert "Debian GNU/Linux" in text and "apt" in text and "container (docker)" in text
    assert "Live system" not in text


def test_supported_distro_without_its_package_manager_is_lowered(console, tmp_path):
    sr = SysRoot(tmp_path / "root").os_release("fedora")
    assert check(console, sr.path, FakeRunner(), {}) == 0
    text = output(console)
    assert "dnf missing" in text and "Support level: experimental" in text


def test_detector_crash_becomes_a_problem_line(console, tmp_path, monkeypatch):
    sr, runner = owner_like_machine(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("sysfs exploded")

    monkeypatch.setattr("fai_linop.detect.system.detect_gpus", boom)
    assert check(console, sr.path, runner, GNOME_WAYLAND) == 0
    text = output(console)
    assert "GPU detection failed: RuntimeError: sysfs exploded" in text and "Support level: supported" in text


def test_menu_shows_system_header(console, tmp_path):
    sr = SysRoot(tmp_path / "root").os_release("ubuntu-24.04")
    code = main(["menu"], console=console, runner=FakeRunner(programs={"apt-get": "/usr/bin/apt-get"}),
                stdin=io.StringIO("0\n"), system="Linux", euid=1000, root=sr.path,
                env={"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"})
    assert code == 0
    text = output(console)
    assert "Ubuntu 24.04 · GNOME (X11) · apt\n" in text  # v4.3.2: ONE line by default
    assert "GPU" not in text and "Monitors" not in text and "Operating System" not in text
    assert text.index("Ubuntu 24.04 ·") < text.index("1. Personal Configuration")
    assert "Support level" not in text  # supported: no warning line


def test_menu_system_header_verbose_has_every_fact(console, tmp_path):
    sr = SysRoot(tmp_path / "root").os_release("ubuntu-24.04")
    code = main(["-v", "menu"], console=console, runner=FakeRunner(programs={"apt-get": "/usr/bin/apt-get"}),
                stdin=io.StringIO("0\n"), system="Linux", euid=1000, root=sr.path,
                env={"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"})
    assert code == 0
    text = output(console)
    for line in ("Operating System: Ubuntu", "Version: 24.04", "Desktop: GNOME", "Session: x11",
                 "Package Manager: apt", "GPU: none detected", "Monitors: none detected"):
        assert line in text, line


def test_menu_system_header_keeps_a_missing_package_manager_on_its_line(console, tmp_path):
    sr = SysRoot(tmp_path / "root").os_release("ubuntu-24.04")
    code = main(["menu"], console=console, runner=FakeRunner(), stdin=io.StringIO("0\n"), system="Linux",
                euid=1000, root=sr.path, env={"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "XDG_SESSION_TYPE": "x11"})
    assert code == 0
    text = output(console)
    assert "Ubuntu 24.04 · GNOME (X11) · apt missing" in text and "Support level: experimental" in text


def test_live_system_warns_before_plan(console, tmp_path):
    sr = SysRoot(tmp_path / "root").os_release("arch")
    sr.write("/run/archiso/bootmnt/.keep")
    assert main(["plan"], console=console, runner=FakeRunner(), system="Linux", euid=1000, root=sr.path, env={}) == 0
    assert "Live system detected" in output(console)


class FamilyAware(Module):
    """A module that reads the detection facts in validate() — the way M3+ modules select providers."""

    id = "demo.family"
    title = "Family aware"
    menu = "apps"

    def validate(self, ctx, answers):
        info = ctx.facts["system"]
        return [] if info.distribution.family == "arch" else [Problem(f"needs Arch, found {info.distribution.family}")]

    def plan(self, ctx, answers):
        return Plan(self.id)


def test_modules_get_detection_facts(console, tmp_path):
    sr, runner = owner_like_machine(tmp_path)
    assert main(["check"], console=console, runner=runner, registry=Registry([FamilyAware]), system="Linux",
                euid=1000, root=sr.path, env={}) == 0
    assert "Family aware: available" in output(console)
    empty = tmp_path / "e"
    empty.mkdir()
    assert main(["check"], console=console, runner=FakeRunner(), registry=Registry([FamilyAware]), system="Linux",
                euid=1000, root=empty, env={}) == 0
    assert "Family aware: unsupported here — needs Arch, found None" in output(console)


def test_detect_system_family_strings_for_the_package_layer(tmp_path):
    for fixture, family in (("arch", "arch"), ("ubuntu-26.04", "debian"), ("fedora", "fedora"), ("pop", "debian")):
        root = SysRoot(tmp_path / fixture).os_release(fixture).path
        assert detect_system(FakeRunner(), root=root).distribution.family == family
