"""Services after install (APP-015): libvirtd for Virtual Machine Manager, anydesk.service for a native AnyDesk.

v2.5 only printed ``systemctl enable --now …`` hints; v4 enables the unit through the CommandRunner (sudo per
command, D15) when the app is installed NATIVELY (a Flatpak ships no system service). The plan checks
``systemctl is-enabled`` first (read-only, also in dry run): an enabled unit is left alone (idempotent).
The journal records each unit FAI_LinOP enabled; rollback disables exactly those, nothing else.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Any

from fai_linop.apps.catalog import App
from fai_linop.core.module import Action, Context, ModuleResult
from fai_linop.core.runner import CommandRunner
from fai_linop.core.state import COMPLETED, FAILED
from fai_linop.package.mapping import Resolution

NATIVE = ("repo", "aur", "ppa", "copr")


@dataclass
class ServiceAction(Action):
    unit: str = ""
    packages: tuple[str, ...] = ()  # native names that must be installed before the unit is enabled


def is_enabled(runner: CommandRunner, unit: str) -> bool:
    res = runner.run(["systemctl", "is-enabled", unit], mutating=False)
    return res.ok and res.stdout.strip() == "enabled"


def plan_services(runner: CommandRunner, apps: Iterable[tuple[App, list[Resolution]]], *,
                  will_install: Collection[str], installed: Collection[str]) -> tuple[list[ServiceAction], list[str]]:
    """Service Actions for the selected apps that declare ``services``.

    ``apps``: (app, resolutions of its packages on this distro). ``will_install`` / ``installed``: native names the
    plan installs / that are already installed. An app whose packages are not all native and present-or-planned
    gets a note instead of an Action.
    """
    actions: list[ServiceAction] = []
    notes: list[str] = []
    for app, resolutions in apps:
        if not app.services:
            continue
        names = tuple(r.name for r in resolutions)
        native = all(r.method in NATIVE for r in resolutions)
        coming = all(n in will_install or n in installed for n in names)
        for unit in app.services:
            if not native:
                notes.append(f"{unit}: {app.name} is not installed natively here (no system service to enable)")
                continue
            if not coming:
                notes.append(f"{unit}: {app.name} is not part of this install — service not enabled")
                continue
            if runner.which("systemctl") is None:
                notes.append(f"{unit}: systemd not found — enable it by hand after {app.name} is installed")
                continue
            if is_enabled(runner, unit):
                notes.append(f"{unit}: already enabled")
                continue
            actions.append(ServiceAction(
                id=f"service:{unit}",
                description=f"Enable and start {unit} ({app.name})",
                kind="service",
                reversible=True,  # rollback disables it again
                argv=("systemctl", "enable", "--now", unit),
                sudo=True,
                details=[f"after installing {' '.join(names)}"],
                unit=unit,
                packages=names,
            ))
    return actions, notes


def run_service(ctx: Context, module_id: str, action: ServiceAction, failed_packages: Collection[str]) -> bool | None:
    """Enable one unit; None = skipped because a package it needs failed to install."""
    if any(n in failed_packages for n in action.packages):
        ctx.journal.record(module_id, action.id, "skipped", kind="service", phase="apply", unit=action.unit,
                           message="a package it needs was not installed")
        return None
    ctx.journal.record(module_id, action.id, "started", kind="service", phase="apply", unit=action.unit,
                       reversible=True)
    res = ctx.runner.run(action.argv, sudo=True)
    ctx.journal.record(module_id, action.id, COMPLETED if res.ok else FAILED, kind="service", phase="apply",
                       unit=action.unit, rc=res.returncode, dry_run=ctx.dry_run or None)
    return res.ok


def rollback_services(ctx: Context, module_id: str, entries: Iterable[dict[str, Any]], result: ModuleResult) -> None:
    """Disable every unit this module enabled (newest first); dry-run entries and other modules are ignored."""
    seen: set[str] = set()
    for entry in reversed(list(entries)):
        unit = str(entry.get("unit", ""))
        if (entry.get("kind") != "service" or entry.get("module") != module_id or entry.get("status") != COMPLETED
                or entry.get("dry_run") or not unit or unit in seen):
            continue
        seen.add(unit)
        res = ctx.runner.run(["systemctl", "disable", "--now", unit], sudo=True)
        (result.done if res.ok else result.failed).append(f"disable:{unit}")
