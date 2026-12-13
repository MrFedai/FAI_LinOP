"""Hardware (SYS-010), GPU (SYS-011) and monitor / EDID (DSP-001) detection on fake sysfs / procfs trees."""

from __future__ import annotations

import pathlib

import pytest

from fai_linop.core.runner import FakeRunner
from fai_linop.detect.gpu import NVIDIA_OPEN_MIN_DEVICE, detect_gpus
from fai_linop.detect.hardware import detect_hardware
from fai_linop.detect.monitor import detect_monitors, parse_edid
from sysroot import SysRoot, build_edid, cta_extension, dtd

LSPCI = """\
0000:00:02.0 "VGA compatible controller [0300]" "Intel Corporation [8086]" "Raptor Lake-S GT1 [UHD Graphics 770] [a780]" -r04 "Micro-Star International Co., Ltd. [MSI] [1462]" "Device [7d25]"
0000:01:00.0 "VGA compatible controller [0300]" "NVIDIA Corporation [10de]" "AD104 [GeForce RTX 4070] [2786]" -ra1 "Micro-Star International Co., Ltd. [MSI] [1462]" "Device [5133]"
0000:01:00.1 "Audio device [0403]" "NVIDIA Corporation [10de]" "AD104 High Definition Audio Controller [22bc]" -ra1 "Micro-Star International Co., Ltd. [MSI] [1462]" "Device [5133]"
"""


# ------------------------------------------------------------------ hardware
def test_hardware_inventory(tmp_path):
    root = SysRoot(tmp_path).basics().nvme("0").path
    hw = detect_hardware(root, machine="x86_64")
    assert hw.architecture == "x86_64" and hw.kernel == "6.17.9-arch1-1"
    assert hw.cpu_vendor == "amd" and hw.cpu_threads == 16 and "7800X3D" in hw.cpu_model
    assert hw.memory_mb == 32000 and hw.memory_text == "31.2 GiB"
    assert (hw.root_device, hw.root_fstype, hw.root_rotational) == ("/dev/nvme0n1p2", "btrfs", False)
    assert hw.disk_total_gb > 0 and "SSD" in hw.storage_text and "btrfs" in hw.storage_text


def test_hardware_rotational_disk(tmp_path):
    root = SysRoot(tmp_path).basics().nvme("1").path
    assert detect_hardware(root, machine="x86_64").root_rotational is True


def test_arm_cpuinfo(tmp_path):
    sr = SysRoot(tmp_path)
    sr.write("/proc/cpuinfo", "processor\t: 0\nCPU implementer\t: 0x41\n\nprocessor\t: 1\nCPU implementer\t: 0x41\n"
                              "\nModel\t\t: Raspberry Pi 5 Model B Rev 1.0\n")
    hw = detect_hardware(sr.path, machine="aarch64")
    assert (hw.cpu_vendor, hw.cpu_threads, hw.cpu_model) == ("arm", 2, "Raspberry Pi 5 Model B Rev 1.0")


def test_minimal_system_reports_unknown(tmp_path):
    hw = detect_hardware(tmp_path / "missing", machine="")
    assert (hw.kernel, hw.cpu_model, hw.memory_mb, hw.root_rotational) == ("", "", 0, None)
    assert hw.memory_text == "unknown" and hw.storage_text == "unknown"


def test_permission_denied_proc_files(tmp_path, monkeypatch):
    sr = SysRoot(tmp_path).basics()
    real = pathlib.Path.read_bytes
    denied = {sr.path / "proc/meminfo", sr.path / "proc/cpuinfo"}

    def read_bytes(self):
        if self in denied:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(pathlib.Path, "read_bytes", read_bytes)
    hw = detect_hardware(sr.path, machine="x86_64")
    assert hw.memory_mb == 0 and hw.cpu_threads == 0 and hw.kernel == "6.17.9-arch1-1"


# ------------------------------------------------------------------ GPU
@pytest.mark.parametrize(("vendor_id", "vendor"), [(0x10DE, "nvidia"), (0x1002, "amd"), (0x8086, "intel"),
                                                   (0x1234, "virtual"), (0x1A03, "other")])
def test_gpu_vendor_ids(tmp_path, vendor_id, vendor):
    root = SysRoot(tmp_path).pci("0000:03:00.0", vendor_id, 0x1234).path
    gpus = detect_gpus(FakeRunner(), root)
    assert [g.vendor for g in gpus.devices] == [vendor]


