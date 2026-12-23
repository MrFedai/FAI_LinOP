"""Hardened Mode module ``security.hardened`` (SEC-012 OpenSnitch, SEC-013 USBGuard).

v2.5 bundled both behind one question nested in "Apply All Hardening Fixes" and ran them on Arch only. v4 asks
each on its own (D23, off by default) on every distro the mapping table covers.

- OpenSnitch (application firewall): packages, ``opensnitchd`` enabled, the UI started at login
  (``~/.config/autostart``). Rollback disables the daemon and removes the autostart file it created.
- USBGuard (typed confirmation, D23): the policy is generated from the devices connected NOW (``usbguard
  generate-policy``) and written to ``/etc/usbguard/rules.conf`` BEFORE the daemon is enabled, so the keyboard and
  mouse keep working; an empty policy aborts the step. Rollback disables the daemon and restores / removes the rules.
"""

from __future__ import annotations

from typing import Any

from fai_linop.core.module import Check, Context, Plan, Problem, Question
from fai_linop.core.runner import failure_reason
from fai_linop.fonts.manager import unsupported_family
from fai_linop.security.base import (
    UNATTENDED,
    Outcome,
    SecurityModule,
    Step,
    confirmed,
    home,
    install_plan,
    is_active,
    is_enabled,
    resolvable,
    sys_path,
    typed_question,
    wanted,
    write_file,
)

OPENSNITCH_UNIT = "opensnitchd"
OPENSNITCH_DESKTOP = "/usr/share/applications/opensnitch_ui.desktop"
USBGUARD_UNIT = "usbguard"
USBGUARD_RULES = "/etc/usbguard/rules.conf"
CONFIRM_WORD = "USBGUARD"


def policy_rules(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip().startswith("allow ")]


class HardenedModule(SecurityModule):
    id = "security.hardened"
    title = "Hardened Mode (OpenSnitch, USBGuard)"
    ask = "Turn on Hardened Mode"
    summary = "OpenSnitch for network access, USBGuard for USB devices"
    order = 640
    features = ("SEC-012", "SEC-013")

    def questions(self, ctx: Context) -> list[Question]:
        return [
            Question("opensnitch", "Turn on OpenSnitch?", default=wanted(ctx, "opensnitch"),
                     detail="asks before apps connect to the network; many pop-ups at first"),
            typed_question(ctx, "usbguard", "Turn on USBGuard?", word=CONFIRM_WORD, default=wanted(ctx, "usbguard"),
                           detail="new USB devices are blocked until you allow them",
                           warning="Devices connected now are allowed; any device plugged in later is BLOCKED until "
                                   "you allow it (usbguard list-devices / allow-device). Connect your keyboard and "
                                   "mouse before you confirm."),
        ]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        if answers.get("opensnitch"):
            self._opensnitch(ctx, plan)
        if answers.get("usbguard"):
            if confirmed(ctx, "usbguard"):
                self._usbguard(ctx, plan)
            else:
                plan.notes.append(f"USBGuard: {UNATTENDED}")
        return plan

    # ---------------------------------------------------------- OpenSnitch
    def _opensnitch(self, ctx: Context, plan: Plan) -> None:
        ok, reason = resolvable(ctx, "opensnitch")
        if not ok:
            plan.notes.append(f"OpenSnitch is not available here ({reason})")
            return
        sub = install_plan(ctx, self.id, ["opensnitch", "opensnitch-ui"])
        plan.actions += sub.actions
        plan.notes += sub.notes
        if not (is_enabled(ctx.runner, OPENSNITCH_UNIT) and is_active(ctx.runner, OPENSNITCH_UNIT)):
            plan.actions.append(Step("opensnitch.service", f"Enable and start {OPENSNITCH_UNIT}", kind="service",
                                     argv=("systemctl", "enable", "--now", OPENSNITCH_UNIT), sudo=True,
                                     undo=(("systemctl", "disable", "--now", OPENSNITCH_UNIT),)))
        target = home(ctx) / ".config" / "autostart" / "opensnitch_ui.desktop"
        if not target.exists():
            plan.actions.append(Step("opensnitch.autostart", "Start the OpenSnitch UI at login (~/.config/autostart)",
                                     kind="file", path=str(target), run=self._autostart))

    def _autostart(self, ctx: Context, step: Step) -> Outcome:
        source = sys_path(ctx, OPENSNITCH_DESKTOP)
        target = home(ctx) / ".config" / "autostart" / "opensnitch_ui.desktop"
        if ctx.dry_run:
            return Outcome(True, "dry run")
        if target.exists():
            return Outcome(True, "already present")
        if not source.is_file():
            ctx.log.warning(f"OpenSnitch UI: {OPENSNITCH_DESKTOP} not found — autostart not set")
            return Outcome(True, f"{OPENSNITCH_DESKTOP} not found; autostart not set")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        return Outcome(True, extra={"path": str(target), "created": True, "user_file": True})

    # ------------------------------------------------------------ USBGuard
    def _usbguard(self, ctx: Context, plan: Plan) -> None:
        ok, reason = resolvable(ctx, "usbguard")
        if not ok:
            plan.notes.append(f"USBGuard is not available here ({reason})")
            return
        if is_enabled(ctx.runner, USBGUARD_UNIT) and is_active(ctx.runner, USBGUARD_UNIT):
            plan.notes.append("USBGuard is already enabled and running — its policy is left as it is")
            return
        sub = install_plan(ctx, self.id, ["usbguard"])
        plan.actions += sub.actions
        plan.notes += sub.notes
        plan.actions.append(Step("usbguard.policy", f"Allow the USB devices connected now ({USBGUARD_RULES})",
                                 kind="file", path=str(sys_path(ctx, USBGUARD_RULES)), run=self._policy,
                                 details=["usbguard generate-policy at apply time; an empty policy aborts"]))
        plan.actions.append(Step("usbguard.enable", f"Enable and start {USBGUARD_UNIT} (after the policy)",
                                 kind="service", argv=("systemctl", "enable", "--now", USBGUARD_UNIT), sudo=True,
                                 undo=(("systemctl", "disable", "--now", USBGUARD_UNIT),)))
        plan.notes.append("USBGuard: devices plugged in later are blocked until allowed (usbguard allow-device)")

    def _policy(self, ctx: Context, step: Step) -> Outcome:
        if ctx.dry_run:  # usbguard may not be installed yet: the policy is generated at apply time
            return Outcome(True, "dry run: the policy is generated from the connected devices at apply time")
        res = ctx.runner.run(["usbguard", "generate-policy"], sudo=True, mutating=False)
        rules = policy_rules(res.stdout) if res.ok else []
        if not rules:
            why = failure_reason(res) if not res.ok else "no device in the generated policy"
            return Outcome(False, f"usbguard generate-policy: {why} — USBGuard NOT enabled (it would block the "
                                  "keyboard / mouse)")
        ctx.log.info(f"USBGuard: {len(rules)} connected device(s) allowed")
        return write_file(ctx, sys_path(ctx, USBGUARD_RULES), res.stdout if res.stdout.endswith("\n")
                          else res.stdout + "\n", "0600")

    # -------------------------------------------------------------- verify
    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        ids = {a.id for a in plan.actions}
        checks = []
        if "opensnitch.service" in ids:
            checks.append(Check(f"active:{OPENSNITCH_UNIT}", is_active(ctx.runner, OPENSNITCH_UNIT)))
        if "usbguard.enable" in ids:
            checks.append(Check(f"active:{USBGUARD_UNIT}", is_active(ctx.runner, USBGUARD_UNIT)))
        return checks
