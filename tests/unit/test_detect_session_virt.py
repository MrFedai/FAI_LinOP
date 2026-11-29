"""Session / desktop (SYS-009), virtualisation / container (SYS-012) and live-system (SYS-005) detection."""

from __future__ import annotations

import pytest

from fai_linop.core.runner import FakeRunner
from fai_linop.detect.session import detect_session
from fai_linop.detect.virt import detect_virtualisation
from sysroot import SysRoot

SDV = {"systemd-detect-virt": "/usr/bin/systemd-detect-virt"}


# ------------------------------------------------------------------ session
@pytest.mark.parametrize(("env", "desktop", "support", "session"), [
    ({"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"},
     "gnome", "primary", "wayland"),
    ({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}, "gnome", "primary", "x11"),
    ({"XDG_CURRENT_DESKTOP": "pop:GNOME", "WAYLAND_DISPLAY": "wayland-0"}, "gnome", "primary", "wayland"),
    ({"XDG_CURRENT_DESKTOP": "Hyprland", "HYPRLAND_INSTANCE_SIGNATURE": "abc", "XDG_SESSION_TYPE": "wayland"},
     "hyprland", "optional", "wayland"),
    ({"HYPRLAND_INSTANCE_SIGNATURE": "abc", "XDG_CURRENT_DESKTOP": "GNOME"}, "hyprland", "optional", "tty"),
    ({"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland"}, "kde", "supported", "wayland"),
    ({"XDG_CURRENT_DESKTOP": "XFCE", "DISPLAY": ":0"}, "xfce", "supported", "x11"),
    ({"XDG_CURRENT_DESKTOP": "X-Cinnamon", "DISPLAY": ":0"}, "cinnamon", "manual", "x11"),
    ({"XDG_SESSION_DESKTOP": "gnome", "XDG_SESSION_TYPE": "wayland"}, "gnome", "primary", "wayland"),
    ({"XDG_CURRENT_DESKTOP": "Weirdo:FooDE"}, "foode", "manual", "tty"),
    ({}, "", "none", "tty"),
    ({"SSH_CONNECTION": "10.0.0.2 5000 10.0.0.1 22", "XDG_SESSION_TYPE": "tty"}, "", "none", "ssh"),
])
def test_session(env, desktop, support, session):
    s = detect_session(env)
    assert (s.desktop, s.desktop_support, s.session_type) == (desktop, support, session)


def test_session_details():
    s = detect_session({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "WAYLAND_DISPLAY": "wayland-0",
                        "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"})
    assert s.desktop_name == "GNOME" and s.display_server == "wayland" and s.dbus and not s.remote
    ssh_x = detect_session({"SSH_TTY": "/dev/pts/1", "DISPLAY": "localhost:10.0"})
    assert ssh_x.remote and ssh_x.session_type == "x11"
    assert detect_session({}).desktop_name == "none"


# ------------------------------------------------------------------ virtualisation
def test_bare_metal_with_tool(tmp_path):
    runner = FakeRunner(programs=SDV)
    runner.on(["systemd-detect-virt", "--container"], stdout="none\n", returncode=1)
    runner.on(["systemd-detect-virt", "--vm"], stdout="none\n", returncode=1)
    v = detect_virtualisation(runner, SysRoot(tmp_path).basics().path)
    assert (v.container, v.vm, v.live, v.summary) == ("", "", False, "bare metal")
    assert all(not c.mutating for c in runner.calls) and len(runner.calls) == 2


@pytest.mark.parametrize(("container", "vm", "expect"), [
    ("docker", "none", ("docker", "")),
    ("podman", "none", ("podman", "")),
    ("lxc", "none", ("lxc", "")),
    ("none", "kvm", ("", "kvm")),
    ("none", "oracle", ("", "oracle")),
    ("none", "wsl", ("", "wsl")),
])
def test_systemd_detect_virt_outputs(tmp_path, container, vm, expect):
    runner = FakeRunner(programs=SDV)
    runner.on(["systemd-detect-virt", "--container"], stdout=container + "\n", returncode=0 if container != "none" else 1)
    runner.on(["systemd-detect-virt", "--vm"], stdout=vm + "\n", returncode=0 if vm != "none" else 1)
    v = detect_virtualisation(runner, tmp_path)
    assert (v.container, v.vm) == expect