def test_hybrid_intel_nvidia_with_drivers_and_lspci_names(tmp_path):
    sr = SysRoot(tmp_path)
    sr.pci("0000:00:02.0", 0x8086, 0xA780, driver="i915", boot_vga=True)
    sr.pci("0000:01:00.0", 0x10DE, 0x2786, driver="nvidia")
    sr.pci("0000:01:00.1", 0x10DE, 0x22BC, cls="0x040300", driver="snd_hda_intel")  # audio function: not a GPU
    sr.write("/proc/driver/nvidia/version",
             "NVRM version: NVIDIA UNIX Open Kernel Module for x86_64  580.105.08  Release Build  (dvs-builder@U22)\n"
             "GCC version:  gcc version 15.2.1 20250813 (GCC)\n")
    sr.write("/sys/module/nvidia/version", "580.105.08\n")
    runner = FakeRunner(programs={"lspci": "/usr/bin/lspci"})
    runner.on(["lspci", "-mm", "-nn", "-D"], stdout=LSPCI)
    gpus = detect_gpus(runner, sr.path)
    intel, nvidia = gpus.devices
    assert (intel.vendor, intel.driver, intel.boot_vga) == ("intel", "i915", True)
    assert (nvidia.vendor, nvidia.driver, nvidia.pci_id) == ("nvidia", "nvidia", "10de:2786")
    assert nvidia.name == "NVIDIA Corporation AD104 [GeForce RTX 4070]"
    assert nvidia.label == "NVIDIA Corporation AD104 [GeForce RTX 4070] (nvidia)"
    assert gpus.hybrid and gpus.vendors == ("intel", "nvidia")
    assert (gpus.nvidia_driver, gpus.nvidia_module) == ("580.105.08", "open")
    assert all(not c.mutating for c in runner.calls)


PCI_IDS = """# comment
8086  Intel Corporation
\ta780  Raptor Lake-S GT1 [UHD Graphics 770]
10de  NVIDIA Corporation
\t2786  AD104 [GeForce RTX 4070]
\t\t1043 88f2  subsystem line (ignored)
\t2860  AD106M [GeForce RTX 4070 Max-Q / Mobile]
C 03  Display controller
\t00  VGA compatible controller
"""


def test_gpu_names_from_pci_ids_without_lspci(tmp_path):
    """v4.4.1: names come from hwdata's pci.ids (a file read); lspci, which woke every suspended device for ~3 s
    on each start, is not run when pci.ids is there."""
    sr = SysRoot(tmp_path)
    sr.pci("0000:00:02.0", 0x8086, 0xA780, driver="i915", boot_vga=True)
    sr.pci("0000:01:00.0", 0x10DE, 0x2786, driver="nvidia")
    sr.write("/usr/share/hwdata/pci.ids", PCI_IDS)
    runner = FakeRunner(programs={"lspci": "/usr/bin/lspci"})
    intel, nvidia = detect_gpus(runner, sr.path).devices
    assert intel.name == "Intel Corporation Raptor Lake-S GT1 [UHD Graphics 770]"
    assert nvidia.label == "NVIDIA Corporation AD104 [GeForce RTX 4070] (nvidia)"
    assert not runner.calls  # no lspci


def test_gpu_unknown_to_pci_ids_keeps_its_id(tmp_path):
    sr = SysRoot(tmp_path).pci("0000:01:00.0", 0x10DE, 0x9999, driver="nvidia")
    sr.write("/usr/share/misc/pci.ids", PCI_IDS)
    (gpu,) = detect_gpus(FakeRunner(programs={"lspci": "/usr/bin/lspci"}), sr.path).devices
    assert gpu.name == "" and gpu.label == "NVIDIA [10de:9999] (nvidia)"


def test_proprietary_nvidia_module_version_from_proc(tmp_path):
    sr = SysRoot(tmp_path).pci("0000:01:00.0", 0x10DE, 0x1B80, driver="nvidia")
    sr.write("/proc/driver/nvidia/version",
             "NVRM version: NVIDIA UNIX x86_64 Kernel Module  470.256.02  Thu May  2 14:37:44 UTC 2024\n")
    gpus = detect_gpus(FakeRunner(), sr.path)
    assert (gpus.nvidia_driver, gpus.nvidia_module) == ("470.256.02", "proprietary")


