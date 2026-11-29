"""Monitor detection by identity (DSP-001, D13) from ``/sys/class/drm/card*-*/edid``.

Identity = EDID manufacturer (PNP id) + product code + serial (the serial-number descriptor when present,
else the numeric serial). The connector (``DP-1``, ``eDP-2``) is recorded for the report only: D13 matches
monitors by identity, never by connector name, because connector names change with the driver.

Modes come from the EDID: detailed timing descriptors (the first one is the preferred mode), standard and
established timings, and the CTA-861 extension (detailed timings + video data block VICs). The kernel's
``modes`` list (sizes without refresh rates) is kept as a fallback. The ACTIVE mode is not in sysfs: the
display providers read it from the compositor (Mutter, hyprctl — M6a, DSP-002…).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from fai_linop.detect import ROOT, read_bytes, read_line, read_text, under

EDID_HEADER = bytes([0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x00])
BLOCK = 128
CONNECTOR_DIR = re.compile(r"^card\d+-(?P<connector>.+)$")

# Established timings (EDID bytes 35-37), bit 7 first: (width, height, refresh, interlaced)
ESTABLISHED = (
    (720, 400, 70, False), (720, 400, 88, False), (640, 480, 60, False), (640, 480, 67, False),
    (640, 480, 72, False), (640, 480, 75, False), (800, 600, 56, False), (800, 600, 60, False),
    (800, 600, 72, False), (800, 600, 75, False), (832, 624, 75, False), (1024, 768, 87, True),
    (1024, 768, 60, False), (1024, 768, 70, False), (1024, 768, 75, False), (1280, 1024, 75, False),
    (1152, 870, 75, False),
)
# Standard-timing aspect bits (EDID 1.3+): 00 16:10, 01 4:3, 10 5:4, 11 16:9
ASPECTS = ((16, 10), (4, 3), (5, 4), (16, 9))
# CTA-861 VICs common on monitors and TVs: (width, height, refresh, interlaced)
VICS = {
    1: (640, 480, 60, False), 2: (720, 480, 60, False), 3: (720, 480, 60, False), 4: (1280, 720, 60, False),
    5: (1920, 1080, 60, True), 16: (1920, 1080, 60, False), 17: (720, 576, 50, False), 18: (720, 576, 50, False),
    19: (1280, 720, 50, False), 20: (1920, 1080, 50, True), 31: (1920, 1080, 50, False),
    32: (1920, 1080, 24, False), 33: (1920, 1080, 25, False), 34: (1920, 1080, 30, False),
    63: (1920, 1080, 120, False), 64: (1920, 1080, 100, False), 93: (3840, 2160, 24, False),
    94: (3840, 2160, 25, False), 95: (3840, 2160, 30, False), 96: (3840, 2160, 50, False),
    97: (3840, 2160, 60, False), 117: (3840, 2160, 100, False), 118: (3840, 2160, 120, False),
}


@dataclass(frozen=True)
class Mode:
    width: int
    height: int
    refresh: float  # Hz, 2 decimals
    interlaced: bool = False
    preferred: bool = False
    source: str = ""  # dtd | standard | established | cta

    @property
    def text(self) -> str:
        return f"{self.width}x{self.height}{'i' if self.interlaced else ''}@{self.refresh:g}"

    @property
    def key(self) -> tuple[int, int, int, bool]:
        return self.width, self.height, round(self.refresh), self.interlaced


@dataclass(frozen=True)
class Edid:
    vendor: str  # PNP id, e.g. "GSM"
    product_code: int
    serial_number: int  # numeric serial (0 = not set)
    serial_text: str = ""  # serial-number descriptor (0xFF)
    name: str = ""  # monitor-name descriptor (0xFC)
    year: int = 0  # manufacture (or model) year
    version: str = ""  # e.g. "1.4"
    modes: tuple[Mode, ...] = ()
    checksum_ok: bool = True

    @property
    def serial(self) -> str:
        return self.serial_text or (str(self.serial_number) if self.serial_number else "")

    @property
    def preferred(self) -> Mode | None:
        return next((m for m in self.modes if m.preferred), self.modes[0] if self.modes else None)


@dataclass(frozen=True)
class Monitor:
    connector: str  # report only — never used for matching (D13)
    edid: Edid | None = None
    kernel_modes: tuple[str, ...] = ()  # /sys/class/drm/<conn>/modes ("2560x1440", …)
    enabled: bool | None = None
    problems: tuple[str, ...] = ()

    @property
    def identity(self) -> tuple[str, int, str] | None:
        """(vendor, product code, serial): the D13 match key; None without a readable EDID."""
        if self.edid is None:
            return None
        return self.edid.vendor, self.edid.product_code, self.edid.serial

    @property
    def identity_text(self) -> str:
        ident = self.identity
        if ident is None:
            return "no EDID"
        vendor, product, serial = ident
        return f"{vendor} {product:04x}" + (f" #{serial}" if serial else " (no serial)")

    @property
    def label(self) -> str:
        if self.edid is None:
            return f"unknown monitor ({self.connector})"
        name = self.edid.name or self.identity_text
        best = self.edid.preferred
        return f"{name}" + (f" {best.text}" if best else "")


# ------------------------------------------------------------------ EDID parsing
def _pnp(b8: int, b9: int) -> str:
    value = (b8 << 8) | b9
    letters = [(value >> 10) & 0x1F, (value >> 5) & 0x1F, value & 0x1F]
    if not all(1 <= n <= 26 for n in letters):
        return "???"
    return "".join(chr(ord("A") + n - 1) for n in letters)


def _descriptor_text(d: bytes) -> str:
    return d[5:18].split(b"\n", 1)[0].decode("cp437", errors="replace").strip()


def _dtd(d: bytes, preferred: bool) -> Mode | None:
    clock = (d[0] | (d[1] << 8)) * 10_000  # Hz
    if clock == 0:
        return None
    h_active = d[2] | ((d[4] & 0xF0) << 4)
    h_blank = d[3] | ((d[4] & 0x0F) << 8)
    v_active = d[5] | ((d[7] & 0xF0) << 4)
    v_blank = d[6] | ((d[7] & 0x0F) << 8)
    total = (h_active + h_blank) * (v_active + v_blank)
    if not h_active or not v_active or not total:
        return None
    interlaced = bool(d[17] & 0x80)
    height = v_active * 2 if interlaced else v_active
    return Mode(h_active, height, round(clock / total, 2), interlaced, preferred, "dtd")


def _standard(b0: int, b1: int, revision: int) -> Mode | None:
    if (b0, b1) == (0x01, 0x01) or b0 == 0:
        return None
    width = (b0 + 31) * 8
    aspect = b1 >> 6
    if aspect == 0 and revision < 3:  # EDID < 1.3: 00 means 1:1
        height = width
    else:
        w, h = ASPECTS[aspect]
        height = width * h // w
    return Mode(width, height, float((b1 & 0x3F) + 60), source="standard")


def _cta_block(block: bytes) -> list[Mode]:
    modes: list[Mode] = []
    dtd_start = block[2]
    if dtd_start >= 4:
        i = 4
        while i < min(dtd_start, BLOCK - 1):
            tag, length = block[i] >> 5, block[i] & 0x1F
            if tag == 2:  # video data block
                for svd in block[i + 1:i + 1 + length]:
                    vic = svd & 0x7F if 129 <= svd <= 192 else svd  # 129-192: native flag + VIC 1-64
                    if vic in VICS:
                        w, h, r, il = VICS[vic]
                        modes.append(Mode(w, h, float(r), il, source="cta"))
            i += 1 + length
        pos = dtd_start
        while 0 < pos <= BLOCK - 1 - 18:
            mode = _dtd(block[pos:pos + 18], False)
            if mode is None:
                break
            modes.append(mode)
            pos += 18
    return modes


def parse_edid(data: bytes) -> Edid:
    """Parse an EDID blob. Raises ValueError for a blob that is not EDID (short or wrong header)."""
    if len(data) < BLOCK or data[:8] != EDID_HEADER:
        raise ValueError("not an EDID block (short or wrong header)")
    base = data[:BLOCK]
    revision = base[19]
    modes: list[Mode] = []
    name = serial_text = ""
    for n, offset in enumerate((54, 72, 90, 108)):
        d = base[offset:offset + 18]
        if d[0] or d[1]:
            mode = _dtd(d, preferred=(n == 0))
            if mode:
                modes.append(mode)
        elif d[3] == 0xFC:
            name = _descriptor_text(d)
        elif d[3] == 0xFF:
            serial_text = _descriptor_text(d)
    for i in range(38, 54, 2):
        mode = _standard(base[i], base[i + 1], revision)
        if mode:
            modes.append(mode)
    bits = (base[35] << 9) | (base[36] << 1) | (base[37] >> 7)
    for idx, (w, h, r, il) in enumerate(ESTABLISHED):
        if bits & (1 << (16 - idx)):
            modes.append(Mode(w, h, float(r), il, source="established"))
    for ext in range(1, min(base[126], len(data) // BLOCK - 1) + 1):
        block = data[ext * BLOCK:(ext + 1) * BLOCK]
        if block[0] == 0x02:
            modes.extend(_cta_block(block))
    unique: dict[tuple[int, int, int, bool], Mode] = {}
    for mode in modes:
        unique.setdefault(mode.key, mode)
    ordered = sorted(unique.values(), key=lambda m: (not m.preferred, -m.width * m.height, -m.refresh))
    return Edid(
        vendor=_pnp(base[8], base[9]),
        product_code=base[10] | (base[11] << 8),
        serial_number=int.from_bytes(base[12:16], "little"),
        serial_text=serial_text,
        name=name,
        year=base[17] + 1990 if base[17] else 0,
        version=f"{base[18]}.{revision}",
        modes=tuple(ordered),
        checksum_ok=sum(base) % 256 == 0,
    )


# ------------------------------------------------------------------ sysfs
def detect_monitors(root: Path = ROOT) -> tuple[list[Monitor], list[str]]:
    """Connected monitors and global problems (unreadable /sys/class/drm, identity clashes)."""
    base = under(root, "/sys/class/drm")
    try:
        entries = sorted(base.iterdir())
    except OSError:
        return [], ["/sys/class/drm not readable: no monitor information"]
    monitors: list[Monitor] = []
    for entry in entries:
        match = CONNECTOR_DIR.match(entry.name)
        if not match or read_line(entry / "status") != "connected":
            continue
        connector = match.group("connector")
        problems: list[str] = []
        edid: Edid | None = None
        data = read_bytes(entry / "edid")
        if data is None:
            problems.append("EDID not readable (permissions?)")
        elif not data:
            problems.append("no EDID reported by the driver")
        else:
            try:
                edid = parse_edid(data)
            except ValueError as exc:
                problems.append(f"EDID invalid: {exc}")
            else:
                if not edid.checksum_ok:
                    problems.append("EDID checksum mismatch (data used anyway)")
        enabled = read_line(entry / "enabled")
        kernel_modes = tuple(dict.fromkeys(line.strip() for line in (read_text(entry / "modes") or "").splitlines()
                                           if line.strip()))
        monitors.append(Monitor(connector, edid, kernel_modes, {"enabled": True, "disabled": False}.get(enabled),
                                tuple(problems)))
    notes: list[str] = []
    seen: dict[tuple[str, int, str], str] = {}
    for m in monitors:
        if m.identity is None:
            continue
        if m.identity in seen:
            notes.append(f"{m.connector} and {seen[m.identity]} report the same identity {m.identity_text}: "
                         "they cannot be told apart without a serial")
        else:
            seen[m.identity] = m.connector
    return monitors, notes
