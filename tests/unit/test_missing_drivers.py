"""Missing-driver module ``hardware.drivers`` (SYS-052; D38 b, v4.1.0 1.3): FakeRunner + tmp_path only.

Fixtures: ``lspci -k -nn -D``, ``lsusb`` / ``lsusb -t`` (new and old usbutils format), kernel log lines (journalctl
``-o cat`` and dmesg with timestamps), a fake /usr/lib/firmware and /sys/class tree. Four distributions.
"""

from __future__ import annotations

import os
import re
from types import SimpleNamespace

import pytest

from fai_linop.core.registry import default_registry
from fai_linop.detect.distro import Distribution
from fai_linop.detect.drivers import (
    firmware_present,
    parse_firmware_failures,
    parse_lspci,
    parse_lsusb,
)
from fai_linop.package.drivers import (
    NO_MISSING,
    RELOAD_NEEDED,
    ROOT,
    UNBOUND_NOTE,
    DriverTable,
    MissingDriversModule,
)
from test_package_manager import fake as package_fake
from test_package_manager import manager as package_manager

FAMILY = {"arch": "arch", "debian": "debian", "ubuntu": "debian", "fedora": "fedora"}
INTEL_BT = {"arch": "linux-firmware-intel", "debian": "firmware-iwlwifi", "ubuntu": "linux-firmware",
            "fedora": "linux-firmware"}
TABLE_PACKAGES = {p for r in DriverTable.load().rules for p in r.packages.values()}

LSPCI = """\
0000:00:00.0 Host bridge [0600]: Intel Corporation Raptor Lake-S Host Bridge [8086:a700] (rev 01)
\tSubsystem: ASUSTeK Computer Inc. Device [1043:8882]
0000:00:14.3 Network controller [0280]: Intel Corporation Raptor Lake-S PCH CNVi WiFi [8086:7a70] (rev 11)
\tSubsystem: Intel Corporation Wi-Fi 6 AX211 160MHz [8086:0094]
\tKernel driver in use: iwlwifi
\tKernel modules: iwlwifi
0000:00:1f.3 Audio device [0403]: Intel Corporation Raptor Lake High Definition Audio Controller [8086:7a50] (rev 11)
\tKernel driver in use: snd_hda_intel
\tKernel modules: snd_hda_intel, snd_soc_avs, snd_sof_pci_intel_tgl
0000:01:00.0 VGA compatible controller [0300]: NVIDIA Corporation AD107 [GeForce RTX 4060] [10de:2882] (rev a1)
\tSubsystem: ASUSTeK Computer Inc. Device [1043:8930]
\tKernel driver in use: nouveau
\tKernel modules: nouveau, nvidia_drm, nvidia
"""
LSUSB = """\
Bus 001 Device 001: ID 1d6b:0002 Linux Foundation 2.0 root hub
Bus 001 Device 004: ID 8087:0033 Intel Corp. AX211 Bluetooth
Bus 001 Device 003: ID 27c6:6594 Shenzhen Goodix Technology Co.,Ltd. Goodix USB2.0 MISC
"""
LSUSB_T = """\
/:  Bus 001.Port 001: Dev 001, Class=root_hub, Driver=xhci_hcd/16p, 480M
    |__ Port 010: Dev 004, If 0, Class=Wireless, Driver=btusb, 12M
    |__ Port 010: Dev 004, If 1, Class=Wireless, Driver=btusb, 12M
    |__ Port 007: Dev 003, If 0, Class=Vendor Specific Class, Driver=[none], 12M
"""
LOG_OK = """\
iwlwifi 0000:00:14.3: Direct firmware load for iwlwifi-so-a0-gf-a0-89.ucode failed with error -2
iwlwifi 0000:00:14.3: loaded firmware version 86.fb5c9aeb.0 so-a0-gf-a0-86.ucode op_mode iwlmvm
Bluetooth: hci0: Found device firmware: intel/ibt-0040-0041.sfi
"""
LOG_BT_FAIL = LOG_OK + """\
bluetooth hci0: Direct firmware load for intel/ibt-0040-0041.sfi failed with error -2
Bluetooth: hci0: Failed to load Intel firmware file intel/ibt-0040-0041.sfi (-2)
"""
FIRMWARE_OK = ("iwlwifi-so-a0-gf-a0-86.ucode.zst", "intel/ibt-0040-0041.sfi.zst")


