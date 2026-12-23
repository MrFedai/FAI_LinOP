"""Protected components (DBL-003, D19, brief phase 9 "Never automatically remove critical components").

A package removal planned by FAI_LinOP (GNOME debloat, orphan cleanup) never contains a protected package, and a
removal whose dependency impact would take a protected package with it is refused as a whole. The set is built from

- a static per-family table: package manager, network stack, base system + essential services, bootloader, core
  system libraries, kernels (+ name prefixes for versioned kernel packages), CPU microcode, firmware updates,
  desktop metapackages (every desktop's, not only the active one's);
- the D19 list (the v2.5 ``PROTECTED_PKGS`` whitelist, setup.sh:185-198), on every family;
- what is detected on THIS machine: the package owning the running kernel, the active desktop's core packages, the
  display manager (``display-manager.service``), the login shell and the processes this run descends from (the
  current terminal emulator, its shell, sshd …), each resolved to its owning package through the package manager.

Detection is read-only and goes through the CommandRunner. ``broad_command`` names the destructive commands that must
never appear in a plan (rule 2): ``pacman -Scc``, a blanket ``pacman -Rns $(pacman -Qdtq)``, ``apt autoremove``
without a listed set, ``dconf reset -f /``.
"""

from __future__ import annotations

import getpass
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from fai_linop.core.module import Context
from fai_linop.core.paths import sys_path as _sys_path
from fai_linop.fonts.manager import distribution

ROOT = "debloat.root"  # ctx.facts: system root ("/"; tests point it into tmp_path)
PROCESSES = "debloat.processes"  # ctx.facts: executables this run descends from (default: walk /proc)
LOGIN_SHELL = "debloat.login_shell"  # ctx.facts: the login shell path (default: getent passwd)
CACHE = "debloat.protected"  # ctx.facts: the ProtectedSet of this run (built once)
sys_path = partial(_sys_path, root_key=ROOT)  # sys_path(ctx, "/etc/…")

