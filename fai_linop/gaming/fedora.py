"""Fedora GPU drivers (GAM-003…005).

NVIDIA: ``akmod-nvidia`` (+ ``xorg-x11-drv-nvidia-cuda`` for nvidia-smi / NVENC) from RPM Fusion nonfree — an
external repository, enabled only with its own yes (rule 4); RPM Fusion free is enabled with it (the nonfree
release package needs it). akmods builds the module after the install; with Secure Boot it must be signed (MOK).
Maxwell and newer; Kepler and older keep nouveau.

AMD / Intel: Mesa + ``mesa-vulkan-drivers`` (+ the Xorg amdgpu driver); nothing proprietary.
"""

from __future__ import annotations

from fai_linop.detect.gpu import GPU, GPUs
from fai_linop.gaming.base import DriverProvider, DriverStep, nvidia_generation

MESA = {"amd": ("mesa", "vulkan-radeon", "xf86-video-amdgpu"), "intel": ("mesa", "vulkan-intel")}
VULKAN = {"amd": "RADV", "intel": "ANV"}


class FedoraDrivers(DriverProvider):
    columns = ("fedora",)
    companions = {"rpmfusion-nonfree": ("rpmfusion-free",)}

    def nvidia(self, gpu: GPU, found: GPUs) -> DriverStep:
        in_use = self.in_use(gpu, found)
        if in_use:
            return DriverStep("nvidia", "NVIDIA driver", recommended=in_use, reason=f"{in_use} is already in use")
        if nvidia_generation(gpu) == "kepler-or-older":
            return DriverStep("nvidia", "NVIDIA driver", recommended="nouveau (Mesa)",
                              reason="Kepler or older: akmod-nvidia does not support it; nouveau stays")
        return DriverStep("nvidia", "NVIDIA driver akmod-nvidia (RPM Fusion nonfree)",
                          recommended="akmod-nvidia (RPM Fusion nonfree)",
                          ids=("akmod-nvidia", "xorg-x11-drv-nvidia-cuda"), kernel_module=True,
                          notes=["akmods builds the module after the install (a few minutes): wait for it "
                                 "(`modinfo -F version nvidia`) before rebooting"])

    def mesa(self, vendor: str) -> DriverStep:
        name = "AMD" if vendor == "amd" else "Intel"
        return DriverStep(vendor, f"Mesa + {VULKAN[vendor]} Vulkan ({name})",
                          recommended=f"Mesa + {VULKAN[vendor]} (open source)", ids=MESA[vendor])

    def thirty_two_bit(self) -> str:
        return "32-bit (Steam, Wine): Fedora installs the .i686 libraries as dependencies; nothing to enable"
