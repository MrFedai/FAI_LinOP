"""Arch Linux GPU drivers (GAM-003…005; the owner's machine, D20: Arch + NVIDIA).

NVIDIA, chosen by GPU generation (``base.nvidia_generation``):
- Turing and newer: ``nvidia-open`` (prebuilt for the stock ``linux`` kernel) or ``nvidia-open-dkms`` (any other
  kernel: the running release does not end in ``-arch…``), + ``nvidia-utils``, ``lib32-nvidia-utils`` (multilib),
  ``nvidia-settings``. Arch's NVIDIA packages are open-module only; the proprietary module is no longer packaged.
- Maxwell, Pascal, Volta: the 580xx legacy branch from the AUR (third-party: the AUR needs its own yes).
- Kepler and older: no current driver; nouveau (Mesa) stays.
- A GPU already driven by the NVIDIA module keeps its module (switching flavours is left to the user); only the
  missing 32-bit userspace for Steam / Wine is offered.

AMD / Intel: Mesa + the Vulkan driver (RADV / ANV) and their lib32 counterparts; nothing proprietary. Every lib32
package needs [multilib], which is enabled only with its own yes (package/repos.py: pacman.conf backed up).
"""

from __future__ import annotations

from fai_linop.detect.gpu import GPU, GPUs
from fai_linop.gaming.base import DriverProvider, DriverStep, nvidia_generation, read, sys_path

KERNEL_RELEASE = "/proc/sys/kernel/osrelease"
MESA = {
    "amd": ("mesa", "lib32-mesa", "vulkan-radeon", "lib32-vulkan-radeon", "xf86-video-amdgpu"),
    "intel": ("mesa", "lib32-mesa", "vulkan-intel", "lib32-vulkan-intel"),
}
VULKAN = {"amd": "RADV", "intel": "ANV"}


class ArchDrivers(DriverProvider):
    columns = ("arch",)
    always_ask = ("aur",)  # the AUR is third-party: its own yes even when a helper is installed

    def kernel_release(self) -> str:
        return (read(sys_path(self.ctx, KERNEL_RELEASE)) or "").strip()

    def nvidia(self, gpu: GPU, found: GPUs) -> DriverStep:
        in_use = self.in_use(gpu, found)
        if in_use:
            have = self.installed("nvidia-utils", "nvidia-580xx-utils")
            lib32 = ("lib32-nvidia-utils",) if "nvidia-utils" in have else \
                ("lib32-nvidia-legacy-utils",) if "nvidia-580xx-utils" in have else ()
            step = DriverStep("nvidia", "NVIDIA 32-bit userspace for the driver in use", recommended=in_use,
                              ids=lib32, notes=[f"{in_use} is in use: the kernel module is left as it is"])
            if not lib32:
                step.reason = f"{in_use} is in use; its userspace package is not one FAI_LinOP knows — left as is"
            return step
        generation = nvidia_generation(gpu)
        if generation == "turing+":
            release = self.kernel_release()
            stock = not release or "-arch" in release
            kmod = "nvidia-open" if stock else "nvidia-open-dkms"
            step = DriverStep("nvidia", f"NVIDIA driver {kmod} (open kernel modules, Turing and newer)",
                              recommended=f"{kmod} (open kernel modules)",
                              ids=(kmod, "nvidia-utils", "lib32-nvidia-utils", "nvidia-settings"),
                              kernel_module=True)
            if not release:
                step.notes.append("kernel release not readable: assuming the stock linux kernel (nvidia-open)")
            elif not stock:
                step.notes.append(f"kernel {release} is not the stock linux kernel: DKMS builds the module; install "
                                  "the headers package of your kernel (e.g. linux-lts-headers) — not guessed")
            return step
        if generation == "maxwell-volta":
            return DriverStep("nvidia", "NVIDIA legacy driver 580xx (AUR, Maxwell / Pascal / Volta)",
                              recommended="nvidia-580xx-dkms (AUR legacy branch)",
                              ids=("nvidia-legacy-dkms", "nvidia-legacy-utils", "lib32-nvidia-legacy-utils"),
                              kernel_module=True,
                              notes=["DKMS: the headers package of your kernel must be installed (linux-headers "
                                     "for the stock kernel)"])
        return DriverStep("nvidia", "NVIDIA driver", recommended="nouveau (Mesa)",
                          reason="Kepler or older: no current NVIDIA driver supports it; the open nouveau driver stays")

    def mesa(self, vendor: str) -> DriverStep:
        return DriverStep(vendor, f"Mesa + {VULKAN[vendor]} Vulkan ({vendor.upper() if vendor == 'amd' else 'Intel'}, "
                                  "with 32-bit libraries)",
                          recommended=f"Mesa + {VULKAN[vendor]} (open source)", ids=MESA[vendor])

    def thirty_two_bit(self) -> str:
        state = "enabled" if self.pm.repos.enabled("multilib") else "not enabled — enabled only with your yes"
        return f"32-bit (Steam, Wine, lib32 drivers): [multilib] {state}"
