"""All detection in one read-only call (the brief's SystemDetector), used by the header and `linop check`.

Each part is guarded: an unexpected error in one detector becomes a problem line in the report and the
others still run (an unknown system never crashes the program, D34j).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

from fai_linop.core.runner import CommandRunner
from fai_linop.detect import ROOT
from fai_linop.detect.distro import Distribution, PackageManager, detect_distribution, detect_package_manager
from fai_linop.detect.gpu import GPUs, detect_gpus
from fai_linop.detect.hardware import Hardware, detect_hardware
from fai_linop.detect.monitor import Monitor, detect_monitors
from fai_linop.detect.session import Session, detect_session
from fai_linop.detect.virt import Virtualisation, detect_virtualisation

T = TypeVar("T")


@dataclass(frozen=True)
class SystemInfo:
    distribution: Distribution
    package_manager: PackageManager
    session: Session
    hardware: Hardware
    gpus: GPUs
    monitors: tuple[Monitor, ...]
    virtualisation: Virtualisation
    problems: tuple[str, ...] = field(default=())

    @property
    def support(self) -> str:
        """Overall level: supported | experimental | unknown (the distribution tier, lowered when the
        family's package manager is missing)."""
        tier = self.distribution.tier
        if tier == "supported" and not self.package_manager.consistent:
            return "experimental"
        return tier


def _guard(problems: list[str], what: str, fn: Callable[[], T], fallback: T) -> T:
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - detection must never crash the program (D34j)
        problems.append(f"{what} detection failed: {type(exc).__name__}: {exc}")
        return fallback


def detect_system(runner: CommandRunner, *, root: Path = ROOT, env: Mapping[str, str] | None = None,
                  machine: str | None = None) -> SystemInfo:
    env = env or {}
    problems: list[str] = []
    distribution = _guard(problems, "distribution", lambda: detect_distribution(root), Distribution())
    package_manager = _guard(problems, "package manager",
                             lambda: detect_package_manager(runner, distribution.family),
                             PackageManager(distribution.family, "", ()))
    session = _guard(problems, "session", lambda: detect_session(env), Session())
    hardware = _guard(problems, "hardware", lambda: detect_hardware(root, machine), Hardware())
    gpus = _guard(problems, "GPU", lambda: detect_gpus(runner, root), GPUs())
    monitors, notes = _guard(problems, "monitor", lambda: detect_monitors(root), ([], []))
    virt = _guard(problems, "virtualisation", lambda: detect_virtualisation(runner, root, env), Virtualisation())
    problems.extend(gpus.problems)
    problems.extend(notes)
    return SystemInfo(distribution, package_manager, session, hardware, gpus, tuple(monitors), virt,
                      tuple(problems))