def make_root(tmp_path, *, firmware=FIRMWARE_OK, wifi=True, bluetooth=True):
    root = tmp_path / "root"
    for name in firmware:
        path = root / "usr/lib/firmware" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fw")
    (root / "sys/class/ieee80211").mkdir(parents=True)
    if wifi:
        (root / "sys/class/ieee80211/phy0").mkdir()
        os.symlink("../../../devices/pci0000:00/0000:00:14.3", root / "sys/class/ieee80211/phy0/device")
    (root / "sys/class/bluetooth").mkdir(parents=True)
    if bluetooth:
        (root / "sys/class/bluetooth/hci0").mkdir()
    return root


def context(make_ctx, tmp_path, distro="arch", *, lspci=LSPCI, lsusb=LSUSB, tree=LSUSB_T, log=LOG_OK,
            installed=(), offered=TABLE_PACKAGES, root=None, dry_run=False, tools=("lspci", "lsusb", "journalctl")):
    tmp_path.mkdir(parents=True, exist_ok=True)
    family = FAMILY[distro]
    programs = {"sudo": "/usr/bin/sudo", **{t: f"/usr/bin/{t}" for t in tools}}
    runner = package_fake(family, installed=installed, offered=offered, programs=programs)
    runner.on(["lspci", "-k", "-nn", "-D"], stdout=lspci)
    runner.on(["lsusb"], stdout=lsusb)
    runner.on(["lsusb", "-t"], stdout=tree)
    runner.on(["journalctl"], prefix=True, stdout=log)
    ctx = make_ctx(runner=runner, dry_run=dry_run)
    ctx.facts["system"] = SimpleNamespace(distribution=Distribution(id=distro, family=family))
    ctx.facts["package_manager"] = package_manager(family, runner, tmp_path, distro_id=distro)
    ctx.facts[ROOT] = str(root if root is not None else make_root(tmp_path))
    return ctx


def mutating(ctx):
    return [c.argv for c in ctx.runner.calls if c.mutating]


# ------------------------------------------------------------------ registry / table
def test_runs_right_after_system_base_and_keeps_drivers_for_the_deferred_module():
    reg = default_registry()
    ids = [m.id for m in reg.modules()]
    assert ids[:2] == ["system.base", "hardware.drivers"]
    m = reg.get("hardware.drivers")
    assert not m.default_on and not m.reversible and m.features == ("SYS-052",)
    assert "hardware.drivers" in reg.deferred_reason("gaming.drivers")


def test_table_is_complete_and_never_names_a_gpu_or_dkms_driver():
    table = DriverTable.load()
    assert table.problems() == []
    forbidden = re.compile(r"dkms|nvidia-(driver|open|utils|kernel)|^nvidia$|broadcom-wl|bcmwl|akmod|kmod-")
    for rule in table.rules:
        assert set(rule.packages) == {"arch", "debian", "ubuntu", "fedora"}, rule.id
        assert not [p for p in rule.packages.values() if forbidden.search(p)], rule.id
        assert not any(vendor == "10de" for vendor, _ in rule.pci), rule.id  # D38 a: no NVIDIA device rule


# ------------------------------------------------------------------ parsers
def test_lspci_parser_reads_ids_class_driver_and_bracketed_names():
    devs = {d.slot: d for d in parse_lspci(LSPCI)}
    assert devs["0000:00:00.0"].driver == "" and devs["0000:00:00.0"].cls == "0600"
    gpu = devs["0000:01:00.0"]
    assert (gpu.vendor, gpu.device, gpu.cls, gpu.driver) == ("10de", "2882", "0300", "nouveau")
    assert gpu.name == "NVIDIA Corporation AD107 [GeForce RTX 4060]" and gpu.modules == ("nouveau", "nvidia_drm", "nvidia")
    assert devs["0000:00:14.3"].ids == "8086:7a70"


