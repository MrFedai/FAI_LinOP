"""Fake system trees under tmp_path (/etc, /proc, /sys) and EDID blobs built per the VESA E-EDID 1.4 layout.

The EDID builder writes the same bytes a monitor sends (header, PNP manufacturer id, product code, serial,
descriptors, standard / established timings, CTA-861 extension, block checksums), so the parser is tested
against real-format data without copying a real monitor's serial into the repository.
"""

from __future__ import annotations

import os
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
OS_RELEASE = DATA / "os-release"


# ------------------------------------------------------------------ EDID
def dtd(clock_10khz: int, h_active: int, h_blank: int, v_active: int, v_blank: int, interlaced: bool = False) -> bytes:
    d = bytearray(18)
    d[0], d[1] = clock_10khz & 0xFF, clock_10khz >> 8
    d[2], d[3] = h_active & 0xFF, h_blank & 0xFF
    d[4] = ((h_active >> 8) << 4) | (h_blank >> 8)
    d[5], d[6] = v_active & 0xFF, v_blank & 0xFF
    d[7] = ((v_active >> 8) << 4) | (v_blank >> 8)
    d[8], d[9], d[10] = 48, 32, 0x35  # sync offset / width (not parsed)
    d[17] = 0x9A if interlaced else 0x1A
    return bytes(d)


def text_descriptor(tag: int, text: str) -> bytes:
    body = (text.encode("ascii") + b"\n").ljust(13, b" ")[:13]
    return bytes([0, 0, 0, tag, 0]) + body


def _checksum(block: bytearray) -> bytes:
    block[127] = (-sum(block[:127])) % 256
    return bytes(block)


def cta_extension(svds: list[int], dtds: list[bytes]) -> bytes:
    block = bytearray(128)
    vdb = bytes([(2 << 5) | len(svds), *svds]) if svds else b""
    block[0], block[1], block[2], block[3] = 0x02, 0x03, 4 + len(vdb), 0x00
    block[4:4 + len(vdb)] = vdb
    pos = 4 + len(vdb)
    for d in dtds:
        block[pos:pos + 18] = d
        pos += 18
    return _checksum(block)


def build_edid(
    *,
    vendor: str = "GSM",
    product: int = 0x5BBF,
    serial: int = 123456,
    name: str = "LG ULTRAGEAR",
    serial_text: str = "203NTABC1234",
    year: int = 2023,
    dtds: list[bytes] | None = None,
    standard: list[tuple[int, int]] | None = None,
    established: tuple[int, int, int] = (0x20, 0x08, 0x00),
    extensions: list[bytes] | None = None,
    bad_checksum: bool = False,
) -> bytes:
    """Defaults: 27" 2560x1440 144 Hz monitor (preferred), 60 Hz alternative, 1920x1080 / 1280x1024 standard
    timings, 640x480 / 1024x768 established timings."""
    base = bytearray(128)
    base[0:8] = bytes([0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x00])
    a, b, c = (ord(ch) - ord("A") + 1 for ch in vendor)
    pnp = (a << 10) | (b << 5) | c
    base[8], base[9] = pnp >> 8, pnp & 0xFF
    base[10:12] = product.to_bytes(2, "little")
    base[12:16] = serial.to_bytes(4, "little")
    base[16], base[17] = 10, year - 1990
    base[18], base[19] = 1, 4
    base[20], base[21], base[22] = 0xB5, 60, 34  # digital input, 60 x 34 cm
    base[35:38] = bytes(established)
    pairs = standard if standard is not None else [(0xD1, 0xC0), (0x81, 0x80)]  # 1920x1080@60, 1280x1024@60
    pairs = (pairs + [(0x01, 0x01)] * 8)[:8]
    for i, (b0, b1) in enumerate(pairs):
        base[38 + 2 * i], base[39 + 2 * i] = b0, b1
    descriptors = list(dtds) if dtds is not None else [dtd(59731, 2560, 160, 1440, 85), dtd(24150, 2560, 160, 1440, 41)]
    if name:
        descriptors.append(text_descriptor(0xFC, name))
    if serial_text:
        descriptors.append(text_descriptor(0xFF, serial_text))
    descriptors = (descriptors + [bytes([0, 0, 0, 0x10, 0] + [0] * 13)] * 4)[:4]  # 0x10 = dummy descriptor
    for i, d in enumerate(descriptors):
        base[54 + 18 * i:72 + 18 * i] = d
    exts = extensions or []
    base[126] = len(exts)
    blob = _checksum(base)
    if bad_checksum:
        blob = blob[:127] + bytes([(blob[127] + 1) % 256])
    return blob + b"".join(exts)


