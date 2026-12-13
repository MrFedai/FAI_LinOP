"""Optimisation module ``optimize.steps`` (OPT-001, OPT-002, OPT-003, OPT-005, OPT-009, OPT-010; ArCoN F27).

No question per item (v4.1.1 405): the profile or the default of ``data/optimizations.toml`` picks them. Every step
checks the current state first (idempotent: an enabled timer, an identical file, an installed package plan nothing),
root files are written with a verified backup and restored by rollback, service changes carry their exact undo.

- TRIM: ``fstrim.timer`` (skipped on a rotational root disk or when util-linux ships no timer).
- Journal cap: linop-owned ``/etc/systemd/journald.conf.d/50-linop-size.conf``, then journald restart.
- Power profiles: power-profiles-daemon (Arch, Debian, Ubuntu) / tuned (Fedora); skipped next to TLP, auto-cpufreq
  or the other daemon.
- ZRAM: zram-generator (installed when missing; v2.5 skipped silently) + linop-owned
  ``/etc/systemd/zram-generator.conf.d/50-linop.conf``; skipped when ZRAM swap is already active (Fedora default).
- Bluetooth: ``AutoEnable=true`` in ``[Policy]`` of ``/etc/bluetooth/main.conf`` (v2.5 used sed) + bluetooth.service;
  the file is left alone when it has no active line and its comment says true is the default.
- ananicy-cpp: Arch only; elsewhere the mapping's "unavailable" reason is reported as unsupported.
- Reports (read-only): boot / services, network, storage health, memory (``optimize/reports.py``).
- Package / service / startup review (read-only, K-8 v4.2.0): the four reviews of ``debloat/review.py`` after the
  reports; ``["debloat.review"] services = false`` in the profile turns one off.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fai_linop.core.module import Check, Context, Plan
from fai_linop.debloat.review import REVIEW_NOTE, review_steps
from fai_linop.optimize.base import OptimizeModule, describe, hardware, service_steps, sys_path, unit_exists
from fai_linop.optimize.catalog import Item
from fai_linop.optimize.reports import (
    ReportGroup,
    boot_report,
    disk_report,
    memory_report,
    network_report,
    report_step,
)
from fai_linop.package.base import unified_diff
from fai_linop.security.base import Step, family, install_plan, is_active, is_enabled, read_text, resolvable

JOURNALD_DROPIN = "/etc/systemd/journald.conf.d/50-linop-size.conf"
JOURNALD_MAX = "500M"
JOURNALD_CONTENT = ("# FAI_LinOP journal size cap (OPT-010). Managed by linop; rollback removes this file.\n"
                    f"[Journal]\nSystemMaxUse={JOURNALD_MAX}\n")
ZRAM_DROPIN = "/etc/systemd/zram-generator.conf.d/50-linop.conf"
ZRAM_CONTENT = ("# FAI_LinOP ZRAM swap (OPT-003). Managed by linop; rollback removes this file.\n"
                "[zram0]\nzram-size = min(ram, 8192)\ncompression-algorithm = zstd\n")
ZRAM_UNIT = "systemd-zram-setup@zram0.service"
BLUETOOTH_CONF = "/etc/bluetooth/main.conf"
# family -> (logical package id, unit)
POWER_TOOL: dict[str, tuple[str, str]] = {
    "arch": ("power-profiles-daemon", "power-profiles-daemon.service"),
    "debian": ("power-profiles-daemon", "power-profiles-daemon.service"),
    "fedora": ("tuned", "tuned.service"),
}
POWER_UNITS = ("power-profiles-daemon.service", "tuned.service", "tlp.service", "auto-cpufreq.service")
REPORTS = {"boot": boot_report, "network": network_report, "disk": disk_report, "memory": memory_report}


def autoenable(text: str) -> str:
    """``AutoEnable=true`` in ``[Policy]``: active lines set to true, else the first commented one, else added."""
    lines = text.splitlines(keepends=True)
    section, policy_at = "", -1
    active: list[int] = []
    commented: list[int] = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip()
            if section == "Policy":
                policy_at = i
            continue
        if section != "Policy":
            continue
        if re.match(r"^AutoEnable\s*=", stripped):
            active.append(i)
        elif re.match(r"^#\s*AutoEnable\s*=", stripped):
            commented.append(i)
    for i in active or commented[:1]:
        lines[i] = "AutoEnable=true\n"
    if not active and not commented:
        if policy_at >= 0:
            lines.insert(policy_at + 1, "AutoEnable=true\n")
        else:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines += ["\n", "[Policy]\n", "AutoEnable=true\n"]
    return "".join(lines)


def autoenable_is_default(text: str) -> bool:
    """No active ``AutoEnable`` in ``[Policy]`` and the comment above the commented one says it defaults to true."""
    section, found = "", False
    comment: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section, comment = stripped[1:-1].strip(), []
        elif not stripped.startswith("#"):
            if section == "Policy" and re.match(r"^AutoEnable\s*=", stripped):
                return False
            comment = []
        elif section == "Policy":
            if re.match(r"^#\s*AutoEnable\s*=", stripped):
                found = found or "defaults to 'true'" in " ".join(" ".join(comment).split()).lower()
                comment = []
            else:
                comment.append(stripped.lstrip("#"))
    return found


def zram_active(ctx: Context) -> bool:
    res = ctx.runner.run(["swapon", "--show=NAME", "--noheadings"], mutating=False)
    return res.ok and "zram" in res.stdout


class StepsModule(OptimizeModule):
    id = "optimize.steps"
    title = "System optimisation"
    ask = "Optimize the system"
    summary = "SSD TRIM, journal size, power profiles, ZRAM, Bluetooth, reports, package / service review"
    order = 800
    features = ("OPT-001", "OPT-002", "OPT-003", "OPT-005", "OPT-009", "OPT-010", "DBL-002")

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        reports = ReportGroup()  # the last report / review that runs names the log file once (v4.3.2 K-2)
        for item in self.selected(ctx, answers):
            before = len(plan.actions)
            if item.id in REPORTS:
                self._report(ctx, plan, item, reports)
            else:
                getattr(self, f"_{item.id}")(ctx, plan, item)
            describe(item, plan.actions[before:])
        reviews = review_steps(ctx, answers, reports)  # K-8: debloat.review's four read-only reviews, after the reports
        plan.actions += reviews
        if reviews:
            plan.notes.append(REVIEW_NOTE)
        return plan

    # ---------------------------------------------------------------- items
    def _trim(self, ctx: Context, plan: Plan, item: Item) -> None:
        if getattr(hardware(ctx), "root_rotational", None) is True:
            plan.notes.append("TRIM: the root disk is rotational — fstrim.timer not enabled (no effect on HDDs)")
            return
        if not unit_exists(ctx, "fstrim.timer"):
            plan.notes.append("TRIM: unsupported here (no fstrim.timer unit from util-linux)")
            return
        steps = service_steps(ctx, "trim", "fstrim.timer", "weekly SSD TRIM", item)
        plan.actions += steps
        if not steps:
            plan.notes.append("TRIM: fstrim.timer already enabled — nothing to do")

    def _journald(self, ctx: Context, plan: Plan, item: Item) -> None:
        path = sys_path(ctx, JOURNALD_DROPIN)
        current = read_text(ctx, path)
        if current == JOURNALD_CONTENT:
            plan.notes.append(f"journal cap: {JOURNALD_DROPIN} already in place — nothing to do")
            return
        plan.actions.append(Step(
            "journald.file", f"Write {JOURNALD_DROPIN} (SystemMaxUse={JOURNALD_MAX})", kind="file", path=str(path),
            content=JOURNALD_CONTENT, diff=unified_diff(current, JOURNALD_CONTENT, JOURNALD_DROPIN) if current else None,
            details=item.explain()))
        plan.actions.append(Step(
            "journald.restart", "Restart systemd-journald (apply the cap)", kind="service",
            argv=("systemctl", "restart", "systemd-journald"), sudo=True,
            undo=(("systemctl", "restart", "systemd-journald"),)))

    def _power(self, ctx: Context, plan: Plan, item: Item) -> None:
        fam = family(ctx) or ""
        tool = POWER_TOOL.get(fam)
        if tool is None:
            plan.notes.append(f"power profiles: unsupported on this distribution (family {fam or 'unknown'})")
            return
        pid, unit = tool
        others = [u for u in POWER_UNITS if u != unit and is_active(ctx.runner, u)]
        if others:
            plan.notes.append(f"power profiles: {', '.join(others)} already manages power — {unit} not enabled "
                              "(two power managers conflict)")
            return
        ok, reason = resolvable(ctx, pid)
        if not ok:
            plan.notes.append(f"power profiles: {pid} unsupported here ({reason})")
            return
        laptop = any(p.name.startswith("BAT") for p in self._power_supplies(ctx))
        sub = install_plan(ctx, self.id, [pid])
        plan.actions += sub.actions
        plan.notes += sub.notes
        steps = service_steps(ctx, "power", unit, f"power profiles ({pid})", item)
        if steps and laptop:
            steps[0].details.append("laptop: battery found — choose 'power-saver' in the desktop's power menu")
        plan.actions += steps
        if not steps and not sub.actions:
            plan.notes.append(f"power profiles: {unit} already enabled and running — nothing to do")

    @staticmethod
    def _power_supplies(ctx: Context) -> list[Path]:
        folder = sys_path(ctx, "/sys/class/power_supply")
        return sorted(folder.iterdir()) if folder.is_dir() else []

    def _zram(self, ctx: Context, plan: Plan, item: Item) -> None:
        path = sys_path(ctx, ZRAM_DROPIN)
        current = read_text(ctx, path)
        active = zram_active(ctx)
        if active:
            state = "linop file in place" if current == ZRAM_CONTENT else "configured outside FAI_LinOP"
            plan.notes.append(f"ZRAM: zram swap already active ({state}) — nothing to do")
            return
        ok, reason = resolvable(ctx, "zram-generator")
        if not ok:
            plan.notes.append(f"ZRAM: zram-generator unsupported here ({reason})")
            return
        sub = install_plan(ctx, self.id, ["zram-generator"])
        plan.actions += sub.actions
        plan.notes += sub.notes
        if current != ZRAM_CONTENT:
            plan.actions.append(Step(
                "zram.file", f"Write {ZRAM_DROPIN} (zram0 = min(RAM, 8 GB), zstd)", kind="file", path=str(path),
                content=ZRAM_CONTENT, diff=unified_diff(current, ZRAM_CONTENT, ZRAM_DROPIN) if current else None,
                details=item.explain()))
        plan.actions.append(Step("zram.reload", "Reload systemd (zram generator)", kind="service",
                                 argv=("systemctl", "daemon-reload"), sudo=True,
                                 undo=(("systemctl", "daemon-reload"),)))
        plan.actions.append(Step("zram.start", f"Start the ZRAM swap ({ZRAM_UNIT})", kind="service",
                                 argv=("systemctl", "start", ZRAM_UNIT), sudo=True,
                                 undo=(("systemctl", "stop", ZRAM_UNIT),)))

    def _bluetooth(self, ctx: Context, plan: Plan, item: Item) -> None:
        adapters = sys_path(ctx, "/sys/class/bluetooth")
        if not adapters.is_dir() or not any(adapters.iterdir()):
            plan.notes.append("Bluetooth: no adapter found — nothing changed")
            return
        path = sys_path(ctx, BLUETOOTH_CONF)
        current = read_text(ctx, path)
        if current is None:
            plan.notes.append(f"Bluetooth: {BLUETOOTH_CONF} not found (bluez not installed) — nothing changed")
            return
        default_on = autoenable_is_default(current)
        new = current if default_on else autoenable(current)
        if default_on:
            plan.notes.append("Bluetooth AutoEnable: already the default")
        if new != current:
            plan.actions.append(Step(
                "bluetooth.file", f"Set AutoEnable=true in {BLUETOOTH_CONF} (backup first)", kind="file",
                path=str(path), content=new, diff=unified_diff(current, new, BLUETOOTH_CONF), details=item.explain()))
        steps = service_steps(ctx, "bluetooth", "bluetooth.service", "Bluetooth", item)
        plan.actions += steps
        if new == current and not steps and not default_on:
            plan.notes.append("Bluetooth: AutoEnable already on and bluetooth.service running — nothing to do")

    def _ananicy(self, ctx: Context, plan: Plan, item: Item) -> None:
        ok, reason = resolvable(ctx, "ananicy-cpp")
        if not ok:
            plan.notes.append(f"ananicy-cpp: unsupported on {family(ctx) or 'this distribution'} ({reason})")
            return
        sub = install_plan(ctx, self.id, ["ananicy-cpp"])
        plan.actions += sub.actions
        plan.notes += sub.notes
        steps = service_steps(ctx, "ananicy", "ananicy-cpp.service", "ananicy-cpp", item)
        plan.actions += steps
        if not steps and not sub.actions:
            plan.notes.append("ananicy-cpp: already installed and running — nothing to do")

    def _report(self, ctx: Context, plan: Plan, item: Item, group: ReportGroup | None = None) -> None:
        if item.id == "disk" and ctx.runner.which("smartctl") is None:
            plan.notes.append("storage health: smartctl not installed (package smartmontools) — check skipped")
            return
        plan.actions.append(report_step(f"report.{item.id}", item, REPORTS[item.id], group))

    # --------------------------------------------------------------- verify
    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        checks: list[Check] = []
        for action in plan.actions:
            if action.kind == "service" and action.argv[:3] == ("systemctl", "enable", "--now"):
                unit = action.argv[3]
                checks.append(Check(f"enabled:{unit}", is_enabled(ctx.runner, unit)))
            elif action.id == "zram.start":
                checks.append(Check("zram:active", zram_active(ctx)))
            elif action.kind == "file" and isinstance(action, Step) and action.content is not None:
                checks.append(Check(f"file:{action.path}", read_text(ctx, Path(action.path)) == action.content))
        return checks
