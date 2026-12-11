"""Test kit for the M8b gaming modules: a Context with a fake system root and home under tmp_path, fake GPUs (M2
dataclasses), the M3 package FakeRunner of one distro and helpers. Never the real system, never real hardware."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

from fai_linop.core.runner import FakeRunner
from fai_linop.detect.distro import Distribution
from fai_linop.detect.gpu import GPU, GPUs
from fai_linop.detect.session import Session
from fai_linop.core.paths import HOME
from fai_linop.gaming.base import ROOT, USER, approve
from fai_linop.package.mapping import FAMILY_OF, Catalog
from test_package_manager import fake as package_fake
from test_package_manager import manager as package_manager

NAME = "arcontest"
# Turing (RTX 3070), Pascal (GTX 1080), Kepler (GTX 680), AMD (RX 6800), Intel (Iris Xe)
TURING = GPU("0000:01:00.0", 0x10DE, 0x2484, "nvidia", driver="nouveau", name="NVIDIA GeForce RTX 3070")
PASCAL = GPU("0000:01:00.0", 0x10DE, 0x1B80, "nvidia", driver="nouveau", name="NVIDIA GeForce GTX 1080")
KEPLER = GPU("0000:01:00.0", 0x10DE, 0x1180, "nvidia", driver="nouveau", name="NVIDIA GeForce GTX 680")
AMD = GPU("0000:03:00.0", 0x1002, 0x73BF, "amd", driver="amdgpu", name="AMD Radeon RX 6800")
INTEL = GPU("0000:00:02.0", 0x8086, 0x9A49, "intel", driver="i915", name="Intel Iris Xe", boot_vga=True)
VENDOR_GPU = {"nvidia": TURING, "amd": AMD, "intel": INTEL}
STOCK_KERNEL = "6.12.1-arch1-1"
UBUNTU_DEVICES = ("== /sys/devices/pci0000:00/0000:01:00.0 ==\nvendor   : NVIDIA Corporation\n"
                  "driver   : nvidia-driver-570 - distro non-free\n"
                  "driver   : nvidia-driver-570-open - distro non-free recommended\n")
DEBIAN_SOURCES = "deb http://deb.debian.org/debian trixie main contrib non-free non-free-firmware\n"
MULTILIB_ON = "[options]\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n\n[multilib]\nInclude = /etc/pacman.d/mirrorlist\n"


def offered(column: str) -> set[str]:
    catalog = Catalog.load()
    return {r.name for r in catalog.resolve_all(catalog.packages, column) if r.method in ("repo", "copr", "ppa")}


def game_ctx(make_ctx, tmp_path, *, distro="arch", gpus=(TURING,), installed=(), programs=None, nvidia_module="",
             nvidia_driver="", session: Session | None = None, dry_run=False, profile="", version="",
             kernel=STOCK_KERNEL, members=None, multilib=False, sources="", rpmfusion=False, flatpaks=()):
    """``members``: None = no gamemode group, else the list of its members."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    family = FAMILY_OF[distro]
    progs = {"sudo": "/usr/bin/sudo", "flatpak": "/usr/bin/flatpak"}
    progs.update(programs or {})
    runner = package_fake(family, installed=installed, offered=offered(distro),
                          programs={k: v for k, v in progs.items() if v}, flatpaks=flatpaks)
    for kind in ("free", "nonfree"):
        runner.on(["rpm", "-q", f"rpmfusion-{kind}-release"], returncode=0 if rpmfusion else 1)
    if members is not None:
        runner.on(["getent", "group", "gamemode"], stdout=f"gamemode:x:968:{','.join(members)}\n")
    else:
        runner.on(["getent", "group", "gamemode"], returncode=2)
    runner.on(["dpkg", "--print-foreign-architectures"], stdout="")
    runner.on(["ubuntu-drivers", "devices"], stdout=UBUNTU_DEVICES)
    ctx = make_ctx(runner=runner, profile_text=profile, dry_run=dry_run)
    dist = Distribution(id=distro, family=family, version_id=version)
    ctx.facts["system"] = SimpleNamespace(distribution=dist, gpus=GPUs(tuple(gpus), nvidia_driver, nvidia_module),
                                          session=session or Session())
    pm = package_manager(family, runner, tmp_path, distro_id=distro, version=version or None)
    if multilib:
        pm.repos.pacman_conf.write_text(MULTILIB_ON)
    if sources:
        (tmp_path / "sources.list").write_text(sources)
    ctx.facts["package_manager"] = pm
    root, home = tmp_path / "root", tmp_path / "home"
    root.mkdir(exist_ok=True)
    home.mkdir(exist_ok=True)
    if kernel:
        put(root, "/proc/sys/kernel/osrelease", kernel + "\n")
    ctx.facts[ROOT] = str(root)
    ctx.facts[HOME] = str(home)
    ctx.facts[USER] = NAME
    return ctx, runner


def put(base: Path, rel: str, text: str | bytes) -> Path:
    path = base / rel.lstrip("/")
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def root_of(ctx) -> Path:
    return Path(ctx.facts[ROOT])


def home_of(ctx) -> Path:
    return Path(ctx.facts[HOME])


def yes(ctx, *keys: str) -> None:
    for key in keys:
        approve(ctx, key)


def answers(*keys: str, **extra) -> dict:
    out = {k: True for k in keys}
    out.update(extra)
    return out


def bare(argv) -> tuple[str, ...]:
    return tuple(argv[2:]) if tuple(argv[:2]) == ("sudo", "--") else tuple(argv)


def mutated(runner: FakeRunner, *, executed=True) -> list[tuple[str, ...]]:
    return [bare(c.argv) for c in runner.calls if c.mutating and c.executed == executed]


def ids(plan) -> list[str]:
    return [a.id for a in plan.actions]


def notes(plan) -> str:
    return "\n".join(plan.notes)


def tokens(plan) -> set[str]:
    """Every argv item of every plan action (package names included)."""
    return {t for a in plan.actions for t in a.argv}


def drive(picker, text: str, default=None):
    console = Console(file=io.StringIO(), width=200)
    return picker(console, io.StringIO(text), default)