# ------------------------------------------------------------------ trees
class SysRoot:
    """Writes files of a fake Linux system under ``path``."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.mkdir(parents=True, exist_ok=True)

    def write(self, rel: str, content: str | bytes = "") -> Path:
        target = self.path / rel.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        return target

    def os_release(self, fixture: str, where: str = "/etc/os-release") -> SysRoot:
        self.write(where, (OS_RELEASE / fixture).read_bytes())
        return self

    def basics(self, *, kernel: str = "6.17.9-arch1-1", cpu: str = "AMD Ryzen 7 7800X3D 8-Core Processor",
               vendor: str = "AuthenticAMD", threads: int = 16, mem_kb: int = 32_768_000,
               root_mount: str = "/dev/nvme0n1p2 / btrfs rw,relatime 0 0") -> SysRoot:
        self.write("/proc/sys/kernel/osrelease", kernel + "\n")
        cpuinfo = "".join(f"processor\t: {i}\nvendor_id\t: {vendor}\nmodel name\t: {cpu}\n"
                          "flags\t\t: fpu vme sse sse2\n\n" for i in range(threads))
        self.write("/proc/cpuinfo", cpuinfo)
        self.write("/proc/meminfo", f"MemTotal:       {mem_kb} kB\nMemFree:         1000 kB\n")
        self.write("/proc/mounts", f"proc /proc proc rw 0 0\n{root_mount}\n")
        self.write("/proc/cmdline", "BOOT_IMAGE=/vmlinuz-linux root=UUID=1234 rw quiet\n")
        return self

    def nvme(self, rotational: str = "0") -> SysRoot:
        disk = self.write("/sys/devices/pci0000:00/nvme/nvme0n1/queue/rotational", rotational + "\n").parents[1]
        part = disk / "nvme0n1p2"
        part.mkdir(parents=True, exist_ok=True)
        block = self.path / "sys/class/block"
        block.mkdir(parents=True, exist_ok=True)
        os.symlink(part, block / "nvme0n1p2")
        return self

    def pci(self, slot: str, vendor: int, device: int, *, cls: str = "0x030000", driver: str | None = None,
            boot_vga: bool = False) -> SysRoot:
        dev = f"/sys/bus/pci/devices/{slot}"
        self.write(f"{dev}/class", cls + "\n")
        self.write(f"{dev}/vendor", f"0x{vendor:04x}\n")
        self.write(f"{dev}/device", f"0x{device:04x}\n")
        self.write(f"{dev}/boot_vga", "1\n" if boot_vga else "0\n")
        if driver:
            target = self.path / f"sys/bus/pci/drivers/{driver}"
            target.mkdir(parents=True, exist_ok=True)
            os.symlink(target, self.path / dev.lstrip("/") / "driver")
        return self

    def connector(self, name: str, *, edid: bytes = b"", status: str = "connected", enabled: str = "enabled",
                  modes: str = "") -> SysRoot:
        base = f"/sys/class/drm/{name}"
        self.write(f"{base}/status", status + "\n")
        self.write(f"{base}/enabled", enabled + "\n")
        self.write(f"{base}/edid", edid)
        self.write(f"{base}/modes", modes)
        return self
