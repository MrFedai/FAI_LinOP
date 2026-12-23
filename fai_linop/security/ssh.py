"""SSH hardening module ``security.ssh`` (SEC-010, SEC-011).

v2.5 edited ``/etc/ssh/sshd_config`` with sed and restarted sshd without validation. v4 never touches
``sshd_config``: it writes the drop-in ``/etc/ssh/sshd_config.d/10-linop.conf`` (sorted before distro drop-ins such
as ``50-cloud-init.conf``, and sshd keeps the first value it reads), validates with ``sshd -t`` BEFORE any reload —
a rejected drop-in is reverted at once and sshd is not reloaded — and reloads only an active sshd.

- Root login off (SEC-010).
- Password authentication off (SEC-011, D23): only after the typed confirmation, and only when the user has an
  authorized key (``~/.ssh/authorized_keys``); otherwise the step is refused with the reason. Keyboard-interactive
  authentication is switched off with it (it would still accept the password through PAM).
- Rollback removes (or restores) the drop-in, validates and reloads sshd again.
"""

from __future__ import annotations

import re
from typing import Any

from fai_linop.core.module import Check, Context, Plan, Problem, Question
from fai_linop.core.runner import failure_reason
from fai_linop.core.state import COMPLETED
from fai_linop.package.base import unified_diff
from fai_linop.security.base import (
    UNATTENDED,
    Outcome,
    SecurityModule,
    Step,
    confirmed,
    first_active,
    home,
    read_text,
    restore_file,
    sys_path,
    typed_question,
    wanted,
)
from fai_linop.security.firewall import SSH_UNITS

SSHD_CONFIG = "/etc/ssh/sshd_config"
DROPIN_DIR = "/etc/ssh/sshd_config.d"
DROPIN = f"{DROPIN_DIR}/10-linop.conf"
CONFIRM_WORD = "KEY-ONLY"
_INCLUDE = re.compile(r"^\s*Include\s+(?:/etc/ssh/)?sshd_config\.d/\*(?:\.conf)?\s*$", re.MULTILINE | re.IGNORECASE)
_KEY = re.compile(r"(?:^|\s)(?:ssh-(?:ed25519|rsa|dss)|ecdsa-sha2-\S+|sk-(?:ssh-ed25519|ecdsa-sha2-\S+)@openssh\.com)"
                  r"\s+[A-Za-z0-9+/=]{16,}")


