"""ufw provider (SEC-003): Arch, Debian, Ubuntu.

Order of the steps: allow SSH (when sshd is active) → default deny incoming / allow outgoing → ``ufw --force enable``
→ enable the systemd unit (Arch does not start ufw at boot without it). Only what differs from the current state is
planned (idempotent); each step carries the command that undoes it, with the previous defaults read from
``ufw status verbose``.
"""

from __future__ import annotations

import re

from fai_linop.core.runner import CommandRunner
from fai_linop.security.base import Step, is_active, is_enabled
from fai_linop.security.firewall import Firewall, FirewallState

_DEFAULT = re.compile(r"^Default:\s*(\w+)\s*\(incoming\),\s*(\w+)\s*\(outgoing\)", re.MULTILINE)
_SSH_RULE = re.compile(r"^(?:22(?:/tcp)?|OpenSSH|ssh)\s+(?:ALLOW|LIMIT)\b", re.MULTILINE | re.IGNORECASE)


def parse_status(text: str) -> FirewallState:
    """``ufw status verbose`` → active / defaults / SSH rule (English output, LC_ALL=C)."""
    state = FirewallState(installed=True, active=re.search(r"^Status:\s*active", text, re.MULTILINE) is not None)
    m = _DEFAULT.search(text)
    if m:
        state.incoming, state.outgoing = m.group(1), m.group(2)
    state.ssh_allowed = _SSH_RULE.search(text) is not None
    return state


class Ufw(Firewall):
    name = "ufw"
    package = "ufw"
    unit = "ufw"
    families = ("arch", "debian")

    def state(self) -> FirewallState:
        if self.runner.which("ufw") is None:
            return FirewallState()
        res = self.runner.run(["env", "LC_ALL=C", "ufw", "status", "verbose"], sudo=True, mutating=False)
        state = parse_status(res.stdout) if res.ok else FirewallState(installed=True)
        state.enabled = is_enabled(self.runner, self.unit)
        return state

    def steps(self, state: FirewallState, *, allow_ssh: bool) -> list[Step]:
        steps: list[Step] = []
        if allow_ssh and not state.ssh_allowed:
            steps.append(Step("ufw.allow-ssh", "Allow SSH (22/tcp) before enabling ufw — sshd is active (no lock-out)",
                              argv=("ufw", "allow", "ssh"), sudo=True, undo=(("ufw", "delete", "allow", "ssh"),)))
        if state.incoming != "deny":
            undo = (("ufw", "default", state.incoming, "incoming"),) if state.incoming else ()
            steps.append(Step("ufw.default-incoming", "ufw: deny incoming connections by default",
                              argv=("ufw", "default", "deny", "incoming"), sudo=True, undo=undo,
                              details=[f"was: {state.incoming or 'unknown (not installed yet)'}"]))
        if state.outgoing != "allow":
            undo = (("ufw", "default", state.outgoing, "outgoing"),) if state.outgoing else ()
            steps.append(Step("ufw.default-outgoing", "ufw: allow outgoing connections by default",
                              argv=("ufw", "default", "allow", "outgoing"), sudo=True, undo=undo,
                              details=[f"was: {state.outgoing or 'unknown (not installed yet)'}"]))
        if not state.active:
            steps.append(Step("ufw.enable", "Enable ufw (rules active now and at boot)",
                              argv=("ufw", "--force", "enable"), sudo=True, undo=(("ufw", "--force", "disable"),)))
        if not state.enabled:
            stop = () if state.active else ("--now",)  # was running before: rollback only undoes the boot start
            steps.append(Step("ufw.service", "Enable the ufw systemd unit (start at boot)",
                              argv=("systemctl", "enable", "--now", "ufw"), sudo=True,
                              undo=(("systemctl", "disable", *stop, "ufw"),)))
        return steps

    def summary(self, runner: CommandRunner, conf_text: str | None) -> str:
        """Read-only, no sudo (``linop check``): the unit state and ``ENABLED=`` of /etc/ufw/ufw.conf."""
        if runner.which("ufw") is None:
            return "ufw not installed"
        enabled = conf_text is not None and re.search(r"^ENABLED\s*=\s*yes", conf_text, re.MULTILINE) is not None
        unit = "active" if is_active(runner, self.unit) else "inactive"
        return f"ufw {'enabled' if enabled else 'disabled'} (unit {unit})"
