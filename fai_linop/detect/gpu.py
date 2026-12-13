"""GPU detection (SYS-011) from ``/sys/bus/pci/devices`` (display class 0x03xx).

Vendor from the PCI vendor id (NVIDIA 0x10de, AMD 0x1002, Intel 0x8086), the bound kernel driver from the
``driver`` link, the marketing name from the ``pci.ids`` database (hwdata) — a file read that does not wake a
suspended device (v4.4.1: ``lspci`` read every device's config space and woke the sleeping dGPU and nine other
devices, ~3 s at every start); ``lspci -mm -nn -D`` only when no ``pci.ids`` file is found (optional).
NVIDIA open kernel modules support Turing and newer: PCI device id >= 0x1E00 (threshold verified against
v3.1.0 ``fai_linop/hardware/linux.py`` NVIDIA_OPEN_MIN_DEVICE; Volta / Pascal / Maxwell are below it).
Whether the loaded NVIDIA module is the open or the proprietary one is read from /proc/driver/nvidia/version.
The NVIDIA path is the owner's (D20): NATIVE tests run on the owner's machine, not here.
"""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from pathlib import Path

from fai_linop.core.runner import CommandRunner
from fai_linop.detect import ROOT, read_line, read_text, under

VENDORS = {0x10DE: "nvidia", 0x1002: "amd", 0x1022: "amd", 0x8086: "intel",
           0x1AF4: "virtual", 0x15AD: "virtual", 0x1234: "virtual", 0x80EE: "virtual", 0x1414: "virtual"}
VENDOR_NAMES = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel", "virtual": "Virtual"}
NVIDIA_OPEN_MIN_DEVICE = 0x1E00
PROBE_TIMEOUT = 10.0


@dataclass(frozen=True)
class GPU:
    slot: str  # PCI address, e.g. 0000:01:00.0
    vendor_id: int
    device_id: int
    vendor: str  # nvidia | amd | intel | virtual | other
    driver: str = ""  # bound kernel driver: nvidia | nouveau | amdgpu | i915 | xe | "" (none)
    name: str = ""  # from lspci, "" when lspci is missing
    boot_vga: bool = False

    @property
    def nvidia_open_capable(self) -> bool:
        return self.vendor == "nvidia" and self.device_id >= NVIDIA_OPEN_MIN_DEVICE

    @property
    def pci_id(self) -> str:
        return f"{self.vendor_id:04x}:{self.device_id:04x}"

    @property
    def label(self) -> str:
        vendor = VENDOR_NAMES.get(self.vendor, "Unknown vendor")
        name = self.name or f"[{self.pci_id}]"
        text = name if name.lower().startswith(vendor.lower()) else f"{vendor} {name}"
        return text + (f" ({self.driver})" if self.driver else " (no driver)")


@dataclass(frozen=True)
class GPUs:
    devices: tuple[GPU, ...] = ()
    nvidia_driver: str = ""  # version of the loaded NVIDIA module ("" when not loaded)
    nvidia_module: str = ""  # open | proprietary | "" (not loaded)
    problems: tuple[str, ...] = ()

    @property
    def vendors(self) -> tuple[str, ...]:
        return tuple(sorted({g.vendor for g in self.devices}))

    @property
    def hybrid(self) -> bool:
        return len({g.vendor for g in self.devices if g.vendor in ("nvidia", "amd", "intel")}) > 1


def _hex(text: str) -> int | None:
    try:
        return int(text, 16)
    except ValueError:
        return None


def _driver(dev: Path) -> str:
    try:
        return os.path.basename(os.readlink(dev / "driver"))
    except OSError:
        return ""


PCI_IDS = ("/usr/share/hwdata/pci.ids", "/usr/share/misc/pci.ids", "/usr/share/pci.ids")


