"""Explicit module and provider registry (SYS-024, ARCHITECTURE §3.3) — the brief's "module discovery".

No import-time magic: ``default_registry()`` lists every module class with one line each. A module is
added to ``MODULES`` in the milestone that implements it; until then the menu says "not available yet".
Providers (package managers, desktops, display back-ends) declare ``supports(facts)``; the first provider
that supports the facts is selected, none means "unsupported" (never a crash, D34j).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Protocol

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
from fai_linop.package.system import BaseSystemModule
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


class Provider(Protocol):
    name: str

    def supports(self, facts: Facts) -> bool: ...


class Registry:
    def __init__(self, modules: Iterable[type[Module]] = ()) -> None:
        self._modules: dict[str, Module] = {}
        self._providers: dict[str, list[Any]] = {}
        for cls in modules:
            self.register(cls)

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
        """All modules in execution order (``order``, then id)."""
        return sorted(self._modules.values(), key=lambda m: (m.order, m.id))

    def get(self, module_id: str) -> Module | None:
        return self._modules.get(module_id)

    def for_menu(self, key: str) -> list[Module]:
        return [m for m in self.modules() if m.menu == key]

    def __len__(self) -> int:
        return len(self._modules)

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
)


def default_registry() -> Registry:
    return Registry(MODULES)
