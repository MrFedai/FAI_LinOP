"""Gaming compatibility report (GAM-010), shown BEFORE anything is asked or installed.

Read-only: GPUs and the driver bound to each (M2), the recommended driver per GPU on this distro, the 32-bit /
multilib state, external repositories a step needs, Vulkan drivers present (ICD files), Secure Boot (EFI variable)
for out-of-tree kernel modules, ``nvidia_drm.modeset`` and the session — which gaming never depends on (D12).
``will_lines`` adds what this run will and will not do once the answers are known.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from fai_linop.detect.gpu import VENDOR_NAMES, GPUs
from fai_linop.gaming.base import DriverStep
from fai_linop.gaming.modeset import Modeset
from fai_linop.package.repos import repo_for

ICD_DIRS = ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d")
EFI = "/sys/firmware/efi"
SECURE_BOOT_VAR = "/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
NEVER = ("never done: bootloader or kernel command line edits, apt source edits, adding the i386 architecture, "
         "switching an NVIDIA driver that is already in use")


def _under(root: Path, absolute: str) -> Path:
    return root / absolute.lstrip("/")


def vulkan_icds(root: Path) -> list[str]:
    names: list[str] = []
    for directory in ICD_DIRS:
        try:
            names += sorted(p.name for p in _under(root, directory).iterdir() if p.suffix == ".json")
        except OSError:
            continue
    return list(dict.fromkeys(names))


def secure_boot(root: Path) -> str:
    """enabled | disabled | bios (no EFI) | unknown (EFI, variable not readable)."""
    if not _under(root, EFI).is_dir():
        return "bios"
    try:
        data = _under(root, SECURE_BOOT_VAR).read_bytes()
    except OSError:
        return "unknown"
    if len(data) < 5:
        return "unknown"
    return "enabled" if data[4] == 1 else "disabled"


@dataclass
class Compatibility:
    lines: list[str] = field(default_factory=list)
    secure_boot: str = "unknown"
    icds: list[str] = field(default_factory=list)


def compatibility(root: Path, found: GPUs, steps: Sequence[tuple[str, DriverStep]], *, distro: str,
                  thirty_two_bit: str, repos: Sequence[str], modeset: Modeset | None, session: str) -> Compatibility:
    """``steps`` = (GPU label, its driver step); ``repos`` = repositories the steps need that are not enabled."""
    out = Compatibility(secure_boot=secure_boot(root), icds=vulkan_icds(root))
    lines = out.lines
    lines.append(f"Distribution column: {distro}")
    if not found.devices:
        lines.append("GPU: none detected — no driver step (" + "; ".join(found.problems or ("no display device",)) + ")")
    for label, step in steps:
        lines.append(f"GPU: {label} — recommended: {step.recommended or 'nothing to install'}")
        if step.reason:
            lines.append(f"  no driver step: {step.reason}")
    for gpu in found.devices:
        if gpu.vendor in ("virtual", "other"):
            lines.append(f"GPU: {gpu.label} — no driver step (virtual / unknown vendor: the kernel driver is used)")
    if found.nvidia_module:
        lines.append(f"NVIDIA kernel module loaded: {found.nvidia_module} {found.nvidia_driver}".rstrip())
    if found.hybrid:
        vendors = " + ".join(VENDOR_NAMES[v] for v in found.vendors if v in ("nvidia", "amd", "intel"))
        lines.append(f"Hybrid graphics ({vendors}): each GPU gets its own driver step; "
                     "run games on the discrete GPU with PRIME offload (prime-run / __NV_PRIME_RENDER_OFFLOAD=1, "
                     "DRI_PRIME=1)")
    if thirty_two_bit:
        lines.append(thirty_two_bit)
    for repo_id in repos:
        repo = repo_for(repo_id)
        lines.append(f"External / optional source needed: {repo.title} — not enabled; added only with your yes"
                     + (f" ({repo.note})" if repo.note else ""))
    lines.append("Vulkan drivers (ICD): " + (", ".join(out.icds) if out.icds else "none found"))
    sb = {"enabled": "enabled — out-of-tree kernel modules (DKMS / akmod / NVIDIA) must be signed (MOK) or they "
                     "will not load",
          "disabled": "disabled",
          "bios": "not in use (legacy BIOS boot)",
          "unknown": "unknown (EFI variable not readable)"}[out.secure_boot]
    if any(step.kernel_module and step.installs for _, step in steps) or out.secure_boot == "enabled":
        lines.append(f"Secure Boot: {sb}")
    if modeset is not None:
        lines.append(f"nvidia_drm.modeset: {modeset.state} — {modeset.detail}")
    lines.append(f"Session: {session} — gaming setup does not depend on a desktop (D12)")
    return out


def will_lines(will: Sequence[str], wont: Sequence[str]) -> list[str]:
    out = [f"will do: {w}" for w in will] or ["will do: nothing"]
    out += [f"will not do: {w}" for w in wont]
    out.append(NEVER)
    return out