def has_authorized_key(text: str | None) -> bool:
    """At least one public key line (options before the key type are allowed); comments do not count."""
    if not text:
        return False
    return any(_KEY.search(line) for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#"))


def dropin_content(lines: list[str]) -> str:
    head = ["# FAI_LinOP SSH hardening (SEC-010, SEC-011). Managed by linop; rollback removes this file.",
            "# sshd keeps the first value it reads: this file sorts before the distribution's drop-ins."]
    return "\n".join(head + lines) + "\n"


def effective(text: str) -> dict[str, str]:
    """``sshd -T`` output → lower-case key → value."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        key, _, value = line.strip().partition(" ")
        if key:
            out[key.lower()] = value.strip()
    return out


class SshModule(SecurityModule):
    id = "security.ssh"
    title = "SSH hardening"
    ask = "Harden SSH"
    summary = "root login and password login over SSH"
    order = 630
    features = ("SEC-010", "SEC-011")

    def questions(self, ctx: Context) -> list[Question]:
        return [
            Question("root_login_off", "Block root login over SSH?", default=wanted(ctx, "ssh"),
                     detail="sets PermitRootLogin no in an sshd drop-in"),
            typed_question(ctx, "password_off", "Turn off SSH passwords?", detail="key-only access over SSH",
                           word=CONFIRM_WORD, default=False,
                           warning="Users without an authorized SSH key can no longer log in remotely. FAI_LinOP "
                                   "refuses this step when your account has no key in ~/.ssh/authorized_keys."),
        ]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        if ctx.runner.which("sshd") is None and not sys_path(ctx, "/usr/sbin/sshd").exists():
            return [Problem("the OpenSSH server (sshd) is not installed: nothing to harden")]
        config = read_text(ctx, sys_path(ctx, SSHD_CONFIG))
        if config is None:
            return [Problem(f"{SSHD_CONFIG} not found: nothing to harden")]
        if not _INCLUDE.search(config):
            return [Problem(f"{SSHD_CONFIG} does not include {DROPIN_DIR}/*.conf; FAI_LinOP does not edit "
                            "sshd_config itself (add the Include line, then run this step again)")]
        return []

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        lines: list[str] = []
        if answers.get("root_login_off"):
            lines.append("PermitRootLogin no")
        if answers.get("password_off"):
            keys = home(ctx) / ".ssh" / "authorized_keys"
            if not confirmed(ctx, "password_off"):
                plan.notes.append(f"password authentication: {UNATTENDED}")
            elif not has_authorized_key(keys.read_text(encoding="utf-8", errors="replace") if keys.is_file() else None):
                plan.notes.append(f"password authentication NOT disabled: no authorized key in {keys} — you would "
                                  "lose remote access (add your public key first)")
            else:
                lines += ["PasswordAuthentication no", "KbdInteractiveAuthentication no"]
        if not lines:
            if not plan.notes:
                plan.notes.append("no SSH setting selected")
            return plan
        path = sys_path(ctx, DROPIN)
        content = dropin_content(lines)
        current = read_text(ctx, path)
        if current == content:
            plan.notes.append(f"{DROPIN} already as selected — nothing to do")
            return plan
        plan.actions.append(Step("ssh.dropin", f"Write the sshd drop-in {DROPIN}", kind="file", path=str(path),
                                 content=content, mode="0644", details=lines,
                                 diff=unified_diff(current, content, DROPIN) if current else None))
        plan.actions.append(Step("ssh.validate", "Validate the sshd configuration (sshd -t) before any reload",
                                 kind="check", reversible=True, run=self._validate))
        unit = first_active(ctx.runner, SSH_UNITS)
        if unit:
            plan.actions.append(Step("ssh.reload", f"Reload {unit} (existing sessions stay open)",
                                     kind="service", argv=("systemctl", "reload", unit), sudo=True,
                                     undo=(("sshd", "-t"), ("systemctl", "reload", unit))))
        else:
            plan.notes.append("sshd is not running: the drop-in applies when it starts")
        return plan

    def _validate(self, ctx: Context, step: Step) -> Outcome:
        # read-only, but it must see the file just written: not run in dry run, where nothing was written
        res = ctx.runner.run(["sshd", "-t"], sudo=True, mutating=True)
        if res.ok:
            return Outcome(True)
        written = next((e for e in reversed(ctx.journal.entries) if e.get("module") == self.id
                        and e.get("action") == "ssh.dropin" and e.get("status") == COMPLETED), None)
        reverted = restore_file(ctx, written) if written else Outcome(False, "drop-in step not found")
        detail = (res.stderr or res.stdout).strip().splitlines()
        reason = detail[-1] if detail else failure_reason(res)
        state = "the drop-in was reverted" if reverted.ok else f"REVERT FAILED: {reverted.message}"
        return Outcome(False, f"sshd -t rejected the configuration ({reason}); {state}; sshd not reloaded")

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run or not plan.actions:
            return []
        res = ctx.runner.run(["sshd", "-T"], sudo=True, mutating=False)
        if not res.ok:
            return [Check("sshd -T", False, failure_reason(res))]
        conf = effective(res.stdout)
        step = next(a for a in plan.actions if a.id == "ssh.dropin")
        checks = []
        for line in step.details:
            key, _, value = line.partition(" ")
            checks.append(Check(f"sshd:{key}", conf.get(key.lower()) == value.lower(), conf.get(key.lower(), "?")))
        return checks