# ------------------------------------------------------------------ static table
COMMON: dict[str, tuple[str, ...]] = {
    "base system / essential service": ("systemd", "dbus", "dbus-broker", "polkit", "sudo", "coreutils",
                                        "util-linux", "bash"),
    "shell": ("bash", "zsh", "fish", "dash"),
    "terminal": ("kitty", "alacritty", "terminator", "gnome-terminal", "konsole", "xfce4-terminal", "gnome-console"),
    "network stack": ("curl", "wget", "iproute2", "iputils"),
    "rescue editor": ("vim", "nano", "neovim"),
    "bootloader": ("efibootmgr", "os-prober"),
    "firmware updates": ("fwupd",),
    # protected whatever session runs linop (D37; v4.5.0, V11): removing one leaves the whole desktop to a later
    # orphan cleanup. Single packages of a desktop (nautilus …) are protected only while it is active (DESKTOP).
    "desktop metapackage": ("gnome", "gnome-core", "plasma-meta", "kde-applications-meta", "kde-plasma-desktop",
                            "kde-standard", "kde-full", "xfce4"),
}
FAMILY: dict[str, dict[str, tuple[str, ...]]] = {
    "arch": {
        "kernel": ("linux", "linux-lts", "linux-zen", "linux-hardened", "linux-firmware", "mkinitcpio", "dracut"),
        "CPU microcode": ("intel-ucode", "amd-ucode"),
        "package manager": ("pacman", "pacman-mirrorlist", "archlinux-keyring", "yay", "paru"),
        "network stack": ("networkmanager", "network-manager-applet", "wpa_supplicant", "iwd", "openssh"),
        "system library": ("glibc", "gcc-libs", "systemd-libs", "openssl", "zlib", "ncurses", "readline", "pam",
                           "libxcrypt"),
        "bootloader": ("grub", "refind", "limine", "systemd-boot-pacman-hook"),
        "base system / essential service": ("base", "base-devel", "filesystem", "shadow", "bluez", "bluez-utils"),
    },
    "debian": {
        "kernel": ("linux-image-amd64", "linux-image-generic", "linux-generic", "firmware-linux", "linux-firmware",
                   "initramfs-tools", "dracut"),
        "CPU microcode": ("intel-microcode", "amd64-microcode"),
        "package manager": ("apt", "dpkg", "debian-archive-keyring", "ubuntu-keyring"),
        "network stack": ("network-manager", "wpasupplicant", "iwd", "openssh-server", "openssh-client", "netplan.io"),
        "system library": ("libc6", "libc-bin", "libgcc-s1", "libstdc++6", "libsystemd0", "libssl3", "libssl3t64",
                           "zlib1g", "libpam0g", "libpam-modules", "libpam-runtime", "libncursesw6", "libtinfo6",
                           "libcrypt1", "libudev1"),
        "bootloader": ("grub-efi-amd64", "grub-efi-amd64-signed", "grub-pc", "grub-common", "grub2-common",
                       "shim-signed", "systemd-boot"),
        "base system / essential service": ("base-files", "systemd-sysv", "login", "passwd", "ubuntu-minimal",
                                            "ubuntu-standard", "bluez"),
        # the Ubuntu flavours; the names every distribution shares are in COMMON (owner 2026-11-30)
        "desktop metapackage": ("ubuntu-desktop", "ubuntu-desktop-minimal", "ubuntu-session", "kubuntu-desktop",
                                "xubuntu-desktop", "ubuntu-mate-desktop", "lubuntu-desktop", "task-desktop"),
        "GPU driver": ("ubuntu-drivers-common", "dkms", "mokutil"),
    },
    "fedora": {
        "kernel": ("kernel", "kernel-core", "kernel-modules", "linux-firmware", "dracut"),
        "CPU microcode": ("microcode_ctl", "amd-ucode-firmware"),
        "package manager": ("dnf", "dnf5", "rpm", "fedora-gpg-keys", "fedora-repos"),
        "network stack": ("NetworkManager", "wpa_supplicant", "iwd", "openssh-server", "openssh-clients"),
        "system library": ("glibc", "glibc-common", "libgcc", "libstdc++", "systemd-libs", "openssl-libs", "zlib",
                           "zlib-ng-compat", "pam", "ncurses-libs", "libxcrypt"),
        "bootloader": ("grub2-efi-x64", "grub2-pc", "grub2-common", "grub2-tools", "shim-x64", "systemd-boot"),
        "base system / essential service": ("filesystem", "setup", "shadow-utils", "fedora-release-common", "bluez"),
    },
}
PREFIXES: tuple[tuple[str, str], ...] = (
    ("linux-image-", "kernel"), ("linux-modules-", "kernel"), ("kernel-core", "kernel"),
    ("kernel-modules", "kernel"), ("grub", "bootloader"), ("shim-", "bootloader"),
    # GPU driver stack + the headers DKMS builds against: never cleaned up as "orphans" (owner 2026-11-30)
    ("nvidia-", "GPU driver"), ("libnvidia-", "GPU driver"), ("lib32-nvidia-", "GPU driver"),
    ("xserver-xorg-video-nvidia", "GPU driver"), ("linux-objects-nvidia-", "GPU driver"),
    ("linux-signatures-nvidia-", "GPU driver"), ("akmod-nvidia", "GPU driver"), ("kmod-nvidia", "GPU driver"),
    ("xorg-x11-drv-nvidia", "GPU driver"), ("linux-headers-", "kernel headers (DKMS drivers)"),
    ("kernel-devel", "kernel headers (DKMS drivers)"), ("task-", "desktop metapackage"),
)
# D19: the v2.5 whitelist (legacy/v2.5/setup.sh:185-198), kept on every family
V25_PROTECTED: tuple[str, ...] = (
    "base", "base-devel", "linux", "linux-firmware", "sudo", "pacman", "yay", "systemd", "systemd-libs", "glibc",
    "networkmanager", "network-manager-applet", "wpa_supplicant", "wget", "curl", "git", "openssh",
    "vim", "nano", "neovim", "bluez", "bluez-utils",
    "kitty", "alacritty", "terminator", "gnome-terminal", "konsole", "xfce4-terminal",
    "bash", "zsh", "fish",
)
# core packages of each desktop (Session.desktop keys): protected while that desktop is the active one
DESKTOP: dict[str, tuple[str, ...]] = {
    "gnome": ("gnome-shell", "gnome-session", "gnome-session-bin", "gnome-session-common", "mutter",
              "gnome-settings-daemon", "gnome-control-center", "gdm", "gdm3", "nautilus", "gnome-core",
              "gnome", "gnome-desktop", "ubuntu-desktop", "ubuntu-desktop-minimal", "ubuntu-session",
              "xdg-desktop-portal-gnome", "gnome-keyring"),
    "kde": ("plasma-desktop", "plasma-workspace", "plasma-meta", "kwin", "kwin-x11", "kwin-wayland", "sddm",
            "kde-plasma-desktop", "kde-standard", "systemsettings", "dolphin"),
    "xfce": ("xfce4", "xfce4-session", "xfwm4", "xfdesktop", "xfdesktop4", "xfce4-panel", "xfce4-settings", "thunar",
             "lightdm"),
    "hyprland": ("hyprland", "xdg-desktop-portal-hyprland", "hyprlock", "hypridle"),
}
OWNER_QUERY: dict[str, tuple[str, ...]] = {
    "arch": ("pacman", "-Qqo"),
    "debian": ("dpkg-query", "-S"),
    "fedora": ("rpm", "-qf", "--qf", "%{NAME}\\n"),
}


