"""Debian and Ubuntu GPU drivers (GAM-003…005; one apt provider, Ubuntu as a small subclass, D4).

Debian: the NVIDIA driver is ``nvidia-driver`` + ``firmware-misc-nonfree`` (+ ``linux-headers-amd64`` for DKMS)
from the contrib / non-free components. FAI_LinOP never edits apt sources: when the components are not enabled,
the step is not planned and the report says what to add; when they are, using them needs its own yes.
Maxwell and newer only; Kepler and older keep nouveau.

Ubuntu: ``ubuntu-drivers`` decides. The plan reads its recommendation (``ubuntu-drivers devices``, read-only) for
the report and installs it with ``ubuntu-drivers install`` (``ubuntu-drivers-common`` first when it is missing).

AMD / Intel: Mesa + ``mesa-vulkan-drivers`` (+ the Xorg amdgpu driver); nothing proprietary. 32-bit libraries need
the i386 architecture, which FAI_LinOP does not add (reported).
"""

from __future__ import annotations

import re

from fai_linop.core.module import Action
from fai_linop.detect.gpu import GPU, GPUs
from fai_linop.gaming.base import DriverProvider, DriverStep, nvidia_generation

MESA = {"amd": ("mesa", "vulkan-radeon", "xf86-video-amdgpu"), "intel": ("mesa", "vulkan-intel")}
VULKAN = {"amd": "RADV", "intel": "ANV"}
COMPONENTS = ("debian-contrib", "debian-non-free")
_RECOMMENDED = re.compile(r"^\s*driver\s*:\s*(\S+).*\brecommended\b", re.MULTILINE)


def recommended_driver(text: str) -> str:
    """The package ``ubuntu-drivers devices`` marks as recommended ("" when none)."""
    match = _RECOMMENDED.search(text)
    return match.group(1) if match else ""


class DebianDrivers(DriverProvider):
    columns = ("debian",)
    always_ask = ("debian-non-free",)

    def nvidia(self, gpu: GPU, found: GPUs) -> DriverStep:
        in_use = self.in_use(gpu, found)
        if in_use:
            return DriverStep("nvidia", "NVIDIA driver", recommended=in_use, reason=f"{in_use} is already in use")
        if nvidia_generation(gpu) == "kepler-or-older":
            return DriverStep("nvidia", "NVIDIA driver", recommended="nouveau (Mesa)",
                              reason="Kepler or older: the current Debian NVIDIA driver does not support it; "
                                     "nouveau stays")
        return DriverStep("nvidia", "NVIDIA driver nvidia-driver (Debian non-free, DKMS)",
                          recommended="nvidia-driver (non-free)",
                          ids=("linux-headers-amd64", "nvidia-driver", "firmware-misc-nonfree"), kernel_module=True,
                          notes=["nvidia-driver blacklists nouveau; reboot afterwards"])

    def blocker(self, step: DriverStep) -> str:
        if step.key != "nvidia":
            return ""
        missing = [c.split("-", 1)[1] for c in COMPONENTS if not self.pm.repos.enabled(c)]
        if not missing:
            return ""
        return (f"the Debian {' and '.join(missing)} component(s) are not enabled; add `contrib non-free "
                "non-free-firmware` to your apt sources yourself (FAI_LinOP does not edit apt sources), then run "
                "this module again")

    def mesa(self, vendor: str) -> DriverStep:
        name = "AMD" if vendor == "amd" else "Intel"
        return DriverStep(vendor, f"Mesa + {VULKAN[vendor]} Vulkan ({name})",
                          recommended=f"Mesa + {VULKAN[vendor]} (open source)", ids=MESA[vendor])

    def thirty_two_bit(self) -> str:
        res = self.ctx.runner.run(["dpkg", "--print-foreign-architectures"], mutating=False)
        state = "enabled" if "i386" in res.stdout.split() else \
            "not enabled — FAI_LinOP does not add it (`sudo dpkg --add-architecture i386`)"
        return f"32-bit (Steam, Wine): i386 architecture {state}"


class UbuntuDrivers(DebianDrivers):
    columns = ("ubuntu",)
    always_ask = ()

    def recommendation(self) -> tuple[str, bool]:
        """(recommended package, whether ubuntu-drivers could be asked)."""
        if self.ctx.runner.which("ubuntu-drivers") is None:
            return "", False
        res = self.ctx.runner.run(["ubuntu-drivers", "devices"], mutating=False)
        return (recommended_driver(res.stdout) if res.ok else ""), res.ok

    def nvidia(self, gpu: GPU, found: GPUs) -> DriverStep:
        in_use = self.in_use(gpu, found)
        if in_use:
            return DriverStep("nvidia", "NVIDIA driver", recommended=in_use, reason=f"{in_use} is already in use")
        package, asked = self.recommendation()
        if asked and not package:
            return DriverStep("nvidia", "NVIDIA driver", recommended="none (ubuntu-drivers)",
                              reason="ubuntu-drivers recommends no NVIDIA driver for this GPU; nouveau stays")
        if package and package in self.installed(package):
            return DriverStep("nvidia", "NVIDIA driver", recommended=package,
                              reason=f"{package} is installed (active after a reboot)")
        shown = package or "chosen by ubuntu-drivers"
        install = Action("nvidia.ubuntu-drivers", f"Install the recommended NVIDIA driver with ubuntu-drivers ({shown})",
                         kind="package", reversible=False, needs_network=True, needs_reboot=True,
                         argv=("ubuntu-drivers", "install"), sudo=True,
                         details=["ubuntu-drivers devices lists the candidates; install picks the recommended one"])
        step = DriverStep("nvidia", f"NVIDIA driver via ubuntu-drivers ({shown})", recommended=shown,
                          ids=("ubuntu-drivers-common",), actions=[install], kernel_module=True)
        if not asked:
            step.notes.append("ubuntu-drivers is not installed yet: the recommendation is made when it runs")
        return step

    def blocker(self, step: DriverStep) -> str:
        return ""