def test_lsusb_parser_old_and_new_format():
    new = parse_lsusb(LSUSB, LSUSB_T)
    assert [(i.dev, i.iface, i.cls, i.driver, i.vendor) for i in new] == [
        (4, 0, "Wireless", "btusb", "8087"), (4, 1, "Wireless", "btusb", "8087"),
        (3, 0, "Vendor Specific Class", "", "27c6")]
    old_tree = ("/:  Bus 02.Port 1: Dev 1, Class=root_hub, Driver=xhci_hcd/4p, 5000M\n"
                "    |__ Port 2: Dev 3, If 0, Class=Wireless, Driver=, 12M\n")
    old = parse_lsusb("Bus 002 Device 003: ID 0bda:b85b Realtek Semiconductor Corp. Bluetooth Radio\n", old_tree)
    assert [(i.bus, i.dev, i.driver, i.vendor, i.product) for i in old] == [(2, 3, "", "0bda", "b85b")]


def test_firmware_log_parser_journal_and_dmesg_one_entry_per_file():
    dmesg = ("[    4.211] bluetooth hci0: Direct firmware load for rtl_bt/rtl8852bu_fw.bin failed with error -2\n"
             "[    4.212] Bluetooth: hci0: RTL: firmware file rtl_bt/rtl8852bu_fw.bin not found\n"
             "[    5.001] cfg80211: failed to load regulatory.db\n")
    found = parse_firmware_failures(LOG_BT_FAIL + dmesg)
    assert [f.file for f in found] == ["iwlwifi-so-a0-gf-a0-89.ucode", "intel/ibt-0040-0041.sfi",
                                       "rtl_bt/rtl8852bu_fw.bin"]
    assert found[1].source == "bluetooth hci0"


def test_firmware_present_accepts_compression_and_an_older_api_version(tmp_path):
    root = make_root(tmp_path)
    assert firmware_present(root, "iwlwifi-so-a0-gf-a0-89.ucode")  # -86 is on disk: iwlwifi loaded that one
    assert firmware_present(root, "intel/ibt-0040-0041.sfi")  # .zst
    assert not firmware_present(root, "intel/ibt-0291-0291.sfi")
    assert not firmware_present(root, "iwlwifi-ty-a0-gf-a0-89.ucode")


# ------------------------------------------------------------------ (a) everything bound / (d) nouveau
@pytest.mark.parametrize("distro", ["arch", "debian", "ubuntu", "fedora"])
def test_every_device_bound_means_no_question_and_an_empty_plan(make_ctx, tmp_path, distro):
    ctx = context(make_ctx, tmp_path, distro)
    m = MissingDriversModule()
    assert m.skip_reason(ctx) == NO_MISSING
    plan = m.plan(ctx, {})
    assert plan.empty and NO_MISSING in plan.notes
    assert mutating(ctx) == []


def test_nvidia_on_nouveau_or_on_nvidia_is_not_missing_and_unbound_nvidia_gets_no_package(make_ctx, tmp_path):
    m = MissingDriversModule()
    proprietary = LSPCI.replace("Kernel driver in use: nouveau", "Kernel driver in use: nvidia")
    ctx = context(make_ctx, tmp_path, lspci=proprietary)
    assert m.skip_reason(ctx) == NO_MISSING and m.plan(ctx, {}).empty

    unbound = LSPCI.replace("\tKernel driver in use: nouveau\n", "")
    ctx = context(make_ctx, tmp_path / "u", lspci=unbound, root=make_root(tmp_path / "u"))
    reason = m.skip_reason(ctx)
    assert reason.startswith("nothing to install") and "no package known, reported" in reason
    assert "AD107" in reason and m.plan(ctx, {}).empty and mutating(ctx) == []


# ------------------------------------------------------------------ (b) Bluetooth firmware failure, four distros
@pytest.mark.parametrize("distro", ["arch", "debian", "ubuntu", "fedora"])
def test_bluetooth_firmware_failure_plans_the_distro_package(make_ctx, tmp_path, distro):
    root = make_root(tmp_path, firmware=FIRMWARE_OK[:1])  # the ibt file is absent
    ctx = context(make_ctx, tmp_path, distro, log=LOG_BT_FAIL, root=root)
    m = MissingDriversModule()
    assert m.skip_reason(ctx) == ""
    assert m.validate(ctx, {}) == []
    pkg = INTEL_BT[distro]
    assert m.ask_prompt(ctx) == "Install missing drivers?"
    assert pkg in m.ask_detail(ctx) and "intel/ibt-0040-0041.sfi" in m.ask_detail(ctx)
    plan = m.plan(ctx, {})
    assert [a.id for a in plan.actions] == ["drivers.install"]
    action = plan.actions[0]
    assert action.argv[-1] == pkg and action.sudo and action.needs_reboot and not action.reversible
    assert action.removes == () and "remove" not in action.argv  # only installs (D38)
    assert mutating(ctx) == []  # planning only reads


