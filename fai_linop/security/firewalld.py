"""firewalld provider (SEC-003): Fedora.

"Default deny incoming" = the ``public`` zone as the default zone (it rejects incoming traffic except SSH and
DHCPv6; Fedora Workstation ships ``FedoraWorkstation``, which opens ports 1025-65535). Order: allow SSH in the
permanent config (offline when firewalld is not running yet) → default zone → enable + start firewalld. Every step
undoes with the previous value it read.
"""

from __future__ import annotations

from fai_linop.core.runner import CommandRunner
from fai_linop.security.base import Step, is_active, is_enabled
from fai_linop.security.firewall import Firewall, FirewallState

ZONE = "public"


class Firewalld(Firewall):
    name = "firewalld"
    package = "firewalld"
    unit = "firewalld"
    families = ("fedora",)

    def _cmd(self, active: bool) -> str:
        return "firewall-cmd" if active else "firewall-offline-cmd"

    def state(self) -> FirewallState:
        if self.runner.which("firewall-cmd") is None:
            return FirewallState()
        active = is_active(self.runner, self.unit)
        cmd = self._cmd(active)
        state = FirewallState(installed=True, active=active, enabled=is_enabled(self.runner, self.unit))
        zone = self.runner.run([cmd, "--get-default-zone"], sudo=True, mutating=False)
        state.zone = zone.stdout.strip() if zone.ok else ""
        query = [cmd, "--permanent", "--query-service=ssh"] if active else [cmd, "--query-service=ssh"]
        state.ssh_allowed = self.runner.run(query, sudo=True, mutating=False).ok
        state.incoming = "deny" if state.zone == ZONE else (state.zone or "unknown")
        state.outgoing = "allow"
        return state

    def steps(self, state: FirewallState, *, allow_ssh: bool) -> list[Step]:
        steps: list[Step] = []
        cmd = self._cmd(state.active)
        if allow_ssh and not state.ssh_allowed:
            if state.active:
                steps.append(Step("firewalld.allow-ssh", "Allow SSH in firewalld (permanent and now) — sshd is active",
                                  argv=("firewall-cmd", "--permanent", "--add-service=ssh"), sudo=True,
                                  undo=(("firewall-cmd", "--permanent", "--remove-service=ssh"),)))
                steps.append(Step("firewalld.reload", "Reload firewalld so the SSH rule is active now",
                                  argv=("firewall-cmd", "--reload"), sudo=True, undo=(("firewall-cmd", "--reload"),)))
            else:
                steps.append(Step("firewalld.allow-ssh", "Allow SSH in firewalld before it starts — sshd is active",
                                  argv=("firewall-offline-cmd", "--add-service=ssh"), sudo=True,
                                  undo=(("firewall-offline-cmd", "--remove-service=ssh"),)))
        if state.installed and state.zone and state.zone != ZONE:
            steps.append(Step("firewalld.zone", f"firewalld: default zone '{ZONE}' (deny incoming except SSH, DHCPv6)",
                              argv=(cmd, f"--set-default-zone={ZONE}"), sudo=True,
                              undo=(("firewall-offline-cmd", f"--set-default-zone={state.zone}"),) if not state.active
                              else (("firewall-cmd", f"--set-default-zone={state.zone}"),),
                              details=[f"was: {state.zone}"]))
        if not state.active or not state.enabled:
            # it keeps running after rollback when it was running before (only the boot start is undone)
            stop = () if state.active else ("--now",)
            steps.append(Step("firewalld.service", "Enable and start firewalld",
                              argv=("systemctl", "enable", "--now", "firewalld"), sudo=True,
                              undo=(("systemctl", "disable", *stop, "firewalld"),)))
        return steps

    def summary(self, runner: CommandRunner, conf_text: str | None) -> str:
        if runner.which("firewall-cmd") is None:
            return "firewalld not installed"
        return f"firewalld {'active' if is_active(runner, self.unit) else 'inactive'}"