def bare_name(name: str) -> str:
    """``libc6:amd64`` -> ``libc6`` (Debian multiarch suffix)."""
    return name.split(":", 1)[0].strip()


@dataclass
class ProtectedSet:
    names: dict[str, str] = field(default_factory=dict)  # package -> reason
    prefixes: tuple[tuple[str, str], ...] = PREFIXES
    detected: list[str] = field(default_factory=list)  # one line per detected item (shown in the plan notes)

    def add(self, names: Iterable[str], reason: str) -> None:
        for name in names:
            name = bare_name(name)
            if name:
                self.names.setdefault(name, reason)

    def why(self, name: str) -> str | None:
        name = bare_name(name)
        if name in self.names:
            return self.names[name]
        return next((reason for prefix, reason in self.prefixes if name.startswith(prefix)), None)

    def split(self, names: Sequence[str]) -> tuple[list[str], dict[str, str]]:
        """(allowed, refused {name: reason})."""
        allowed: list[str] = []
        refused: dict[str, str] = {}
        for name in dict.fromkeys(names):
            reason = self.why(name)
            if reason:
                refused[name] = reason
            else:
                allowed.append(name)
        return allowed, refused


# ------------------------------------------------------------------ detection
def family_of(ctx: Context) -> str:
    return str(getattr(distribution(ctx), "family", "") or "")


def parse_owner(fam: str, text: str) -> list[str]:
    names: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if fam == "debian":
            if line.startswith("diversion") or ": " not in line:
                continue
            names += [bare_name(n) for n in line.split(": ", 1)[0].split(",")]
        elif " " not in line:  # pacman -Qqo / rpm -qf print bare names; errors contain spaces
            names.append(line)
    return [n for n in names if n]


def owners(ctx: Context, paths: Iterable[str]) -> list[str]:
    """Packages owning these system paths (read-only query of the package manager); unknown family -> []."""
    fam = family_of(ctx)
    query = OWNER_QUERY.get(fam)
    found: list[str] = []
    if query is None:
        return found
    for path in dict.fromkeys(p for p in paths if p):
        res = ctx.runner.run([*query, path], mutating=False)
        if res.ok:
            found += parse_owner(fam, res.stdout)
    return list(dict.fromkeys(found))


def running_kernel(ctx: Context) -> str:
    hardware = getattr(ctx.facts.get("system"), "hardware", None)
    release = str(getattr(hardware, "kernel", "") or "")
    if not release:
        res = ctx.runner.run(["uname", "-r"], mutating=False)
        release = res.stdout.strip() if res.ok else ""
    return release


def active_desktop(ctx: Context) -> str:
    session = getattr(ctx.facts.get("system"), "session", None)
    return str(getattr(session, "desktop", "") or "")


def display_manager_unit(ctx: Context) -> str:
    """Target of ``display-manager.service`` (e.g. ``/usr/lib/systemd/system/gdm.service``); "" when none."""
    link = sys_path(ctx, "/etc/systemd/system/display-manager.service")
    if not link.is_symlink():
        return ""
    target = os.readlink(link)
    return target if target.startswith("/") else str(Path("/etc/systemd/system") / target)