def pci_ids_names(root: Path, wanted: set[tuple[int, int]]) -> dict[tuple[int, int], str] | None:
    """(vendor id, device id) -> "Vendor Device" from the first ``pci.ids`` file; None when there is no such file.
    Only vendor lines (no indent) and device lines (one tab) are read; the file is read once, top to bottom."""
    for candidate in PCI_IDS:
        path = under(root, candidate)
        try:
            handle = path.open(encoding="utf-8", errors="replace")
        except OSError:
            continue
        names: dict[tuple[int, int], str] = {}
        vendors = {v for v, _ in wanted}
        vendor_id, vendor_name = None, ""
        with handle:
            for line in handle:
                if not line.strip() or line.startswith("#"):
                    continue
                if line.startswith("C "):  # device classes follow the vendor list
                    break
                if not line.startswith("\t"):
                    vendor_id = _hex("0x" + line[:4])
                    vendor_name = line[4:].strip() if vendor_id in vendors else ""
                elif not line.startswith("\t\t") and vendor_name:
                    device_id = _hex("0x" + line[1:5])
                    if (vendor_id, device_id) in wanted:
                        names[(vendor_id, device_id)] = f"{vendor_name} {line[5:].strip()}".strip()
        return names
    return None


def lspci_names(runner: CommandRunner) -> dict[str, str]:
    """slot -> "Vendor Device" from ``lspci -mm -nn -D``; empty when lspci is missing or fails."""
    if runner.which("lspci") is None:
        return {}
    result = runner.run(["lspci", "-mm", "-nn", "-D"], mutating=False, timeout=PROBE_TIMEOUT)
    if not result.ok:
        return {}
    names: dict[str, str] = {}
    for line in result.stdout.splitlines():
        try:
            fields = shlex.split(line)
        except ValueError:
            continue
        if len(fields) >= 4:
            vendor, device = (_strip_id(f) for f in fields[2:4])
            names[fields[0]] = f"{vendor} {device}".strip()
    return names


def _strip_id(field: str) -> str:
    """'NVIDIA Corporation [10de]' -> 'NVIDIA Corporation'."""
    head, sep, tail = field.rpartition(" [")
    return head if sep and tail.endswith("]") else field


def _nvidia_module(root: Path) -> tuple[str, str]:
    text = read_text(under(root, "/proc/driver/nvidia/version")) or ""
    version = read_line(under(root, "/sys/module/nvidia/version"))
    if not text and not version:
        return "", ""
    kind = "open" if "Open Kernel Module" in text else "proprietary" if text else ""
    if not version:
        for token in text.split():
            if token.count(".") >= 1 and token.replace(".", "").isdigit():
                version = token
                break
    return version, kind


def detect_gpus(runner: CommandRunner, root: Path = ROOT) -> GPUs:
    base = under(root, "/sys/bus/pci/devices")
    problems: list[str] = []
    try:
        entries = sorted(base.iterdir())
    except OSError:
        return GPUs(problems=("/sys/bus/pci/devices not readable: no GPU information",))
    found: list[tuple[Path, int, int]] = []
    for dev in entries:
        if not read_line(dev / "class").lower().startswith("0x03"):
            continue
        vendor_id, device_id = _hex(read_line(dev / "vendor")), _hex(read_line(dev / "device"))
        if vendor_id is None or device_id is None:
            problems.append(f"{dev.name}: vendor / device id not readable")
            continue
        found.append((dev, vendor_id, device_id))
    by_id = pci_ids_names(root, {(v, d) for _, v, d in found}) if found else {}
    by_slot = lspci_names(runner) if found and by_id is None else {}  # no pci.ids: lspci (wakes devices)
    devices = [GPU(slot=dev.name, vendor_id=v, device_id=d, vendor=VENDORS.get(v, "other"), driver=_driver(dev),
                   name=(by_id or {}).get((v, d)) or by_slot.get(dev.name, ""),
                   boot_vga=read_line(dev / "boot_vga") == "1")
               for dev, v, d in found]
    version, kind = _nvidia_module(root)
    return GPUs(devices=tuple(devices), nvidia_driver=version, nvidia_module=kind, problems=tuple(problems))
