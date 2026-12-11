"""Firewall module ``security.firewall`` (SEC-003, D23 opt-in).

Provider per distro family (one axis): ufw on Arch / Debian / Ubuntu (``security/ufw.py``), firewalld on Fedora
(``security/firewalld.py``). Never lock out an active SSH session: when sshd is active, SSH is allowed BEFORE the
firewall is enabled (v2.5 enabled ufw without it). The package is installed through the mapping table when missing.
Rollback runs each step's recorded undo command (rule deleted, defaults back, firewall disabled again).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from fai_linop.core.module import Check, Context, Plan, Problem
from fai_linop.core.runner import CommandRunner
from fai_linop.security.base import SecurityModule, Step, family, first_active, install_plan, resolvable, sys_path

SSH_UNITS = ("sshd", "ssh", "ssh.socket", "sshd.socket")  # Arch / Fedora: sshd.service; Debian / Ubuntu: ssh.service,
# Ubuntu 24.04+: socket-activated ssh.socket (idle ssh.service) — owner 2026-11-30, no lock-out over SSH


@dataclass
class FirewallState:
    installed: bool = False
    active: bool = False
    enabled: bool = False  # systemd unit enabled at boot
    ssh_allowed: bool = False
    incoming: str = ""  # default policy ("" = unknown)
    outgoing: str = ""
    zone: str = ""  # firewalld default zone
    unreadable: bool = False  # installed, but neither the sudo status nor the config files gave the policy


class Firewall(ABC):
    name: ClassVar[str]
    package: ClassVar[str]  # logical id of data/packages.toml
    unit: ClassVar[str]
    families: ClassVar[tuple[str, ...]]

    def __init__(self, runner: CommandRunner, root: Path | None = None) -> None:
        self.runner = runner
        self.root = root or Path("/")  # system root (tests point it into tmp_path)

    @abstractmethod
    def state(self) -> FirewallState: ...

    @abstractmethod
    def steps(self, state: FirewallState, *, allow_ssh: bool) -> list[Step]: ...

    @abstractmethod
    def summary(self, runner: CommandRunner, conf_text: str | None) -> str: ...


def providers() -> tuple[type[Firewall], ...]:
    """Explicit registration (imported here: the providers subclass ``Firewall`` from this module)."""
    from fai_linop.security.firewalld import Firewalld
    from fai_linop.security.ufw import Ufw

    return (Ufw, Firewalld)


def select_firewall(fam: str | None, runner: CommandRunner, root: Path | None = None) -> Firewall | None:
    return next((cls(runner, root) for cls in providers() if fam in cls.families), None)


class FirewallModule(SecurityModule):
    id = "security.firewall"
    title = "Firewall"
    ask = "Turn on the firewall"
    summary = "ufw or firewalld: incoming connections blocked, outgoing allowed"
    order = 610
    features = ("SEC-003",)

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        if select_firewall(family(ctx), ctx.runner) is None:
            return [Problem("unknown distribution family: no firewall provider (ufw / firewalld)")]
        return []

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        fw = select_firewall(family(ctx), ctx.runner, sys_path(ctx, "/"))
        assert fw is not None  # validate() blocked it otherwise
        plan = Plan(self.id)
        state = fw.state()
        if not state.installed:
            ok, reason = resolvable(ctx, fw.package)
            if not ok:
                plan.notes.append(f"{fw.name} is not available here ({reason}): firewall not configured")
                return plan
            sub = install_plan(ctx, self.id, [fw.package])
            plan.actions += sub.actions
            plan.notes += sub.notes
        ssh = first_active(ctx.runner, SSH_UNITS)
        if ssh:
            plan.notes.append(f"{ssh} is active: SSH is allowed before {fw.name} is enabled (no lock-out)")
        plan.actions += fw.steps(state, allow_ssh=ssh is not None)
        if plan.actions:
            plan.notes.append(f"{fw.name}: deny incoming, allow outgoing (rollback disables what this run enabled)")
        ctx.facts[f"{self.id}.ssh"] = ssh
        return plan

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run or not plan.actions:
            return []
        fw = select_firewall(family(ctx), ctx.runner, sys_path(ctx, "/"))
        if fw is None:
            return []
        state = fw.state()
        checks = [Check(f"{fw.name}:active", state.active), Check(f"{fw.name}:incoming", state.incoming == "deny",
                                                                    state.incoming)]
        if ctx.facts.get(f"{self.id}.ssh"):
            checks.append(Check(f"{fw.name}:ssh-allowed", state.ssh_allowed))
        return checks
