"""Hardware inventory (SYS-010): architecture, kernel, CPU, memory, root storage.

Read from procfs / sysfs under ``root``; free space from ``statvfs`` of the root path. Every field has an
"unknown" value (empty string / 0 / None) so a minimal system or a container still gets a report.
"""

from __future__ import annotations

import os
import platform
from dataclasses import dataclass
from pathlib import Path

from fai_linop.detect import ROOT, read_line, read_text, under
from fai_linop.detect.virt import root_filesystem

CPU_VENDORS = {"GenuineIntel": "intel", "AuthenticAMD": "amd"}


@dataclass(frozen=True)
class Hardware:
    architecture: str = ""  # x86_64 | aarch64 | ...
    kernel: str = ""  # e.g. 6.12.4-arch1-1
    cpu_model: str = ""
    cpu_vendor: str = ""  # intel | amd | arm | ""
    cpu_threads: int = 0
    memory_mb: int = 0
    root_device: str = ""
    root_fstype: str = ""
    root_rotational: bool | None = None  # None = unknown (container, LVM, unreadable)
    disk_total_gb: float = 0.0
    disk_free_gb: float = 0.0

    @property
    def memory_text(self) -> str:
        return f"{self.memory_mb / 1024:.1f} GiB" if self.memory_mb else "unknown"

    @property
    def storage_text(self) -> str:
        if not self.disk_total_gb:
            return "unknown"
        kind = {True: "HDD", False: "SSD", None: ""}[self.root_rotational]
        fs = " ".join(x for x in (self.root_fstype, kind) if x)
        return f"{self.disk_free_gb:.0f} / {self.disk_total_gb:.0f} GB free" + (f" ({fs})" if fs else "")


def _cpu(cpuinfo: str) -> tuple[str, str, int]:
    model, vendor, threads = "", "", 0
    for line in cpuinfo.splitlines():
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key == "processor":
            threads += 1
        elif key == "model name" and not model:
            model = value
        elif key == "vendor_id" and not vendor:
            vendor = CPU_VENDORS.get(value, value.lower())
        elif key == "CPU implementer" and not vendor:
            vendor = "arm"
        elif key in ("Hardware", "Model") and not model:  # ARM boards name the SoC / board here
            model = value
    return model, vendor, threads


def _memory_mb(meminfo: str) -> int:
    for line in meminfo.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) > 1 and parts[1].isdigit():
                return int(parts[1]) // 1024
    return 0


def _rotational(root: Path, device: str) -> bool | None:
    name = Path(device).name if device.startswith("/dev/") else ""
    if not name:
        return None
    block = under(root, f"/sys/class/block/{name}")
    if not block.exists():
        return None
    queue = block / "queue" / "rotational"
    if not queue.exists():  # a partition's queue lives on its parent disk
        try:
            queue = block.resolve().parent / "queue" / "rotational"
        except OSError:
            return None
    value = read_line(queue)
    return None if value not in ("0", "1") else value == "1"


def _disk(root: Path) -> tuple[float, float]:
    try:
        st = os.statvfs(root)
    except OSError:
        return 0.0, 0.0
    gb = 1024**3
    return st.f_blocks * st.f_frsize / gb, st.f_bavail * st.f_frsize / gb


def detect_hardware(root: Path = ROOT, machine: str | None = None) -> Hardware:
    model, vendor, threads = _cpu(read_text(under(root, "/proc/cpuinfo")) or "")
    device, fstype = root_filesystem(root)
    total, free = _disk(root)
    return Hardware(
        architecture=platform.machine() if machine is None else machine,
        kernel=read_line(under(root, "/proc/sys/kernel/osrelease")),
        cpu_model=model, cpu_vendor=vendor, cpu_threads=threads,
        memory_mb=_memory_mb(read_text(under(root, "/proc/meminfo")) or ""),
        root_device=device, root_fstype=fstype, root_rotational=_rotational(root, device),
        disk_total_gb=total, disk_free_gb=free,
    )
