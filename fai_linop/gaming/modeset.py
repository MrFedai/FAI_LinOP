"""NVIDIA ``nvidia_drm.modeset`` check and the optional drop-in (GAM-008).

The check is read-only: the live value ``/sys/module/nvidia_drm/parameters/modeset`` (``Y`` / ``N``, present only
while the module is loaded), the kernel command line (``/proc/cmdline``) and the modprobe configuration
(``/etc/modprobe.d``, ``/usr/lib/modprobe.d``, ``/lib/modprobe.d``: an ``options nvidia_drm modeset=…`` line).

States: ``enabled`` (live value Y) · ``configured`` (set to 1 in the cmdline / modprobe.d but not live yet: a
reboot is pending) · ``missing`` (live value N, or set to 0) · ``unknown`` (module not loaded, nothing configured).

The change, only with its own explicit yes: FAI_LinOP's own drop-in ``/etc/modprobe.d/linop-nvidia.conf`` (verified
backup when it exists, rollback removes it) + the initramfs rebuild of the distro's tool (mkinitcpio / dracut /
update-initramfs, whichever is installed; rollback rebuilds again after the drop-in is gone). The bootloader and
the kernel command line are never edited; when no known initramfs tool is installed, a manual note says what to do.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from fai_linop.core.runner import CommandRunner

DROPIN = "/etc/modprobe.d/linop-nvidia.conf"
DROPIN_CONTENT = ("# Managed by FAI_LinOP (gaming.drivers, GAM-008). `linop rollback` removes this file.\n"
                  "options nvidia_drm modeset=1\n")
SYSFS = "/sys/module/nvidia_drm/parameters/modeset"
DRIVER_VERSION = "/sys/module/nvidia/version"  # world-readable, unlike the modeset parameter (root-only since ~560)
DEFAULT_ON_SINCE = 560  # NVIDIA 560+ defaults to nvidia_drm.modeset=1
CMDLINE = "/proc/cmdline"
MODPROBE_DIRS = ("/etc/modprobe.d", "/usr/lib/modprobe.d", "/lib/modprobe.d")
_OPTION = re.compile(r"^\s*options\s+nvidia[_-]drm\s+(?:.*\s)?modeset=(\d)", re.MULTILINE)
_CMDLINE = re.compile(r"(?:^|\s)nvidia[_-]drm\.modeset=(\d)(?:\s|$)")
MANUAL = ("add `options nvidia_drm modeset=1` to a file in /etc/modprobe.d and rebuild your initramfs, "
          "or add `nvidia_drm.modeset=1` to the kernel parameters of your bootloader")


@dataclass(frozen=True)
class Modeset:
    state: str  # enabled | default | configured | missing | unknown
    detail: str
    sources: tuple[str, ...] = ()  # where a modeset value was found

    @property
    def wants_change(self) -> bool:
        return self.state in ("missing", "unknown")


def _under(root: Path, absolute: str) -> Path:
    return root / absolute.lstrip("/")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def configured_values(root: Path) -> list[tuple[str, str]]:
    """(source, value) for every modeset setting found in the cmdline and the modprobe configuration."""
    found: list[tuple[str, str]] = []
    match = _CMDLINE.search(_read(_under(root, CMDLINE)))
    if match:
        found.append(("kernel command line", match.group(1)))
    for directory in MODPROBE_DIRS:
        base = _under(root, directory)
        try:
            files = sorted(p for p in base.iterdir() if p.suffix == ".conf")
        except OSError:
            continue
        for path in files:
            for value in _OPTION.findall(_read(path)):
                found.append((f"{directory}/{path.name}", value))
    return found


def check_modeset(root: Path) -> Modeset:
    live = _read(_under(root, SYSFS)).strip()
    values = configured_values(root)
    sources = tuple(f"{src}: modeset={val}" for src, val in values)
    if live == "Y":
        return Modeset("enabled", "nvidia_drm.modeset is active (Y)", sources)
    if any(val == "0" for _, val in values):
        where = ", ".join(src for src, val in values if val == "0")
        return Modeset("missing", f"modeset is set to 0 in {where}", sources)
    if any(val == "1" for _, val in values):
        where = ", ".join(src for src, val in values if val == "1")
        return Modeset("configured", f"set to 1 in {where}; active after a reboot", sources)
    if live == "N":
        return Modeset("missing", "nvidia_drm is loaded with modeset=N and nothing sets it", sources)
    version = _read(_under(root, DRIVER_VERSION)).strip()
    major = int(version.split(".")[0]) if version.split(".")[0].isdigit() else 0
    if major >= DEFAULT_ON_SINCE:  # owner 2026-11-30: no initramfs rebuild for a value the driver already sets
        return Modeset("default", f"NVIDIA {version} turns modeset on by default ({DEFAULT_ON_SINCE}+)", sources)
    return Modeset("unknown", "nvidia_drm is not loaded and nothing sets modeset (recent drivers default to 1)",
                   sources)


# initramfs tool per distro family, in the order they are looked for (the installed one wins)
INITRAMFS: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
    "arch": (("mkinitcpio", ("mkinitcpio", "-P")), ("dracut", ("dracut", "--force", "--regenerate-all"))),
    "debian": (("update-initramfs", ("update-initramfs", "-u", "-k", "all")),
               ("dracut", ("dracut", "--force", "--regenerate-all"))),
    "fedora": (("dracut", ("dracut", "--force", "--regenerate-all")),),
}


def initramfs_argv(family: str | None, runner: CommandRunner) -> tuple[str, ...] | None:
    """The rebuild command of the installed initramfs tool, or None (unknown mechanism → manual note)."""
    for tool, argv in INITRAMFS.get(family or "", ()):
        if runner.which(tool):
            return argv
    return None