def test_bluetooth_controller_without_hci_maps_by_usb_id(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path, "fedora", root=make_root(tmp_path, bluetooth=False))
    plan = MissingDriversModule().plan(ctx, {})
    assert plan.actions[0].argv[-1] == "linux-firmware"
    assert "AX211 Bluetooth" in plan.actions[0].details[0]


def test_wifi_without_phy_and_unbound_realtek_bluetooth(make_ctx, tmp_path):
    tree = LSUSB_T + "    |__ Port 004: Dev 005, If 0, Class=Wireless, Driver=[none], 12M\n"
    lsusb = LSUSB + "Bus 001 Device 005: ID 0bda:b85b Realtek Semiconductor Corp. Bluetooth Radio\n"
    ctx = context(make_ctx, tmp_path, "debian", lsusb=lsusb, tree=tree, root=make_root(tmp_path, wifi=False))
    plan = MissingDriversModule().plan(ctx, {})
    assert set(plan.actions[0].argv) >= {"firmware-iwlwifi", "firmware-realtek"}


# ------------------------------------------------------------------ (c) no mapping / not offered
def test_unknown_device_is_reported_and_nothing_is_installed(make_ctx, tmp_path):
    lspci = LSPCI + ("0000:03:00.0 Ethernet controller [0200]: Acme Networks NX-1 [1234:5678]\n"
                     "\tKernel modules: acme_nx\n")
    ctx = context(make_ctx, tmp_path, lspci=lspci)
    m = MissingDriversModule()
    reason = m.skip_reason(ctx)
    assert "no package known, reported: Acme Networks NX-1 [1234:5678]" in reason and "acme_nx not bound" in reason
    plan = m.plan(ctx, {})
    assert plan.empty and any("no package known" in n for n in plan.notes)
    assert mutating(ctx) == []


def test_debian_without_non_free_firmware_reports_and_adds_no_repository(make_ctx, tmp_path):
    root = make_root(tmp_path, firmware=FIRMWARE_OK[:1])
    ctx = context(make_ctx, tmp_path, "debian", log=LOG_BT_FAIL, root=root, offered=set())
    m = MissingDriversModule()
    reason = m.skip_reason(ctx)
    assert "firmware-iwlwifi is not in the debian repositories" in reason
    plan = m.plan(ctx, {})
    assert plan.empty and mutating(ctx) == []


def test_missing_tools_are_reported_never_a_crash(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path, tools=())
    reason = MissingDriversModule().skip_reason(ctx)
    assert reason.startswith(NO_MISSING) and "lspci is not available" in reason and "kernel log not readable" in reason


# ------------------------------------------------------------------ (e) dry run / (f) second run
def test_dry_run_executes_no_mutating_command(make_ctx, tmp_path):
    root = make_root(tmp_path, firmware=FIRMWARE_OK[:1])
    ctx = context(make_ctx, tmp_path, log=LOG_BT_FAIL, root=root, dry_run=True)
    m = MissingDriversModule()
    plan = m.plan(ctx, {})
    result = m.apply(ctx, plan)
    assert result.done == ["drivers.install"]
    assert ctx.runner.executed_mutating == [] and m.verify(ctx, plan) == []


def test_apply_installs_then_second_run_is_a_no_op(make_ctx, tmp_path):
    root = make_root(tmp_path, firmware=FIRMWARE_OK[:1])
    ctx = context(make_ctx, tmp_path, log=LOG_BT_FAIL, root=root)
    m = MissingDriversModule()
    plan = m.plan(ctx, {})
    m.apply(ctx, plan)
    assert [c.argv[-1] for c in ctx.runner.executed_mutating] == ["linux-firmware-intel"]

    # the package put the file on disk; the kernel log of this boot still shows the old failure
    installed_file = root / "usr/lib/firmware/intel/ibt-0040-0041.sfi.zst"
    installed_file.parent.mkdir(parents=True, exist_ok=True)
    installed_file.write_bytes(b"fw")
    again = context(make_ctx, tmp_path / "2", log=LOG_BT_FAIL, root=root, installed={"linux-firmware-intel"})
    assert m.skip_reason(again) == NO_MISSING
    assert m.plan(again, {}).empty and mutating(again) == []


