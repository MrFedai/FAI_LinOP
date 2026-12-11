"""Missing-driver detection (D38 b, v4.1.0 1.3): read-only, every command through the ``CommandRunner``.

"Missing" (D38 b) = a device with NO kernel driver bound, or a firmware file the kernel failed to load. A device
that works on an open driver is not missing (NVIDIA on nouveau included). Signals:

- PCI: ``lspci -k -nn -D`` — a device of a relevant class (``classes`` from data/drivers.toml) without a
  "Kernel driver in use" line;
- USB: ``lsusb`` (ids) + ``lsusb -t`` (per-interface driver) — an interface of a relevant class with
  ``Driver=`` empty / ``[none]``;
- kernel log of this boot (``journalctl -k -b``, else ``dmesg``): firmware load failures. A failure counts only
  while the file (or a file of the same stem — iwlwifi / rtw89 try several API versions and load an older one)
  is absent from ``/usr/lib/firmware`` and ``/lib/firmware``: after the package is installed it no longer counts.
  Optional files (``optional_firmware`` in data/drivers.toml) never count;
- a Wi-Fi controller (PCI class 0280) with a driver bound but no ``/sys/class/ieee80211`` phy, and a Bluetooth
  controller (USB "Wireless" interface on btusb, PCI class 0d11) with no ``/sys/class/bluetooth`` hci — read from
  sysfs, which needs neither rfkill nor a running bluetoothd.

A missing tool or an unreadable kernel log never raises: the signal is skipped and listed in ``problems``.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from fai_linop.core.runner import CommandRunner, failure_reason
from fai_linop.detect import ROOT, under

PROBE_TIMEOUT = 15.0
FIRMWARE_DIRS = ("usr/lib/firmware", "lib/firmware")
COMPRESSED = ("", ".zst", ".xz")
WIFI_CLASS = "0280"
BLUETOOTH_PCI_CLASS = "0d11"
BLUETOOTH_USB_DRIVERS = ("btusb",)
NO_DRIVER = ("", "[none]")

_PCI_HEAD = re.compile(r"^(?P<slot>[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]) (?P<rest>.*)$")
_PCI_CLASS = re.compile(r"^(?P<class_name>.*?) \[(?P<cls>[0-9a-fA-F]{4})\]: (?P<desc>.*)$")
_PCI_IDS = re.compile(r"\[([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\]")
_USB_LIST = re.compile(r"^Bus (\d+) Device (\d+): ID ([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\s*(.*)$")
_USB_BUS = re.compile(r"Bus (\d+)")
_USB_IFACE = re.compile(r"Dev (\d+), If (\d+), Class=([^,]*), Driver=([^,]*)")
_LOG_STAMP = re.compile(r"^\[\s*[\d.]+\]\s*")
_FW_PATTERNS = (
    re.compile(r"Direct firmware load for (?P<file>\S+) failed with error (?P<err>-?\d+)"),
    re.compile(r"firmware: failed to load (?P<file>\S+) \((?P<err>-?\d+)\)"),
    re.compile(r"[Ff]ailed to load (?:\w+ )?firmware file (?P<file>\S+?) \((?P<err>-?\d+)\)"),
    re.compile(r"firmware file (?P<file>\S+) not found"),
)
_API_SUFFIX = re.compile(r"-\d+\.(?:ucode|bin|pnvm)$")


@dataclass(frozen=True)
class PciDevice:
    slot: str  # 0000:00:14.3
    cls: str  # 4 hex digits, e.g. 0280
    vendor: str  # 4 hex digits, lower case
    device: str
    name: str
    driver: str = ""  # "Kernel driver in use"
    modules: tuple[str, ...] = ()  # "Kernel modules" (candidates, not necessarily loaded)

    @property
    def ids(self) -> str:
        return f"{self.vendor}:{self.device}"

    @property
    def label(self) -> str:
        return f"{self.name} [{self.ids}] (PCI {self.slot})"


@dataclass(frozen=True)
class UsbInterface:
    bus: int
    dev: int
    iface: int
    cls: str  # lsusb -t class name, e.g. "Wireless"
    driver: str  # "" when none is bound
    vendor: str = ""  # from lsusb (empty when the device is not listed there)
    product: str = ""
    name: str = ""

    @property
    def ids(self) -> str:
        return f"{self.vendor}:{self.product}" if self.vendor else "unknown id"

    @property
    def label(self) -> str:
        return f"{self.name or 'USB device'} [{self.ids}] (USB {self.bus:03d}:{self.dev:03d}, {self.cls})"


@dataclass(frozen=True)
class FirmwareFailure:
    file: str  # path under /lib/firmware, e.g. intel/ibt-0040-0041.sfi
    source: str = ""  # what logged it, e.g. "Bluetooth: hci0" or "iwlwifi 0000:00:14.3"

    @property
    def label(self) -> str:
        return f"firmware {self.file}" + (f" ({self.source})" if self.source else "")


@dataclass(frozen=True)
class Signal:
    """One missing-driver finding. ``kind``: unbound | firmware | no-interface."""

    kind: str
    label: str
    reason: str
    bus: str = ""  # pci | usb | "" (firmware)
    vendor: str = ""
    cls: str = ""  # PCI class hex or USB class name
    firmware: str = ""


@dataclass(frozen=True)
class DriverState:
    pci: tuple[PciDevice, ...] = ()
    usb: tuple[UsbInterface, ...] = ()
    failures: tuple[FirmwareFailure, ...] = ()  # still absent on disk
    signals: tuple[Signal, ...] = ()
    problems: tuple[str, ...] = field(default=())

    @property
    def missing(self) -> bool:
        return bool(self.signals)


# ------------------------------------------------------------------ parsers (pure)
def parse_lspci(text: str) -> list[PciDevice]:
    """``lspci -k -nn -D`` blocks: header line, then tab-indented Subsystem / Kernel driver / Kernel modules."""
    out: list[PciDevice] = []
    head: dict[str, str] | None = None
    driver, modules = "", ()

    def flush() -> None:
        if head is not None:
            out.append(PciDevice(head["slot"], head["cls"], head["vendor"], head["device"], head["name"],
                                 driver, modules))

    for raw in text.splitlines():
        line = raw.rstrip()
        match = _PCI_HEAD.match(line)
        if match:
            flush()
            head, driver, modules = None, "", ()
            klass = _PCI_CLASS.match(match["rest"])
            ids = _PCI_IDS.findall(match["rest"])
            if klass and ids:
                vendor, device = ids[-1]
                desc = _PCI_IDS.sub("", klass["desc"])
                desc = re.sub(r"\s*\((?:rev|prog-if) [^)]*\)", "", desc).strip()
                head = {"slot": match["slot"], "cls": klass["cls"].lower(), "vendor": vendor.lower(),
                        "device": device.lower(), "name": desc}
            continue
        stripped = line.strip()
        if stripped.startswith("Kernel driver in use:"):
            driver = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("Kernel modules:"):
            modules = tuple(m.strip() for m in stripped.split(":", 1)[1].split(",") if m.strip())
    flush()
    return out


def parse_lsusb(listing: str, tree: str) -> list[UsbInterface]:
    """Join ``lsusb -t`` interfaces (driver per interface) with ``lsusb`` ids by (bus, device number)."""
    ids: dict[tuple[int, int], tuple[str, str, str]] = {}
    for line in listing.splitlines():
        match = _USB_LIST.match(line.strip())
        if match:
            ids[(int(match[1]), int(match[2]))] = (match[3].lower(), match[4].lower(), match[5].strip())
    out: list[UsbInterface] = []
    bus = 0
    for line in tree.splitlines():
        if line.lstrip().startswith("/:"):
            found = _USB_BUS.search(line)
            bus = int(found[1]) if found else 0
            continue
        match = _USB_IFACE.search(line)
        if not match:
            continue
        dev = int(match[1])
        driver = match[4].strip()
        driver = "" if driver in NO_DRIVER else driver.split("/")[0]
        vendor, product, name = ids.get((bus, dev), ("", "", ""))
        out.append(UsbInterface(bus, dev, int(match[2]), match[3].strip(), driver, vendor, product, name))
    return out


def parse_firmware_failures(log: str) -> list[FirmwareFailure]:
    """Firmware load failures in a kernel log, one per file (first source wins)."""
    seen: dict[str, FirmwareFailure] = {}
    for raw in log.splitlines():
        line = _LOG_STAMP.sub("", raw.strip())
        for pattern in _FW_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            name = match["file"].rstrip(":,.")
            if name and name not in seen:
                source = line[: match.start()].strip().rstrip(":").strip()
                seen[name] = FirmwareFailure(name, source)
            break
    return list(seen.values())


# ------------------------------------------------------------------ filesystem checks
def firmware_present(root: Path, name: str) -> bool:
    """The file (any compression) or a file of the same stem (another API version) exists."""
    stem = _API_SUFFIX.sub("", name)
    for base in FIRMWARE_DIRS:
        folder = under(root, base)
        if any((folder / f"{name}{suffix}").is_file() for suffix in COMPRESSED):
            return True
        if stem != name:
            parent = (folder / stem).parent
            prefix = Path(stem).name
            try:
                if any(p.name.startswith(prefix) for p in parent.iterdir()):
                    return True
            except OSError:
                continue
    return False


def wifi_slots(root: Path) -> set[str]:
    """PCI slots that own an ieee80211 phy (/sys/class/ieee80211/phyN/device -> ../../0000:00:14.3)."""
    out: set[str] = set()
    folder = under(root, "sys/class/ieee80211")
    try:
        phys = list(folder.iterdir())
    except OSError:
        return out
    for phy in phys:
        try:
            out.add(os.path.basename(os.readlink(phy / "device")))
        except OSError:
            continue
    return out


def bluetooth_count(root: Path) -> int:
    try:
        return sum(1 for p in under(root, "sys/class/bluetooth").iterdir() if p.name.startswith("hci"))
    except OSError:
        return 0


# ------------------------------------------------------------------ detection
def _probe(runner: CommandRunner, argv: list[str]) -> str | None:
    return _probe_why(runner, argv)[0]


def _probe_why(runner: CommandRunner, argv: list[str]) -> tuple[str | None, str]:
    """(stdout, "") on success; (None, "missing") when the program is not installed; (None, <cause>) when it ran
    and failed — "install pciutils" only for a really missing tool (v4.1.1 204)."""
    if runner.which(argv[0]) is None:
        return None, "missing"
    res = runner.run(argv, mutating=False, timeout=PROBE_TIMEOUT)
    return (res.stdout, "") if res.ok else (None, failure_reason(res, timeout=PROBE_TIMEOUT))


def _probe_problem(tool: str, package: str, what: str, why: str) -> str:
    if why == "missing":
        return f"{tool} is not available: {what} not checked (install {package})"
    return f"{tool} failed: {why}; {what} not checked"


def kernel_log(runner: CommandRunner) -> str | None:
    """This boot's kernel log without sudo: journalctl first, dmesg as fallback (dmesg_restrict may refuse)."""
    for argv in (["journalctl", "-k", "-b", "--no-pager", "-o", "cat", "-q"], ["dmesg"]):
        text = _probe(runner, argv)
        if text:
            return text
    return None


