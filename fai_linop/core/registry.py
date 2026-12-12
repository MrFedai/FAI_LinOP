"""Explicit module and provider registry (SYS-024, ARCHITECTURE §3.3) — the brief's "module discovery".

No import-time magic: ``default_registry()`` lists every module class with one line each. A module is
added to ``MODULES`` in the milestone that implements it; until then the menu says "not available yet".
Providers (package managers, desktops, display back-ends) declare ``supports(facts)``; the first provider
that supports the facts is selected, none means "unsupported" (never a crash, D34j).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from fai_linop.apps.install import AppsModule
from fai_linop.core.module import Facts, Module
from fai_linop.debloat.gnome import GnomeDebloatModule
from fai_linop.debloat.review import ReviewModule
from fai_linop.desktop.generic import GenericDesktopModule
from fai_linop.desktop.gnome import GnomeModule
from fai_linop.desktop.hyprland import HyprlandModule
from fai_linop.desktop.kde import KdeModule
from fai_linop.desktop.xfce import XfceModule
from fai_linop.display.monitors import MonitorsModule
from fai_linop.fonts.manager import FontsModule
from fai_linop.gaming.drivers import DriversModule
from fai_linop.gaming.gaming import SetupModule
from fai_linop.optimize.cleanup import CleanupModule
from fai_linop.package.drivers import MissingDriversModule
from fai_linop.package.system import BaseSystemModule
from fai_linop.optimize.snapshot import SnapshotModule
from fai_linop.optimize.steps import StepsModule
from fai_linop.security.blackarch import BlackArchModule
from fai_linop.security.firewall import FirewallModule
from fai_linop.security.hardened import HardenedModule
from fai_linop.security.hardening import HardeningModule
from fai_linop.security.scan import ScanModule
from fai_linop.security.ssh import SshModule
from fai_linop.security.tools import ToolsModule
from fai_linop.terminal import GnomeTerminalModule
from fai_linop.terminal.alacritty import AlacrittyModule
from fai_linop.terminal.bash import BashModule
from fai_linop.terminal.fish import FishModule
from fai_linop.terminal.kitty import KittyModule
from fai_linop.terminal.starship import StarshipModule
from fai_linop.terminal.terminator import TerminatorModule
from fai_linop.terminal.zsh import ZshModule


class Registry:
    """``deferred`` (D38 e): module id -> reason. A deferred module stays registered (``get`` finds it, so
    ``linop rollback`` of an older run still works) but ``modules()`` / ``for_menu()`` leave it out: it is in no
    flow, menu, ``plan`` / ``apply`` or ``-m list``, and ``linop -m <name>`` only prints the reason."""

    def __init__(self, modules: Iterable[type[Module]] = (), deferred: Mapping[str, str] | None = None) -> None:
        self._modules: dict[str, Module] = {}
        self._providers: dict[str, list[Any]] = {}
        self._deferred: dict[str, str] = dict(deferred or {})
        for cls in modules:
            self.register(cls)
        unknown = sorted(set(self._deferred) - set(self._modules))
        if unknown:
            raise ValueError(f"deferred module(s) not registered: {', '.join(unknown)}")

    # ---------------------------------------------------------- modules
    def register(self, cls: type[Module]) -> Module:
        module_id = getattr(cls, "id", "")
        if not module_id or not getattr(cls, "title", ""):
            raise ValueError(f"{cls.__name__} must define id and title")
        if module_id in self._modules:
            raise ValueError(f"module '{module_id}' registered twice")
        instance = cls()
        self._modules[module_id] = instance
        return instance

    def modules(self) -> list[Module]:
        """The modules in the flow, in execution order (``order``, then id); deferred ones are left out."""
        return [m for m in self.all_modules() if m.id not in self._deferred]

    def flow(self) -> list[Module]:
        """The full run (staged ``linop``, menu full run, ``plan`` / ``apply``): ``modules()`` without the ones that
        run only from their menu entry or ``-m`` (``Module.in_flow`` False, e.g. fonts.manager since K-2)."""
        return [m for m in self.modules() if m.in_flow]

    def all_modules(self) -> list[Module]:
        """Every registered module, deferred ones included (feature claims, profile keys, rollback)."""
        return sorted(self._modules.values(), key=lambda m: (m.order, m.id))

    def deferred(self) -> list[tuple[Module, str]]:
        """(module, reason) for every deferred module, in execution order."""
        return [(m, self._deferred[m.id]) for m in self.all_modules() if m.id in self._deferred]

    def deferred_reason(self, module_id: str) -> str | None:
        return self._deferred.get(module_id)

    def get(self, module_id: str) -> Module | None:
        """Any registered module, deferred ones included (``linop rollback`` of an older run)."""
        return self._modules.get(module_id)

    def for_menu(self, key: str) -> list[Module]:
        return [m for m in self.modules() if m.menu == key]

    def deferred_for_menu(self, key: str) -> list[tuple[Module, str]]:
        return [(m, reason) for m, reason in self.deferred() if m.menu == key]

    def __len__(self) -> int:
        """Number of modules in the flow (deferred ones do not count)."""
        return len(self.modules())

    # -------------------------------------------------------- providers
    def register_provider(self, kind: str, provider: Any) -> None:
        self._providers.setdefault(kind, []).append(provider)

    def providers(self, kind: str) -> list[Any]:
        return list(self._providers.get(kind, []))

    def select_provider(self, kind: str, facts: Facts) -> Any | None:
        for provider in self._providers.get(kind, []):
            if provider.supports(facts):
                return provider
        return None


# One line per module, added by the milestone that implements it (M2+). M1 ships the core only.
MODULES: tuple[type[Module], ...] = (
    BaseSystemModule,  # system.base (owner 2026-11-29: v2.5's first step, SYS-042/043/044)
    MissingDriversModule,  # v4.1.0 1.3 hardware.drivers (D38 b, SYS-052)
    FontsModule,  # M5 fonts.manager
    TerminatorModule,  # M5 terminal.terminator
    KittyModule,  # M5 terminal.kitty
    AlacrittyModule,  # M5 terminal.alacritty
    GnomeTerminalModule,  # M5 terminal.gnome_terminal
    StarshipModule,  # M5 terminal.starship
    ZshModule,  # M5 terminal.zsh
    FishModule,  # M5 terminal.fish
    BashModule,  # M5 terminal.bash
    GnomeModule,  # M6a desktop.gnome
    HyprlandModule,  # M6a desktop.hyprland
    MonitorsModule,  # M6a display.monitors
    KdeModule,  # M6b desktop.kde
    XfceModule,  # M6b desktop.xfce
    GenericDesktopModule,  # M6b desktop.generic
    AppsModule,  # M7 apps.install
    BlackArchModule,  # M8a security.blackarch
    ToolsModule,  # M8a security.tools
    FirewallModule,  # M8a security.firewall
    HardeningModule,  # M8a security.hardening
    SshModule,  # M8a security.ssh
    HardenedModule,  # M8a security.hardened
    ScanModule,  # M8a security.scan
    DriversModule,  # M8b gaming.drivers
    SetupModule,  # M8b gaming.setup
    ReviewModule,  # M9 debloat.review
    GnomeDebloatModule,  # M9 debloat.gnome
    StepsModule,  # M9 optimize.steps
    CleanupModule,  # M9 optimize.cleanup
    SnapshotModule,  # v4.2.0 K-1 optimize.snapshot (last: the snapshot of the finished system)
)


# D38 e (owner 2026-12-08 / 2026-12-11): out of the flow, code and tests kept, profile answers read and ignored,
# never deleted. One place: no module carries its own "deferred" if. Reasons are printed after "deferred (D38): ".
_RISKY = "could break the system, so it is out of the flow; configure it manually"
DEFERRED: dict[str, str] = {
    "desktop.hyprland": "Hyprland is out of the flow; configs/hypr stays byte-identical in the repository (D8)",
    "display.monitors": "monitors are set in GNOME Settings; detection and the report stay (linop check)",
    "security.firewall": f"the firewall {_RISKY}",
    "security.hardening": f"sysctl / Firejail hardening {_RISKY}",
    "security.ssh": f"SSH hardening {_RISKY}",
    "security.hardened": f"Hardened Mode (OpenSnitch, USBGuard) {_RISKY}",
    "security.scan": f"the security scans {_RISKY}",
    "gaming.drivers": ("FAI_LinOP does not install, change or remove drivers (NVIDIA modeset included); "
                       "missing drivers: hardware.drivers (no driver bound / firmware failed, D38 b)"),
    "gaming.setup": "gaming is deferred for now; the code is kept",
    # D38 h (owner 2026-12-11, v4.1.1): every tool is an app of the Cybersecurity category (data/apps.toml)
    "security.tools": "security tools are picked in the application list (Cybersecurity)",
}


def default_registry() -> Registry:
    return Registry(MODULES, DEFERRED)
