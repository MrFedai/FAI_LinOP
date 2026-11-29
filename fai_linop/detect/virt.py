"""Virtualisation, container and live-system detection (SYS-012, SYS-005).

Container: ``systemd-detect-virt --container`` when installed, then the files a runtime leaves behind
(``/.dockerenv`` Docker, ``/run/.containerenv`` Podman, ``/run/systemd/container`` systemd / LXC).
VM: ``systemd-detect-virt --vm``, else the ``hypervisor`` CPU flag, DMI vendor strings and WSL's kernel name.
Live system: live-boot markers (archiso, casper, live-boot, dracut live) or a tmpfs / overlay / squashfs root
outside a container (v2.5 had this check commented out; it only warns, changes on a live system are lost).

Containers and VMs do not validate hardware, GPU, monitors or desktop behaviour (rule 3); hardware and
desktop modules read these facts to skip or warn.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from fai_linop.core.runner import CommandRunner
from fai_linop.detect import ROOT, read_line, read_text, under

PROBE_TIMEOUT = 10.0
LIVE_MARKERS = ("/run/archiso", "/run/casper", "/run/live", "/run/initramfs/live", "/cdrom/casper")
LIVE_CMDLINE = ("archisobasedir", "boot=casper", "boot=live", "rd.live.image")
LIVE_ROOT_FS = ("tmpfs", "overlay", "squashfs", "aufs")
# (DMI sys_vendor or product_name substring, VM name)
DMI_VMS = (("QEMU", "qemu"), ("KVM", "kvm"), ("VMware", "vmware"), ("innotek GmbH", "oracle"),
           ("VirtualBox", "oracle"), ("Xen", "xen"), ("Parallels", "parallels"), ("Virtual Machine", "microsoft"),
           ("Bochs", "bochs"))


@dataclass(frozen=True)
class Virtualisation:
    container: str = ""  # docker | podman | lxc | systemd-nspawn | ... | "" (none)
    vm: str = ""  # kvm | qemu | oracle | vmware | microsoft | wsl | unknown | "" (none)
    live: bool = False
    evidence: tuple[str, ...] = ()  # how each fact was found (shown with -v)

    @property
    def summary(self) -> str:
        parts = []
        if self.container:
            parts.append(f"container ({self.container})")
        if self.vm:
            parts.append(f"VM ({self.vm})")
        if self.live:
            parts.append("live system")
        return ", ".join(parts) or "bare metal"


def _detect_virt(runner: CommandRunner, flag: str) -> str | None:
    """``systemd-detect-virt --vm|--container``: name, "" for none, None when the tool is missing/unusable."""
    if runner.which("systemd-detect-virt") is None:
        return None
    result = runner.run(["systemd-detect-virt", flag], mutating=False, timeout=PROBE_TIMEOUT)
    value = result.stdout.strip().splitlines()[0].strip() if result.stdout.strip() else ""
    if result.ok and value and value != "none":
        return value
    if result.returncode == 1 or value == "none":  # "none" exits 1
        return ""
    return None  # timed out / crashed: fall back to files


def _container_from_files(root: Path) -> tuple[str, str]:
    if under(root, "/.dockerenv").exists():
        return "docker", "/.dockerenv"
    if under(root, "/run/.containerenv").exists():
        return "podman", "/run/.containerenv"
    name = read_line(under(root, "/run/systemd/container"))
    if name:
        return name, "/run/systemd/container"
    return "", ""


def _vm_from_files(root: Path) -> tuple[str, str]:
    kernel = read_line(under(root, "/proc/sys/kernel/osrelease")).lower()
    if "microsoft" in kernel or "wsl" in kernel:
        return "wsl", "/proc/sys/kernel/osrelease"
    dmi = " ".join(read_line(under(root, f"/sys/class/dmi/id/{f}")) for f in ("sys_vendor", "product_name"))
    for needle, name in DMI_VMS:
        if needle.lower() in dmi.lower():
            return name, "/sys/class/dmi/id"
    cpuinfo = read_text(under(root, "/proc/cpuinfo")) or ""
    for line in cpuinfo.splitlines():
        if line.startswith("flags") and " hypervisor" in f" {line.split(':', 1)[-1]}":
            return "unknown", "/proc/cpuinfo hypervisor flag"
    return "", ""


def root_filesystem(root: Path) -> tuple[str, str]:
    """(device, fstype) of ``/`` from /proc/mounts; the last mount on / wins."""
    device, fstype = "", ""
    for line in (read_text(under(root, "/proc/mounts")) or "").splitlines():
        parts = line.split()
        if len(parts) > 2 and parts[1] == "/":
            device, fstype = parts[0], parts[2]
    return device, fstype


def detect_virtualisation(runner: CommandRunner, root: Path = ROOT, env: Mapping[str, str] | None = None) -> \
        Virtualisation:
    evidence: list[str] = []
    container = _detect_virt(runner, "--container")
    if container:
        evidence.append(f"systemd-detect-virt --container: {container}")
    if not container:
        found, source = _container_from_files(root)
        if found:
            container = found
            evidence.append(f"{source}: {found}")
    if not container and env and env.get("container"):  # set by systemd-nspawn / podman / flatpak runtimes
        container = env["container"]
        evidence.append(f"$container: {container}")

    vm = _detect_virt(runner, "--vm")
    if vm:
        evidence.append(f"systemd-detect-virt --vm: {vm}")
    elif vm is None and not container:  # tool missing: files; inside a container the host's DMI would lie
        found, source = _vm_from_files(root)
        if found:
            vm = found
            evidence.append(f"{source}: {found}")

    cmdline = read_line(under(root, "/proc/cmdline"))
    live_reason = next((m for m in LIVE_MARKERS if under(root, m).exists()), "")
    if not live_reason:
        args = cmdline.split()
        live_reason = next((f"kernel cmdline {c}" for c in LIVE_CMDLINE if any(a.startswith(c) for a in args)), "")
    if not live_reason and not container:
        _, fstype = root_filesystem(root)
        if fstype in LIVE_ROOT_FS:
            live_reason = f"root filesystem is {fstype}"
    if live_reason:
        evidence.append(f"live: {live_reason}")
    return Virtualisation(container=container or "", vm=vm or "", live=bool(live_reason), evidence=tuple(evidence))