@pytest.mark.parametrize(("device", "capable"), [
    (0x1B80, False),  # GP104 GeForce GTX 1080 (Pascal)
    (0x1D81, False),  # GV100 TITAN V (Volta)
    (0x1DFF, False),  # just below the threshold
    (0x1E00, True),   # threshold: first Turing id
    (0x1E87, True),   # TU104 RTX 2080
    (0x1F82, True),   # TU117 GTX 1650 (Turing without RT cores)
    (0x2786, True),   # AD104 RTX 4070 (Ada)
])
def test_nvidia_open_module_threshold(tmp_path, device, capable):
    assert NVIDIA_OPEN_MIN_DEVICE == 0x1E00  # verified against v3.1.0 fai_linop/hardware/linux.py
    root = SysRoot(tmp_path).pci("0000:01:00.0", 0x10DE, device).path
    (gpu,) = detect_gpus(FakeRunner(), root).devices
    assert gpu.nvidia_open_capable is capable


def test_open_module_threshold_is_nvidia_only(tmp_path):
    root = SysRoot(tmp_path).pci("0000:03:00.0", 0x1002, 0x744C, driver="amdgpu").path
    (gpu,) = detect_gpus(FakeRunner(), root).devices
    assert not gpu.nvidia_open_capable and gpu.label == "AMD [1002:744c] (amdgpu)"


def test_gpu_without_lspci_and_without_driver(tmp_path):
    root = SysRoot(tmp_path).pci("0000:01:00.0", 0x10DE, 0x2786).path
    runner = FakeRunner()  # lspci "command not found"
    (gpu,) = detect_gpus(runner, root).devices
    assert gpu.name == "" and gpu.driver == "" and gpu.label == "NVIDIA [10de:2786] (no driver)"
    assert runner.calls == []


def test_lspci_failure_is_ignored(tmp_path):
    root = SysRoot(tmp_path).pci("0000:01:00.0", 0x10DE, 0x2786).path
    runner = FakeRunner(programs={"lspci": "/usr/bin/lspci"}).on(["lspci"], prefix=True, returncode=1,
                                                                   stderr="pcilib: cannot open /sys/bus/pci")
    assert detect_gpus(runner, root).devices[0].name == ""


def test_no_pci_bus_is_a_problem_not_a_crash(tmp_path):
    gpus = detect_gpus(FakeRunner(), tmp_path)
    assert gpus.devices == () and gpus.problems


def test_unreadable_pci_ids(tmp_path, monkeypatch):
    sr = SysRoot(tmp_path).pci("0000:01:00.0", 0x10DE, 0x2786)
    real = pathlib.Path.read_bytes

    def read_bytes(self):
        if self.name == "vendor":
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(pathlib.Path, "read_bytes", read_bytes)
    gpus = detect_gpus(FakeRunner(), sr.path)
    assert gpus.devices == () and "not readable" in gpus.problems[0]


# ------------------------------------------------------------------ EDID
def test_edid_identity_and_modes():
    edid = parse_edid(build_edid())
    assert (edid.vendor, edid.product_code, edid.serial_number) == ("GSM", 0x5BBF, 123456)
    assert (edid.name, edid.serial, edid.year, edid.version) == ("LG ULTRAGEAR", "203NTABC1234", 2023, "1.4")
    assert edid.checksum_ok
    texts = [m.text for m in edid.modes]
    assert texts[0] == "2560x1440@144" and edid.preferred.text == "2560x1440@144" and edid.modes[0].preferred
    assert {"2560x1440@59.95", "1920x1080@60", "1280x1024@60", "1024x768@60", "640x480@60"} <= set(texts)
    sources = {m.text: m.source for m in edid.modes}
    assert sources["1920x1080@60"] == "standard" and sources["640x480@60"] == "established"


def test_edid_numeric_serial_when_no_serial_descriptor():
    edid = parse_edid(build_edid(serial_text="", serial=0x01020304))
    assert edid.serial == str(0x01020304)
    assert parse_edid(build_edid(serial_text="", serial=0)).serial == ""


def test_edid_cta_extension_modes():
    ext = cta_extension(svds=[0x90, 4, 97], dtds=[dtd(59400, 3840, 560, 2160, 90)])
    edid = parse_edid(build_edid(vendor="SAM", product=0x7130, name="LS32BG70", extensions=[ext]))
    texts = {m.text: m.source for m in edid.modes}
    assert texts["3840x2160@60"] in ("dtd", "cta")  # DTD and VIC 97 describe the same mode (deduplicated)
    assert texts["1920x1080@60"] and texts["1280x720@60"] == "cta"
    assert edid.vendor == "SAM" and edid.preferred.text == "2560x1440@144"