def detect_driver_state(runner: CommandRunner, *, root: Path = ROOT, pci_classes: tuple[str, ...] = (),
                        usb_classes: tuple[str, ...] = (), usb_rule_classes: tuple[str, ...] = (),
                        usb_rule_vendors: frozenset[tuple[str, str]] = frozenset(),
                        optional_firmware: tuple[str, ...] = ()) -> DriverState:
    """Survey the machine. ``pci_classes``: class prefixes that count when unbound (e.g. "02", "0d").
    ``usb_classes``: interface classes that count when unbound. ``usb_rule_classes`` / ``usb_rule_vendors``:
    classes (e.g. "Vendor Specific Class") that count only for a (vendor, class) a table rule names — such
    interfaces are often driven from user space (fingerprint readers, RGB, SDR through libusb).
    ``optional_firmware``: shell patterns of firmware files whose failed load is not a signal."""
    problems: list[str] = []
    signals: list[Signal] = []

    text, why = _probe_why(runner, ["lspci", "-k", "-nn", "-D"])
    pci = parse_lspci(text) if text is not None else []
    if text is None:
        problems.append(_probe_problem("lspci", "pciutils", "PCI devices", why))
    for dev in pci:
        if pci_classes and not dev.driver and dev.cls.startswith(pci_classes):
            hint = f"; kernel module(s) {', '.join(dev.modules)} not bound" if dev.modules else ""
            signals.append(Signal("unbound", dev.label, f"no kernel driver in use{hint}", "pci", dev.vendor, dev.cls))

    listing = _probe(runner, ["lsusb"])
    tree, why = _probe_why(runner, ["lsusb", "-t"])
    usb = parse_lsusb(listing or "", tree) if tree is not None else []
    if tree is None:
        problems.append(_probe_problem("lsusb", "usbutils", "USB devices", why))
    seen_usb: set[tuple[int, int]] = set()
    for iface in usb:
        if iface.driver or (iface.bus, iface.dev) in seen_usb:
            continue
        counts = iface.cls in usb_classes or (
            iface.cls in usb_rule_classes and (iface.vendor, iface.cls) in usb_rule_vendors)
        if counts:
            seen_usb.add((iface.bus, iface.dev))
            signals.append(Signal("unbound", iface.label, "no kernel driver bound to the interface", "usb",
                                  iface.vendor, iface.cls))

    log = kernel_log(runner)
    failures: list[FirmwareFailure] = []
    if log is None:
        problems.append("kernel log not readable without sudo (journalctl / dmesg): firmware errors not checked")
    else:
        failures = [f for f in parse_firmware_failures(log)
                    if not any(fnmatchcase(f.file, p) for p in optional_firmware)
                    and not firmware_present(root, f.file)]
    for failure in failures:
        signals.append(Signal("firmware", failure.label, "the kernel could not load this firmware file",
                              firmware=failure.file))

    phys = wifi_slots(root)
    for dev in pci:
        if dev.cls == WIFI_CLASS and dev.driver and dev.slot not in phys:
            signals.append(Signal("no-interface", dev.label, f"{dev.driver} is bound but there is no Wi-Fi interface",
                                  "pci", dev.vendor, dev.cls))
    controllers = [("pci", d.label, d.vendor, d.cls) for d in pci if d.cls == BLUETOOTH_PCI_CLASS and d.driver]
    controllers += [("usb", i.label, i.vendor, i.cls) for i in usb
                    if i.cls == "Wireless" and i.driver in BLUETOOTH_USB_DRIVERS and i.iface == 0]
    if controllers and bluetooth_count(root) == 0:
        for bus, label, vendor, cls in dict.fromkeys(controllers):
            signals.append(Signal("no-interface", label, "Bluetooth controller without an hci interface", bus,
                                  vendor, cls))
    return DriverState(tuple(pci), tuple(usb), tuple(failures), tuple(signals), tuple(problems))
