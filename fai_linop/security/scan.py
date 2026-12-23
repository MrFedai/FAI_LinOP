"""Security scans module ``security.scan`` (SEC-004, SEC-005, SEC-007; D23 opt-in, each scan its own question).

The scans are read-only; each one's full output goes to the log file, the screen gets one line (findings count).
Two steps keep their databases current first, as v2.5 did:

- ClamAV: ``freshclam`` before ``clamscan`` (skipped when the ``clamav-freshclam`` service already keeps the
  signatures current — freshclam would fail on its lock), then that service is enabled (SEC-004; rollback disables it).
- rkhunter: ``rkhunter --propupd`` (file-properties baseline of the CURRENT system) only when no baseline exists,
  before ``rkhunter --check`` (SEC-005).
- lynis ``audit system --quick``.
- Package CVE audit by family: ``arch-audit`` (Arch), ``debsecan`` (Debian / Ubuntu), ``dnf updateinfo list
  --security`` (Fedora); anything else is reported as unsupported.

A missing scanner is reported (install it with the security tools module), never installed silently here.
Dry run: nothing is scanned or updated.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from fai_linop.core.module import Context, Plan, Question
from fai_linop.core.runner import failure_reason
from fai_linop.security.base import Outcome, SecurityModule, Step, family, home, is_active, is_enabled, wanted

SCAN_TIMEOUT = 4 * 3600.0  # a full home scan can take hours
FRESHCLAM_UNIT = "clamav-freshclam"
RKHUNTER_DB = "/var/lib/rkhunter/db/rkhunter.dat"
CVE_SCANNERS: dict[str, tuple[str, tuple[str, ...]]] = {  # family -> (program, argv)
    "arch": ("arch-audit", ("arch-audit",)),
    "debian": ("debsecan", ("debsecan",)),
    "fedora": ("dnf", ("dnf", "updateinfo", "list", "--security")),
}

Summary = Callable[[str], str]


def clamscan_summary(out: str) -> str:
    m = re.search(r"^Infected files:\s*(\d+)", out, re.MULTILINE)
    return f"{m.group(1)} infected file(s)" if m else "no summary in the output"


def rkhunter_summary(out: str) -> str:
    return f"{len(re.findall(r'Warning:', out))} warning(s)"


def lynis_summary(out: str) -> str:
    m = re.search(r"Hardening index\s*:\s*\[?(\d+)", out)
    return f"hardening index {m.group(1)}" if m else "see the log for the report"


def lines_summary(out: str) -> str:
    return f"{len([line for line in out.splitlines() if line.strip()])} line(s) of findings"


def scan_step(step_id: str, description: str, argv: tuple[str, ...], *, sudo: bool, ok_codes: tuple[int, ...],
              summary: Summary) -> Step:
    def run(ctx: Context, step: Step) -> Outcome:
        if ctx.dry_run:
            return Outcome(True, "dry run: not scanned")
        res = ctx.runner.run(argv, sudo=sudo, mutating=False, timeout=SCAN_TIMEOUT)
        found = summary(res.stdout)
        ctx.log.record("info", f"{step_id} output", argv=list(argv), rc=res.returncode, output=res.stdout[-200_000:],
                       stderr=res.stderr[-20_000:])
        ok = res.returncode in ok_codes
        (ctx.log.info if res.returncode == 0 else ctx.log.warning)(f"{description}: {found} (full output in the log)")
        return Outcome(ok, "" if ok else failure_reason(res), {"rc": res.returncode, "findings": found})

    return Step(step_id, description, kind="scan", reversible=True, mutating=False, argv=argv, sudo=sudo, run=run,
                details=["read-only; output in the log file"])


class ScanModule(SecurityModule):
    id = "security.scan"
    title = "Security scans"
    ask = "Run security scans"
    summary = "viruses, rootkits, a system audit and known flaws; read-only"
    order = 690  # after the tools and the hardening: scans the result
    features = ("SEC-004", "SEC-005", "SEC-007")

    def questions(self, ctx: Context) -> list[Question]:
        on = wanted(ctx, "scans")
        return [
            Question("clamav", "Scan your home folder for viruses?", default=on,
                     detail="ClamAV; its signatures are updated first"),
            Question("rkhunter", "Check for rootkits?", default=on, detail="rkhunter"),
            Question("lynis", "Run a system audit?", default=on, detail="lynis"),
            Question("cve", "List packages with known flaws?", default=on,
                     detail="a CVE audit of the installed packages"),
        ]

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        if answers.get("clamav"):
            self._clamav(ctx, plan)
        if answers.get("rkhunter"):
            self._rkhunter(ctx, plan)
        if answers.get("lynis"):
            if self._have(ctx, plan, "lynis", "lynis"):
                plan.actions.append(scan_step("lynis.audit", "lynis system audit", ("lynis", "audit", "system", "--quick"),
                                              sudo=True, ok_codes=(0,), summary=lynis_summary))
        if answers.get("cve"):
            self._cve(ctx, plan)
        return plan

    @staticmethod
    def _have(ctx: Context, plan: Plan, program: str, tool: str) -> bool:
        if ctx.runner.which(program) is not None:
            return True
        plan.notes.append(f"{tool} is not installed — scan skipped (install it with the security tools module)")
        return False

    def _clamav(self, ctx: Context, plan: Plan) -> None:
        if not self._have(ctx, plan, "clamscan", "ClamAV (clamscan)"):
            return
        if is_active(ctx.runner, FRESHCLAM_UNIT):
            plan.notes.append(f"ClamAV signatures are kept current by {FRESHCLAM_UNIT} — freshclam not run")
        elif ctx.runner.which("freshclam") is not None:
            plan.actions.append(Step("clamav.freshclam", "Update the ClamAV signatures (freshclam)", argv=("freshclam",),
                                     sudo=True, needs_network=True, reversible=False,
                                     details=["signature database only; nothing to roll back"]))
            listed = ctx.runner.run(["systemctl", "list-unit-files", f"{FRESHCLAM_UNIT}.service"], mutating=False)
            if f"{FRESHCLAM_UNIT}.service" in listed.stdout and not is_enabled(ctx.runner, FRESHCLAM_UNIT):
                plan.actions.append(Step("clamav.service", f"Enable {FRESHCLAM_UNIT} (keeps the signatures current)",
                                         kind="service", argv=("systemctl", "enable", "--now", FRESHCLAM_UNIT),
                                         sudo=True, undo=(("systemctl", "disable", "--now", FRESHCLAM_UNIT),)))
        else:
            plan.notes.append("freshclam not found: scanning with the signatures already present")
        target = str(home(ctx))
        plan.actions.append(scan_step("clamav.scan", f"ClamAV scan of {target} (can take long)",
                                      ("clamscan", "-r", "-i", target), sudo=False, ok_codes=(0, 1),
                                      summary=clamscan_summary))

    def _rkhunter(self, ctx: Context, plan: Plan) -> None:
        if not self._have(ctx, plan, "rkhunter", "rkhunter"):
            return
        baseline = ctx.runner.run(["test", "-f", RKHUNTER_DB], sudo=True, mutating=False)
        if not baseline.ok:
            plan.actions.append(Step("rkhunter.propupd", "Create the rkhunter baseline (rkhunter --propupd)",
                                     argv=("rkhunter", "--propupd"), sudo=True, reversible=False,
                                     details=["records the CURRENT system as trusted; run it on a clean system"]))
        plan.actions.append(scan_step("rkhunter.check", "rkhunter rootkit check",
                                      ("rkhunter", "--check", "--sk", "--rwo"), sudo=True, ok_codes=(0, 1),
                                      summary=rkhunter_summary))

    def _cve(self, ctx: Context, plan: Plan) -> None:
        fam = family(ctx)
        scanner = CVE_SCANNERS.get(fam or "")
        if scanner is None:
            plan.notes.append(f"CVE audit: unsupported on this system (family {fam or 'unknown'})")
            return
        program, argv = scanner
        if not self._have(ctx, plan, program, program):
            return
        plan.actions.append(scan_step("cve.audit", f"Package CVE audit ({' '.join(argv)})", argv, sudo=False,
                                      ok_codes=(0, 1, 100), summary=lines_summary))