@pytest.mark.parametrize(("marker", "name"), [("/.dockerenv", "docker"), ("/run/.containerenv", "podman")])
def test_container_marker_files_without_the_tool(tmp_path, marker, name):
    sr = SysRoot(tmp_path).basics(root_mount="overlay / overlay rw 0 0")
    sr.write(marker)
    runner = FakeRunner()  # systemd-detect-virt missing ("command not found")
    v = detect_virtualisation(runner, sr.path)
    assert v.container == name and v.vm == "" and not v.live  # overlay root inside a container is not "live"
    assert runner.calls == []


def test_run_systemd_container_file(tmp_path):
    sr = SysRoot(tmp_path)
    sr.write("/run/systemd/container", "systemd-nspawn\n")
    assert detect_virtualisation(FakeRunner(), sr.path).container == "systemd-nspawn"


def test_container_env_variable(tmp_path):
    assert detect_virtualisation(FakeRunner(), tmp_path, {"container": "podman"}).container == "podman"


def test_tool_failure_falls_back_to_files(tmp_path):
    sr = SysRoot(tmp_path)
    sr.write("/.dockerenv")
    runner = FakeRunner(programs=SDV)
    runner.on(["systemd-detect-virt"], prefix=True, returncode=124, timed_out=True)
    assert detect_virtualisation(runner, sr.path).container == "docker"


@pytest.mark.parametrize(("files", "vm"), [
    ({"/sys/class/dmi/id/sys_vendor": "QEMU\n", "/sys/class/dmi/id/product_name": "Standard PC (Q35)\n"}, "qemu"),
    ({"/sys/class/dmi/id/sys_vendor": "innotek GmbH\n", "/sys/class/dmi/id/product_name": "VirtualBox\n"}, "oracle"),
    ({"/sys/class/dmi/id/sys_vendor": "Microsoft Corporation\n",
      "/sys/class/dmi/id/product_name": "Virtual Machine\n"}, "microsoft"),
    ({"/proc/sys/kernel/osrelease": "6.6.36.6-microsoft-standard-WSL2\n"}, "wsl"),
    ({"/proc/cpuinfo": "processor : 0\nflags : fpu vme hypervisor sse\n"}, "unknown"),
    ({"/sys/class/dmi/id/sys_vendor": "Micro-Star International Co., Ltd.\n"}, ""),
])
def test_vm_from_files_without_the_tool(tmp_path, files, vm):
    sr = SysRoot(tmp_path)
    for path, content in files.items():
        sr.write(path, content)
    assert detect_virtualisation(FakeRunner(), sr.path).vm == vm


@pytest.mark.parametrize(("setup", "live"), [
    (lambda sr: sr.write("/run/archiso/bootmnt/.keep"), True),
    (lambda sr: sr.write("/proc/cmdline", "BOOT_IMAGE=/casper/vmlinuz boot=casper quiet splash\n"), True),
    (lambda sr: sr.write("/proc/cmdline", "root=live:CDLABEL=Fedora rd.live.image quiet\n"), True),
    (lambda sr: sr.write("/proc/mounts", "airootfs / overlay rw 0 0\n"), True),
    (lambda sr: sr.basics(), False),
])
def test_live_system(tmp_path, setup, live):
    sr = SysRoot(tmp_path)
    setup(sr)
    v = detect_virtualisation(FakeRunner(), sr.path)
    assert v.live is live
    if live:
        assert "live system" in v.summary and any(e.startswith("live:") for e in v.evidence)


def test_unreadable_proc_files_do_not_crash(tmp_path, monkeypatch):
    import pathlib

    sr = SysRoot(tmp_path).basics()

    def deny(self):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(pathlib.Path, "read_bytes", deny)
    v = detect_virtualisation(FakeRunner(), sr.path)
    assert (v.container, v.vm, v.live) == ("", "", False)
