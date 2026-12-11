"""Base system module ``system.base`` (SYS-042, SYS-043, SYS-044; ArCoN F01 "Update Base System (Mirrors/Keyrings)").

The first module of the staged run, as in v2.5: refresh + full upgrade and the build prerequisites (git, base-devel /
build-essential / @development-tools) from ``PackageManager.plan_base()``. Arch adds two questions:

- mirrors: rank the latest HTTPS mirrors with reflector (the old mirrorlist is backed up), then show the top 10;
  before the upgrade when reflector is already installed, otherwise after the step that installs it;
- keyring: repair the pacman keyring — opt-in, only when signatures fail (Rule 2: v2.5 wiped /etc/pacman.d/gnupg on
  every run; ``keyring_repair_actions()`` never removes it).

Upgrades are never claimed reversible (D6). Answers are saved in the profile table ``[system.base]``.
"""

from __future__ import annotations

from typing import Any

from fai_linop.core.module import Check, Context, Module, ModuleResult, Plan, Problem, Question
from fai_linop.fonts.manager import distribution, package_manager, unsupported_family
from fai_linop.package import PackageManager
from fai_linop.package import pacman


def _is_arch(ctx: Context) -> bool:
    dist = distribution(ctx)
    return dist is not None and dist.family == "arch"


class BaseSystemModule(Module):
    id = "system.base"
    title = "Base system"
    ask = "Update the base system"
    summary = "full upgrade, git and build tools"
    default_on = True  # v2.5 asked it first on every run
    features = ("SYS-042", "SYS-043", "SYS-044")
    order = 100  # first: every later module installs on an up-to-date system (v2.5 order)
    menu = "apps"
    reversible = False  # upgrades are not rolled back (D6); the mirrorlist backup is kept
    mirrorlist = pacman.MIRRORLIST
    pacman_conf = pacman.PACMAN_CONF

    def ask_prompt(self, ctx: Context | None = None) -> str:
        extra = ", fastest mirrors" if ctx is not None and _is_arch(ctx) else ""
        return f"{self.ask} ({self.summary}{extra})?"

    def questions(self, ctx: Context) -> list[Question]:
        if not _is_arch(ctx):
            return []
        return [
            Question("mirrors", "Rank the fastest HTTPS mirrors with reflector (old mirrorlist backed up)?",
                     default=True),
            Question("keyring", "Repair the pacman keyring? Only needed when package signatures fail "
                     "(keeps existing keys, never deletes /etc/pacman.d/gnupg)", default=False),
        ]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        pm = package_manager(ctx)
        base = pm.plan_base(module_id=self.id)
        plan = Plan(self.id, notes=list(base.notes) + base.report.lines())
        actions = list(base.actions)
        if _is_arch(ctx):
            if answers.get("keyring"):
                conf = self.pacman_conf.read_text(encoding="utf-8") if self.pacman_conf.is_file() else ""
                # the repair ends with a full upgrade (-Su): plan_base's own -Syu would only repeat it
                actions = pacman.keyring_repair_actions(conf, self.pacman_conf) + actions[1:]
            if answers.get("mirrors"):
                mirrors = pacman.mirror_actions(self.mirrorlist)
                # reflector installed: rank first so the upgrade downloads from the new mirrors
                actions = mirrors + actions if ctx.runner.which("reflector") else actions + mirrors
        plan.actions = actions
        return plan

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        result = PackageManager.apply(ctx, plan)
        if "mirrors.rank" in result.done and not ctx.dry_run and self.mirrorlist.is_file():
            top = pacman.top_mirrors(self.mirrorlist.read_text(encoding="utf-8"))
            if top:
                ctx.log.info("Fastest mirrors (top 10):")
                for number, url in enumerate(top, 1):
                    ctx.log.info(f"  {number:>2}. {url}" + ("  <- active" if number == 1 else ""))
        return result

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        checks = [Check("git", ctx.runner.which("git") is not None, "git on PATH")]
        if any(a.id == "mirrors.rank" for a in plan.actions):
            text = self.mirrorlist.read_text(encoding="utf-8") if self.mirrorlist.is_file() else ""
            checks.append(Check("mirrorlist", bool(pacman.top_mirrors(text)), str(self.mirrorlist)))
        return checks

