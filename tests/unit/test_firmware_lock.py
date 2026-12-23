"""Firmware / boot / raw-disk lock (SYS-055, owner 2026-12-22): core/firmware_lock.py through CommandRunner.run, and
the protected packages that go with it (DBL-003). FakeRunner only: no listed command is ever executed here."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from fai_linop.core.errors import LinopError
from fai_linop.core.firmware_lock import LOCKED_NAMES, forbidden_reason
from fai_linop.core.runner import FakeRunner, RealRunner
from fai_linop.debloat.protected import COMMON, FAMILY, ProtectedSet, protected_set
from fai_linop.recovery.reset import ResetModule
from m9kit import m9_ctx

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "fai_linop"

FORBIDDEN_TOOLS = """
efibootmgr -c -d /dev/sda -p 1 -L Linux
efibootmgr -o 0001,0000
efibootmgr -b 0003 -B
efibootmgr -vB
efibootmgr --create
efibootmgr --bootnext=0001
/usr/bin/efibootmgr -n 0001
fwupdmgr update
fwupdmgr install firmware.cab
fwupdmgr upgrade
fwupdmgr downgrade
fwupdmgr reinstall
fwupdmgr -y update
fwupdtool install firmware.cab
flashrom -p internal -w bios.rom
grub-install /dev/sda
grub2-install --target=x86_64-efi
update-grub
/usr/sbin/update-grub
update-grub2
update-grub -o /tmp/grub.cfg
update-grub --help
bootctl install
bootctl update
bootctl remove
bootctl --esp-path=/efi install
mokutil --import MOK.der
mokutil -i MOK.der
mokutil --delete MOK.der
mokutil --reset
mokutil --disable-validation
mokutil --enable-validation
efivar -w -n name -f file
efivar --write
efivar -a -n name -f file
setpci -s 00:1f.0 dc.b=8
wrmsr 0x1a0 0x0
hwclock -w
hwclock --systohc
hwclock --systo
hwclock -uw
timedatectl set-local-rtc 1
timedatectl --adjust-system-clock set-local-rtc 1
timedatectl set-time 2026-12-23
timedatectl --no-ask-password set-time 08:00
systemctl reboot --firmware-setup
systemctl --firmware reboot
mkfs /dev/sdb1
mkfs.ext4 /dev/sdb1
mkfs.vfat disk.img
mke2fs /dev/sdb1
wipefs -a /dev/sdb
sgdisk --zap-all /dev/sdb
sfdisk /dev/sdb
parted -s /dev/sdb mklabel gpt
fdisk /dev/sdb
blkdiscard /dev/nvme0n1
nvme format /dev/nvme0n1
nvme sanitize /dev/nvme0
nvme fw-download /dev/nvme0 --fw=x.bin
nvme fw-commit /dev/nvme0
hdparm --security-erase p /dev/sda
hdparm --dco-restore /dev/sda
hdparm --trim-sector-ranges 0:8 /dev/sda
hdparm -Np100000 /dev/sda
dd if=x.iso of=/dev/sdb bs=4M
dd if=x of=/boot/vmlinuz-linux
""".strip().splitlines()

FORBIDDEN_PATHS = """
rm -f /sys/firmware/efi/efivars/Boot0000-8be4df61
rm -rf /boot
rm -rf /boot/
rm -rf -- /boot/efi/EFI
rm -rf /var/../boot/grub
rm -rf //boot//grub
rm -rf /efi/EFI
rm -rf /
rm --recursive /sys
rm /dev/sda
rm /dev/null
mv /boot/vmlinuz-linux /tmp/x
mv /tmp/x /boot/vmlinuz-linux
mv -t /boot /tmp/x
cp /tmp/x /boot/vmlinuz-linux
cp -t /efi /tmp/x
cp --target-directory=/boot/efi /tmp/x
cp --target /boot /tmp/x
cp /tmp/x.img /dev/sdb
cp /tmp/x /boot -S .bak
install -m 0644 /tmp/x /boot/loader.conf
install -Dm644 /tmp/x /efi/loader/loader.conf
install -m 0644 /dev/stdin /boot/grub/custom.cfg
install -d -m 0700 /boot/new
tee /boot/grub/grub.cfg
tee -a /sys/firmware/efi/efivars/x
truncate -s 0 /boot/initramfs-linux.img
grub-mkconfig -o /boot/grub/grub.cfg
grub-mkconfig -o/boot/grub/grub.cfg
grub-mkconfig --output=/efi/grub/grub.cfg
grub-mkconfig --output /boot/grub/grub.cfg
grub2-mkconfig -o /boot/grub2/grub.cfg
/usr/sbin/grub2-mkconfig -o /boot/efi/EFI/fedora/grub.cfg
ln -s /tmp/x /boot/x
ln -sf /tmp/x /dev/sda
chmod 600 /boot/grub/grub.cfg
chmod -w /boot/grub/grub.cfg
chmod -R 700 /
chmod --reference=/etc/fstab /boot/x
chown -R root:root /boot
chattr -i /sys/firmware/efi/efivars/x
chattr +i /boot/x
""".strip().splitlines()

WRAPPED = [
    ["sudo", "efibootmgr", "-B"],
    ["sudo", "-n", "-u", "root", "--", "flashrom", "-w", "x"],
    ["env", "LC_ALL=C", "fwupdmgr", "update"],
    ["env", "-C", "/boot", "rm", "-f", "vmlinuz-linux"],
    ["env", "-S", "bootctl install"],
    ["timeout", "-k", "5", "60", "wipefs", "-a", "/dev/sdb"],
    ["nice", "-n", "10", "ionice", "-c3", "dd", "if=x", "of=/dev/sdb"],
    ["sh", "-c", "sync; efibootmgr -b 0001 -B"],
    ["bash", "-euc", "cd /tmp && if true; then X=1 grub-install /dev/sda; fi"],
    ["bash", "-c", "echo 1\nrm -rf '/boot/grub'"],
    ["bash", "-c", "echo x >/sys/firmware/efi/efivars/y 2>/dev/null"],
    ["bash", "-c", "cat x.img | tee /dev/sdb"],
    ["bash", "-c", "grub-mkconfig > /boot/grub/grub.cfg"],
    ["sudo", "--", "grub2-mkconfig", "-o", "/boot/grub2/grub.cfg"],
]

ALLOWED = [line.split() for line in """
smartctl -H /dev/sda
timeshift --create --scripted --comments x --tags O
snapper -c root create --description x
btrfs subvolume snapshot -r / /.snapshots/x
systemctl reboot
systemctl list-unit-files --full --failed --force
timedatectl set-ntp true
timedatectl
timedatectl status
timedatectl show --property=NTP
grub-mkconfig
grub-mkconfig -o /tmp/grub.cfg
grub2-mkconfig --output=/dev/stdout
grub2-mkconfig --help
pacman -Syu --noconfirm
pacman -S --needed efibootmgr fwupd parted os-prober
apt-get upgrade -y
env DEBIAN_FRONTEND=noninteractive apt-get install -y fwupd
dnf upgrade -y
mkinitcpio -P
dracut --force
update-initramfs -u
rm -rf /run/linop-blackarch
rm -f /var/lib/pacman/db.lck
rm -rf /bootstrap /home/u/boot /home/u/dev
install -m 0644 /dev/stdin /etc/sysctl.d/99-linop-security.conf
install -D -m 644 /dev/stdin /etc/modprobe.d/nvidia.conf
cp /boot/config-6.12 /tmp/config
cp --preserve=timestamps /etc/fstab /tmp/fstab
mv -f /etc/x.tmp /etc/x
chown root:root /etc/x
chmod 600 /etc/x
tee /dev/null
dd if=/dev/zero of=/home/u/file bs=1M
dd if=/dev/sda of=/dev/null
efibootmgr
efibootmgr -v
fwupdmgr get-devices
fwupdmgr --version
mokutil --sb-state
mokutil --list-enrolled --short
hwclock
hwclock -r
hwclock --show --utc
bootctl
bootctl status
efivar -l
nvme list
nvme smart-log /dev/nvme0
hdparm -I /dev/sda
hdparm -N /dev/sda
setpci -s 00:1f.0 dc.b
sudo -v
sudo -n true
timeout 5
""".strip().splitlines()] + [
    ["bash", "-c", "command -v grub-install >/dev/null 2>&1 || echo none"],
    ["sh", "-c", "echo 'unbalanced"],
    ["bash", "/run/linop-blackarch/strap.sh"],
    ["echo", "efibootmgr", "-B"],
]


def label(argv) -> str:
    return argv if isinstance(argv, str) else " ".join(argv)


# ------------------------------------------------------------------ (1) refused, real run and dry run
@pytest.mark.parametrize("command", [c.split() for c in FORBIDDEN_TOOLS + FORBIDDEN_PATHS] + WRAPPED, ids=label)
def test_forbidden_command_never_runs(command):
    for dry_run in (False, True):
        for mutating in (True, False):  # a wrong flag does not open the lock
            for sudo in (True, False):
                runner = FakeRunner(dry_run=dry_run)
                with pytest.raises(LinopError, match="never runs this") as exc:
                    runner.run(command, sudo=sudo, mutating=mutating)
                assert "\n" not in str(exc.value)
                assert runner.calls == [] and runner.timeouts == []  # not executed, not even planned


def test_real_runner_is_locked_before_it_starts_a_process(monkeypatch):
    def started(*args, **kwargs):
        raise AssertionError("a process was started")

    monkeypatch.setattr("fai_linop.core.runner.subprocess.run", started)
    monkeypatch.setattr("fai_linop.core.runner.subprocess.Popen", started)
    for kwargs in ({}, {"on_line": print}):
        with pytest.raises(LinopError, match="efibootmgr writes UEFI boot entries"):
            RealRunner().run(["efibootmgr", "-B"], **kwargs)


def test_relative_path_is_read_from_the_working_directory(tmp_path):
    assert forbidden_reason(["rm", "-f", "vmlinuz-linux"], "/boot")
    assert forbidden_reason(["rm", "-rf", "../boot"], "/etc")
    assert forbidden_reason(["rm", "-f", "vmlinuz-linux"], tmp_path) is None
    with pytest.raises(LinopError):
        FakeRunner().run(["rm", "-f", "vmlinuz-linux"], cwd="/boot")


# ------------------------------------------------------------------ (2) what FAI_LinOP runs today stays free
@pytest.mark.parametrize("command", ALLOWED, ids=label)
def test_allowed_command_passes(command):
    assert forbidden_reason(command, "/") is None
    runner = FakeRunner()
    runner.run(command, sudo=True)
    assert [c.executed for c in runner.calls] == [True]


# ------------------------------------------------------------------ (3) the source holds no locked command
def locked_words(text: str) -> set[str]:
    """Locked names in a string: the whole string (an argv item) or the first word of a command line."""
    words = text.split()
    names = {w.rsplit("/", 1)[-1] for w in words[:1]} if len(words) > 1 and "-" in text else set()
    names |= {text.strip().rsplit("/", 1)[-1]}
    return {n for n in names if n in LOCKED_NAMES or n.startswith("mkfs.")}


# package names, not commands
SOURCES = sorted(set(PACKAGE.rglob("*.py")) - {PACKAGE / "core/firmware_lock.py", PACKAGE / "debloat/protected.py"})


@pytest.mark.parametrize("path", [*SOURCES, REPO / "main.py"], ids=lambda p: str(p.relative_to(REPO)))
def test_no_locked_command_in_the_source(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert not locked_words(node.value), f"{path.name}:{node.lineno}: {node.value[:80]!r}"


def test_protected_table_names_packages_only():
    """The one exception: the names in debloat/protected.py stand in the package tables, nowhere else."""
    tree = ast.parse((PACKAGE / "debloat/protected.py").read_text(encoding="utf-8"))
    tables = [n for n in tree.body if isinstance(n, ast.AnnAssign) and getattr(n.target, "id", "") in ("COMMON", "FAMILY")]
    inside = {id(n) for table in tables for n in ast.walk(table)}
    found = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
             and locked_words(n.value)]
    assert len(tables) == 2 and found and all(id(n) in inside for n in found)


def test_no_locked_command_in_setup_sh():
    code = "\n".join(line for line in (REPO / "setup.sh").read_text(encoding="utf-8").splitlines()
                     if not line.lstrip().startswith("#"))
    words = {w.rsplit("/", 1)[-1] for w in re.split(r"[\s;|&()\"'`]+", code)}
    assert not {w for w in words if w in LOCKED_NAMES or w.startswith("mkfs.")}


# ------------------------------------------------------------------ (4) protected packages
MICROCODE = {"arch": ("intel-ucode", "amd-ucode"), "debian": ("intel-microcode", "amd64-microcode"),
             "fedora": ("microcode_ctl", "amd-ucode-firmware")}


@pytest.mark.parametrize("family", sorted(MICROCODE))
def test_microcode_fwupd_and_os_prober_are_protected(make_ctx, tmp_path, family):
    ctx, _ = m9_ctx(make_ctx, tmp_path, family=family)
    pset = protected_set(ctx)
    assert {n: pset.why(n) for n in MICROCODE[family]} == dict.fromkeys(MICROCODE[family], "CPU microcode")
    assert pset.why("fwupd") == "firmware updates" and pset.why("os-prober") == "bootloader"
    static = ProtectedSet()
    for table in (COMMON, FAMILY[family]):
        for reason, names in table.items():
            static.add(names, reason)
    assert static.split([*MICROCODE[family], "fwupd", "os-prober"])[0] == []


ORPHANS = {  # family -> (orphan query, its output line for one package)
    "arch": (r"pacman -Qdtq", "{}\n"),
    "debian": (r"apt-get -s autoremove", "Remv {} [1.0]\n"),
    "fedora": (r"dnf repoquery .*--unneeded", "{}\n"),
}


@pytest.mark.parametrize("family", sorted(ORPHANS))
def test_reset_keeps_firmware_orphans(make_ctx, tmp_path, monkeypatch, family):
    monkeypatch.setattr("getpass.getuser", lambda: "arcontest")
    ctx, runner = m9_ctx(make_ctx, tmp_path, family=family)
    query, line = ORPHANS[family]
    kept = (*MICROCODE[family], "fwupd", "os-prober")
    runner.on_regex(query, stdout="".join(line.format(n) for n in ("libfoo", *kept)))
    plan = ResetModule(home=tmp_path / "home").plan(ctx, {"orphans": True})
    assert plan.orphans == ["libfoo"] and "libfoo" in plan.orphan_cmd
    assert not set(kept) & set(plan.orphan_cmd)
    for name in kept:
        assert any(p.startswith(f"{name} (orphan,") for p in plan.protected), name