def test_installed_package_with_device_still_waiting_reports_reboot(make_ctx, tmp_path):
    root = make_root(tmp_path, firmware=FIRMWARE_OK[:1])
    ctx = context(make_ctx, tmp_path, log=LOG_BT_FAIL, root=root, installed={"linux-firmware-intel"})
    m = MissingDriversModule()
    reason = m.skip_reason(ctx)
    assert "linux-firmware-intel is already installed: reboot" in reason
    assert m.plan(ctx, {}).empty and mutating(ctx) == []


def test_verify_says_reboot_needed_while_the_device_still_waits(make_ctx, tmp_path):
    root = make_root(tmp_path, firmware=FIRMWARE_OK[:1], bluetooth=False)
    ctx = context(make_ctx, tmp_path, root=root)
    m = MissingDriversModule()
    plan = m.plan(ctx, {})
    after = context(make_ctx, tmp_path / "v", root=root, installed={"linux-firmware-intel"})
    ctx.runner, ctx.facts["package_manager"] = after.runner, after.facts["package_manager"]
    checks = m.verify(ctx, plan)
    assert [(c.name, c.ok) for c in checks] == [("linux-firmware-intel", True)]
    assert "reboot needed" in checks[0].detail


def test_verify_after_a_firmware_failure_says_reboot_or_reload(make_ctx, tmp_path):
    root = make_root(tmp_path, firmware=FIRMWARE_OK[:1])
    ctx = context(make_ctx, tmp_path, log=LOG_BT_FAIL, root=root)
    m = MissingDriversModule()
    plan = m.plan(ctx, {})
    installed_file = root / "usr/lib/firmware/intel/ibt-0040-0041.sfi.zst"
    installed_file.parent.mkdir(parents=True, exist_ok=True)
    installed_file.write_bytes(b"fw")
    after = context(make_ctx, tmp_path / "v", log=LOG_BT_FAIL, root=root, installed={"linux-firmware-intel"})
    ctx.runner, ctx.facts["package_manager"] = after.runner, after.facts["package_manager"]
    checks = m.verify(ctx, plan)
    assert [(c.name, c.ok, c.detail) for c in checks] == [("linux-firmware-intel", True, RELOAD_NEEDED)]


@pytest.mark.parametrize("name", ["regulatory.db", "regulatory.db.p7s", "brcm/brcmfmac43455-sdio.clm_blob",
                                  "intel/ibt-0040-0041.ddc"])
def test_optional_firmware_is_not_a_missing_driver(make_ctx, tmp_path, name):
    log = LOG_OK + f"x 0000:00:14.3: Direct firmware load for {name} failed with error -2\n"
    ctx = context(make_ctx, tmp_path, log=log)
    m = MissingDriversModule()
    assert m.skip_reason(ctx) == NO_MISSING and m.plan(ctx, {}).empty


def test_unbound_pci_device_with_a_firmware_rule_carries_the_kernel_module_note(make_ctx, tmp_path):
    unbound = LSPCI.replace("\tKernel driver in use: iwlwifi\n", "")
    plan = MissingDriversModule().plan(context(make_ctx, tmp_path, lspci=unbound), {})
    assert [n for n in plan.notes if UNBOUND_NOTE in n and "[8086:7a70]" in n]
    other = context(make_ctx, tmp_path / "b", log=LOG_BT_FAIL,
                    root=make_root(tmp_path / "b", firmware=FIRMWARE_OK[:1]))
    assert not any(UNBOUND_NOTE in n for n in MissingDriversModule().plan(other, {}).notes)


def test_rollback_claims_nothing(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path)
    result = MissingDriversModule().rollback(ctx, [])
    assert result.status == "skipped" and "not rolled back (D6)" in result.messages[0]
