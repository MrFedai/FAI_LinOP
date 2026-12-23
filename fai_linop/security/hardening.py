"""Hardening module ``security.hardening`` (SEC-008, SEC-009, SEC-006; D23: each step its own opt-in question).

- System update first (SEC-008, optional): the package manager's full upgrade as plain plan lines — never silent,
  never reported as "vulnerabilities patched" (v2.5 printed that without checking); installs are not rolled back (D6).
- sysctl (SEC-009): the v2.5 keys in ``/etc/sysctl.d/99-linop-security.conf`` (D29 name), loaded with
  ``sysctl --system``. Keys this kernel does not have are left out with a note (``sysctl --system`` would fail on
  them). The previous live values are read first: rollback removes / restores the file and writes them back with
  ``sysctl -w`` (removing the file alone would keep the values until the next boot).
- Firejail (SEC-006, off by default): ``firecfg`` symlinks the supported applications through firejail; rollback
  runs ``firecfg --clean``. Skipped when the symlinks are already there.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fai_linop.core.module import Check, Context, Plan, Problem, Question
from fai_linop.core.runner import failure_reason
from fai_linop.fonts.manager import package_manager, unsupported_family
from fai_linop.package.base import unified_diff
from fai_linop.security.base import Outcome, SecurityModule, Step, family, install_plan, resolvable, sys_path, wanted

SYSCTL_FILE = "/etc/sysctl.d/99-linop-security.conf"
# v2.5 setup.sh:1670-1691 (SEC-009), same keys and values
KERNEL_KEYS = (
    ("kernel.dmesg_restrict", "1"),
    ("kernel.kptr_restrict", "2"),
    ("kernel.sysrq", "0"),
    ("kernel.unprivileged_bpf_disabled", "1"),
    ("fs.protected_fifos", "2"),
    ("fs.protected_regular", "2"),
)
NETWORK_KEYS = (
    ("net.ipv4.conf.all.log_martians", "1"),
    ("net.ipv4.conf.all.send_redirects", "0"),
    ("net.ipv4.conf.default.accept_redirects", "0"),
    ("net.ipv4.conf.default.accept_source_route", "0"),
    ("net.ipv6.conf.all.accept_redirects", "0"),
)
SYSCTL_KEYS = KERNEL_KEYS + NETWORK_KEYS
FIRECFG_DIR = "/usr/local/bin"
SNAP_BASES = ("bare", "core", "core18", "core20", "core22", "core24", "snapd")  # not apps: nothing to unlink


def sysctl_content(keys: list[tuple[str, str]]) -> str:
    names = {k for k, _ in keys}
    lines = ["# FAI_LinOP security hardening (SEC-009). Managed by linop; rollback removes this file.", "",
             "# Kernel"]
    lines += [f"{k} = {v}" for k, v in KERNEL_KEYS if k in names]
    lines += ["", "# Network"]
    lines += [f"{k} = {v}" for k, v in NETWORK_KEYS if k in names]
    return "\n".join(lines) + "\n"


def live_values(ctx: Context) -> dict[str, str | None]:
    """Current kernel values (read-only, also in dry run); None = the key does not exist on this kernel."""
    out: dict[str, str | None] = {}
    for key, _ in SYSCTL_KEYS:
        res = ctx.runner.run(["sysctl", "-n", key], mutating=False)
        out[key] = " ".join(res.stdout.split()) if res.ok else None
    return out


def snap_apps(ctx: Context) -> list[str]:
    """Installed snap applications (``snap list``, read-only); [] without snapd."""
    if ctx.runner.which("snap") is None:
        return []
    res = ctx.runner.run(["snap", "list"], mutating=False)
    if not res.ok:
        return []
    names = [line.split()[0] for line in res.stdout.splitlines()[1:] if line.split()]
    return [n for n in names if n not in SNAP_BASES and not n.startswith(("gnome-", "gtk-", "kf5-", "mesa-"))]


def is_firejail_link(path: Path) -> bool:
    """A symbolic link whose target is firejail (what firecfg creates); a regular file or other link is not."""
    return path.is_symlink() and os.path.basename(os.readlink(path)) == "firejail"


def firecfg_applied(ctx: Context) -> bool:
    folder = sys_path(ctx, FIRECFG_DIR)
    if not folder.is_dir():
        return False
    return any(is_firejail_link(entry) for entry in folder.iterdir())


class HardeningModule(SecurityModule):
    id = "security.hardening"
    title = "System hardening"
    ask = "Harden the system"
    summary = "kernel and network settings, app sandboxing"
    order = 620
    features = ("SEC-006", "SEC-008", "SEC-009")

    def questions(self, ctx: Context) -> list[Question]:
        return [
            Question("update", "Upgrade all packages first?", default=False,
                     detail="fixes known vulnerable versions before hardening"),
            Question("sysctl", "Harden kernel and network settings?", default=wanted(ctx, "sysctl"),
                     detail="sysctl values in /etc/sysctl.d/99-linop-security.conf"),
            Question("firejail", "Sandbox supported apps?", default=wanted(ctx, "firejail"),
                     detail="Firejail; changes how those apps start"),
        ]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        if answers.get("update"):
            upgrade = package_manager(ctx).plan_upgrade(module_id=self.id)
            plan.actions += upgrade.actions
            plan.notes.append("system upgrade first: its result is reported as is (no 'vulnerabilities patched' claim)")
        if answers.get("sysctl"):
            self._sysctl(ctx, plan)
        if answers.get("firejail"):
            self._firejail(ctx, plan)
        return plan

    # ------------------------------------------------------------- sysctl
    def _sysctl(self, ctx: Context, plan: Plan) -> None:
        live = live_values(ctx)
        missing = [k for k, v in live.items() if v is None]
        keys = [(k, v) for k, v in SYSCTL_KEYS if live.get(k) is not None]
        if family(ctx) == "debian" and any(k == "kernel.sysrq" for k, _ in keys):
            # Debian / Ubuntu ship a restricted SysRq (176: sync, remount read-only, reboot — no process kill or
            # memory dump); 0 would also remove the emergency reboot of a frozen desktop (owner 2026-11-30)
            keys = [(k, v) for k, v in keys if k != "kernel.sysrq"]
            plan.notes.append(f"sysctl: kernel.sysrq kept at the distribution value ({live.get('kernel.sysrq')})")
        if missing:
            plan.notes.append(f"sysctl: not on this kernel, left out: {', '.join(missing)}")
        if not keys:
            plan.notes.append("sysctl: none of the hardening keys exist on this kernel — nothing to do")
            return
        path = sys_path(ctx, SYSCTL_FILE)
        content = sysctl_content(keys)
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        if current != content:
            plan.actions.append(Step(
                "sysctl.file", f"Write {SYSCTL_FILE} ({len(keys)} keys)", kind="file", path=str(path),
                content=content, mode="0644", diff=unified_diff(current, content, SYSCTL_FILE) if current else None,
                details=[f"{k} = {v}" for k, v in keys]))
        changed = [(k, v) for k, v in keys if live[k] != v]
        if changed or current != content:
            plan.actions.append(Step(
                "sysctl.apply", "Load the sysctl settings (sysctl --system)", argv=("sysctl", "--system"), sudo=True,
                undo=tuple(("sysctl", "-w", f"{k}={live[k]}") for k, _ in changed),
                details=[f"{k}: {live[k]} -> {v}" for k, v in changed]))

    # ----------------------------------------------------------- firejail
    def _firejail(self, ctx: Context, plan: Plan) -> None:
        if firecfg_applied(ctx):
            plan.notes.append(f"firejail: firecfg symlinks already in {FIRECFG_DIR} — nothing to do")
            return
        if ctx.runner.which("firecfg") is None:
            ok, reason = resolvable(ctx, "firejail")
            if not ok:
                plan.notes.append(f"firejail is not available here ({reason})")
                return
            sub = install_plan(ctx, self.id, ["firejail"])
            plan.actions += sub.actions
            plan.notes += sub.notes
        plan.actions.append(Step(
            "firejail.firecfg", "Run firecfg: start supported apps through firejail", argv=("firecfg",), sudo=True,
            undo=(("firecfg", "--clean"),), details=[f"symlinks in {FIRECFG_DIR}; rollback: firecfg --clean"]))
        snaps = snap_apps(ctx)
        if snaps:  # a snap is confined by snapd + AppArmor: started through firejail it fails (owner 2026-11-30)
            links = tuple(f"{FIRECFG_DIR}/{name}" for name in snaps)
            for link in links:  # a file that is not a firejail link (the user's own script) is never touched
                path = sys_path(ctx, link)
                if (path.exists() or path.is_symlink()) and not is_firejail_link(path):
                    plan.notes.append(f"firejail: {link} kept: not a firejail link")
            plan.actions.append(Step(
                "firejail.skip-snaps", f"Keep snap apps out of firejail ({', '.join(snaps)})",
                run=self._skip_snaps, sudo=True,
                details=["firecfg links them too, but snapd confines them already and they fail inside firejail",
                         "only symbolic links to firejail are removed, checked after firecfg ran", *links]))

    def _skip_snaps(self, ctx: Context, step: Step) -> Outcome:
        """Apply time (firecfg has run): remove only the snap links that point at firejail; report the rest."""
        if ctx.dry_run:
            return Outcome(True, "dry run: only symbolic links to firejail are removed after firecfg ran")
        links = [d for d in step.details if d.startswith(FIRECFG_DIR + "/")]
        remove = [d for d in links if is_firejail_link(sys_path(ctx, d))]
        kept = [d for d in links if d not in remove and sys_path(ctx, d).exists()]
        for d in kept:
            ctx.log.info(f"firejail: {d} kept: not a firejail link")
        message = "; ".join(f"{d} kept: not a firejail link" for d in kept)
        if not remove:
            return Outcome(True, message or "no firejail link to remove")
        res = ctx.runner.run(["rm", "-f", "--", *remove], sudo=True)
        if not res.ok:
            return Outcome(False, f"removing the snap links failed ({failure_reason(res)})")
        return Outcome(True, message)

    # ------------------------------------------------------------- verify
    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        checks: list[Check] = []
        if any(a.id == "sysctl.apply" for a in plan.actions):
            live = live_values(ctx)
            for key, value in SYSCTL_KEYS:
                if live.get(key) is not None:
                    checks.append(Check(f"sysctl:{key}", live[key] == value, f"{live[key]} (want {value})"))
        return checks