def login_shell(ctx: Context) -> str:
    given = ctx.facts.get(LOGIN_SHELL)
    if given is not None:
        return str(given)
    res = ctx.runner.run(["getent", "passwd", getpass.getuser()], mutating=False)
    entry = res.stdout.strip().splitlines()[0] if res.ok and res.stdout.strip() else ""
    return entry.split(":")[-1] if entry.count(":") >= 6 else os.environ.get("SHELL", "")


def session_programs(ctx: Context) -> list[str]:
    """Executables of the processes this run descends from (terminal emulator, shells, sshd …), nearest first."""
    given = ctx.facts.get(PROCESSES)
    if given is not None:
        return [str(p) for p in given]
    found: list[str] = []
    pid = os.getppid()
    proc = Path("/proc")
    for _ in range(16):
        if pid <= 1:
            break
        try:
            exe = os.readlink(proc / str(pid) / "exe")
            stat = (proc / str(pid) / "stat").read_text(encoding="utf-8")
            pid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
        found.append(exe)
    return found


def protected_set(ctx: Context) -> ProtectedSet:
    """The protected packages of this machine (built once per run; read-only)."""
    cached = ctx.facts.get(CACHE)
    if isinstance(cached, ProtectedSet):
        return cached
    fam = family_of(ctx)
    pset = ProtectedSet()
    for reason, names in COMMON.items():
        pset.add(names, reason)
    for reason, names in FAMILY.get(fam, {}).items():
        pset.add(names, reason)
    pset.add(V25_PROTECTED, "D19 protected list (v2.5)")

    release = running_kernel(ctx)
    if release:
        candidates = [f"/usr/lib/modules/{release}/vmlinuz", f"/lib/modules/{release}/vmlinuz",
                      f"/boot/vmlinuz-{release}"]
        kernel = owners(ctx, candidates)
        pset.add(kernel, f"running kernel ({release})")
        pset.detected.append(f"running kernel {release}: {', '.join(kernel) or 'owner not found (static list applies)'}")
    desktop = active_desktop(ctx)
    if desktop in DESKTOP:
        pset.add(DESKTOP[desktop], f"active desktop ({desktop})")
        pset.detected.append(f"active desktop: {desktop}")
    unit = display_manager_unit(ctx)
    if unit:
        dm = owners(ctx, [unit])
        pset.add(dm + [Path(unit).stem], "display manager")
        pset.detected.append(f"display manager: {Path(unit).stem} ({', '.join(dm) or 'owner not found'})")
    shell = login_shell(ctx)
    if shell:
        own = owners(ctx, [shell])
        pset.add(own, "login shell")
        pset.detected.append(f"login shell: {shell} ({', '.join(own) or 'owner not found'})")
    programs = session_programs(ctx)
    if programs:
        own = owners(ctx, programs)
        pset.add(own, "current terminal / session process")
        if own:
            pset.detected.append(f"current session (terminal, shells): {', '.join(own)}")
    ctx.facts[CACHE] = pset
    return pset


# ------------------------------------------------------------------ broad commands (rule 2)
def broad_command(argv: Sequence[Any]) -> str | None:
    """Why ``argv`` is a broad destructive command FAI_LinOP never runs; None when it is not one."""
    args = [str(a) for a in argv]
    text = " ".join(args)
    if "$(" in text or "`" in text:
        return "command substitution (an unlisted set)"
    if "pacman" in args and any(a.startswith("-S") and "cc" in a for a in args):
        return "pacman -Scc removes every downgrade path"
    if "pacman" in args and any(a.startswith("-Q") and "dt" in a for a in args) and any(a.startswith("-R") for a in args):
        return "blanket orphan removal (pacman -Rns $(pacman -Qdtq))"
    if ("apt-get" in args or "apt" in args) and "autoremove" in args and "-s" not in args:
        return "apt autoremove without a listed set"
    if "dconf" in args and "reset" in args and "/" in args:
        return "dconf reset -f / wipes every desktop setting"
    if "rm" in args and any(a in ("/", "/*", "~", "/home", "/etc", "/usr") for a in args):
        return "rm on a system root path"
    return None