def test_edid_interlaced_dtd():
    edid = parse_edid(build_edid(dtds=[dtd(7425, 1920, 280, 540, 22, interlaced=True)], standard=[],
                                 established=(0, 0, 0)))
    (mode,) = edid.modes
    assert mode.interlaced and mode.height == 1080 and mode.text.startswith("1920x1080i@")


def test_edid_bad_checksum_is_flagged_not_fatal():
    edid = parse_edid(build_edid(bad_checksum=True))
    assert not edid.checksum_ok and edid.vendor == "GSM"


@pytest.mark.parametrize("blob", [b"", b"\x00" * 128, b"\x00\xff\xff\xff\xff\xff\xff\x00" + b"\x00" * 20])
def test_edid_garbage_raises_value_error(blob):
    with pytest.raises(ValueError):
        parse_edid(blob)


# ------------------------------------------------------------------ monitors (sysfs)
def test_monitors_by_identity_not_connector(tmp_path):
    sr = SysRoot(tmp_path)
    sr.connector("card1-DP-1", edid=build_edid(), modes="2560x1440\n1920x1080\n")
    sr.connector("card1-HDMI-A-1", edid=build_edid(vendor="DEL", product=0xA0F2, serial=987654, name="DELL U2415",
                                                   serial_text="7MT0186C1ABL",
                                                   dtds=[dtd(15400, 1920, 160, 1200, 35)]))
    sr.connector("card1-DP-2", status="disconnected")
    sr.connector("card1-eDP-1", edid=b"", modes="1920x1080\n")  # laptop panel whose EDID the driver hides
    sr.write("/sys/class/drm/card1/dev", "226:1\n")  # card node: not a connector
    sr.write("/sys/class/drm/version", "drm 1.1.0 20060810\n")
    monitors, notes = detect_monitors(sr.path)
    assert [m.connector for m in monitors] == ["DP-1", "HDMI-A-1", "eDP-1"]
    dp, hdmi, edp = monitors
    assert dp.identity == ("GSM", 0x5BBF, "203NTABC1234") and dp.identity_text == "GSM 5bbf #203NTABC1234"
    assert dp.label == "LG ULTRAGEAR 2560x1440@144" and dp.kernel_modes == ("2560x1440", "1920x1080")
    assert dp.enabled is True
    assert hdmi.identity == ("DEL", 0xA0F2, "7MT0186C1ABL") and hdmi.edid.preferred.text == "1920x1200@59.95"
    assert edp.identity is None and edp.problems == ("no EDID reported by the driver",)
    assert edp.label == "unknown monitor (eDP-1)" and notes == []
    # the connector is not part of the identity: the same monitor on another port has the same key
    sr2 = SysRoot(tmp_path / "other")
    sr2.connector("card0-DP-3", edid=build_edid())
    assert detect_monitors(sr2.path)[0][0].identity == dp.identity


def test_identical_monitors_without_serial_are_reported(tmp_path):
    sr = SysRoot(tmp_path)
    twin = build_edid(serial=0, serial_text="")
    sr.connector("card0-DP-1", edid=twin)
    sr.connector("card0-DP-2", edid=twin)
    monitors, notes = detect_monitors(sr.path)
    assert len(monitors) == 2 and monitors[0].identity_text == "GSM 5bbf (no serial)"
    assert len(notes) == 1 and "same identity" in notes[0]


def test_invalid_and_unreadable_edid(tmp_path, monkeypatch):
    sr = SysRoot(tmp_path)
    sr.connector("card0-DP-1", edid=b"\x01\x02garbage")
    sr.connector("card0-DP-2", edid=build_edid())
    sr.connector("card0-DP-3", edid=build_edid(bad_checksum=True))
    real = pathlib.Path.read_bytes
    denied = sr.path / "sys/class/drm/card0-DP-2/edid"

    def read_bytes(self):
        if self == denied:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(pathlib.Path, "read_bytes", read_bytes)
    bad, unreadable, checksum = detect_monitors(sr.path)[0]
    assert bad.edid is None and bad.problems[0].startswith("EDID invalid")
    assert unreadable.edid is None and "not readable" in unreadable.problems[0]
    assert checksum.edid is not None and "checksum" in checksum.problems[0]


def test_no_drm_directory(tmp_path):
    monitors, notes = detect_monitors(tmp_path)
    assert monitors == [] and notes and "not readable" in notes[0]
