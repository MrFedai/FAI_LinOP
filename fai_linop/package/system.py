"""Base system module ``system.base`` (SYS-042, SYS-043, SYS-044; ArCoN F01 "Update Base System (Mirrors/Keyrings)").

The first module of the staged run, as in v2.5: refresh + full upgrade and the build prerequisites (git, base-devel /
build-essential / @development-tools) from ``PackageManager.plan_base()``.

Arch checks the pacman database lock first (SYS-001): a stale lock is removed after a yes, before every other step;
while another pacman holds it, the upgrade is left out and reported. Arch also adds two questions:

- mirrors: rank the latest HTTPS mirrors with reflector (the old mirrorlist is backed up), then show the top 10;
  before the upgrade when reflector is already installed, otherwise after the step that installs it;
- keyring: repair the pacman keyring — opt-in, only when signatures fail (Rule 2: v2.5 wiped /etc/pacman.d/gnupg on
  every run; ``keyring_repair_actions()`` never removes it).

Upgrades are never claimed reversible (D6). Answers are saved in the profile table ``[system.base]``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fai_linop.core.module import Check, Context, Module, ModuleResult, Plan, Problem, Question
from fai_linop.core.errors import LinopError
from fai_linop.core.paths import sys_path
from fai_linop.core.state import COMPLETED, FAILED
from fai_linop.fonts.manager import distribution, package_manager, unsupported_family
from fai_linop.package import PackageManager
from fai_linop.package import pacman
from fai_linop.package.base import run_actions

ROOT = "system.root"  # ctx.facts: system root ("/"; tests point it into tmp_path)
BUSY = "pacman is running in another process — upgrade skipped"
KEPT_MIRRORS = "mirror ranking failed, keeping the old mirrorlist"
MIRROR_STEPS = ("mirrors.backup", "mirrors.rank")  # pacman.mirror_actions(), always side by side


def _is_arch(ctx: Context) -> bool:
    dist = distribution(ctx)
    return dist is not None and dist.family == "arch"


def _db_lock(ctx: Context) -> Path:
    return sys_path(ctx, pacman.DB_LOCK, root_key=ROOT)


def _add(result: ModuleResult, part: ModuleResult) -> None:
    result.done += part.done
    result.failed += part.failed
    result.messages += part.messages
    result.needs_reboot = result.needs_reboot or part.needs_reboot


class BaseSystemModule(Module):
    id = "system.base"
    title = "Base system"
    ask = "Update the system"
    summary = "full upgrade, git and build tools"
    default_on = True  # v2.5 asked it first on every run
    features = ("SYS-042", "SYS-043", "SYS-044")
    order = 100  # first: every later module installs on an up-to-date system (v2.5 order)
    menu = "apps"
    reversible = False  # upgrades are not rolled back (D6); the mirrorlist backup is kept
    mirrorlist = pacman.MIRRORLIST
    pacman_conf = pacman.PACMAN_CONF

    def ask_detail(self, ctx: Context | None = None) -> str:
        extra = ", fastest mirrors" if ctx is not None and _is_arch(ctx) else ""
        return f"{self.summary}{extra}"

    def questions(self, ctx: Context) -> list[Question]:
        if not _is_arch(ctx):
            return []
        stale = pacman.lock_state(ctx.runner, _db_lock(ctx)).stale
        return ([pacman.lock_question()] if stale else []) + [
            Question("mirrors", "Use the fastest mirrors?", default=True,
                     detail="ranks the fastest HTTPS mirrors; the old mirror list is backed up"),
            Question("keyring", "Repair the package keyring?", default=False,
                     detail="only needed when package signatures fail; existing keys are kept"),
        ]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        pm = package_manager(ctx)
        base = pm.plan_base(module_id=self.id)
        plan = Plan(self.id, notes=list(base.notes) + base.report.lines())
        actions = list(base.actions)
        if _is_arch(ctx):
            lock = pacman.lock_state(ctx.runner, _db_lock(ctx))
            if lock.busy:  # every pacman step would fail on the lock: upgrade, installs and keyring repair wait
                actions = []
                plan.notes.insert(0, BUSY)
            elif answers.get("keyring"):
                conf = self.pacman_conf.read_text(encoding="utf-8") if self.pacman_conf.is_file() else ""
                # the repair ends with a full upgrade (-Su): plan_base's own -Syu would only repeat it
                actions = pacman.keyring_repair_actions(conf, self.pacman_conf) + actions[1:]
            if answers.get("mirrors"):
                mirrors = pacman.mirror_actions(self.mirrorlist)
                # reflector installed: rank first so the upgrade downloads from the new mirrors
                if ctx.runner.which("reflector"):
                    actions = mirrors + actions
                elif not lock.busy:  # a busy run installs no reflector
                    actions = actions + mirrors
            if answers.get("remove_stale_lock"):
                actions = pacman.lock_actions(lock, _db_lock(ctx)) + actions
            if lock.busy and not actions:
                ctx.log.warning(BUSY)  # an empty plan shows no notes
        plan.actions = actions
        return plan

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        at = next((i for i, a in enumerate(plan.actions) if a.id == "mirrors.backup"), None)
        if at is not None and len(plan.actions) > at + len(MIRROR_STEPS):  # ranking first, the upgrade after it
            result = self._apply_ranking_first(ctx, plan, at)
        else:
            result = PackageManager.apply(ctx, plan)
            if "mirrors.rank" in result.failed:
                self._keep_old_mirrorlist(ctx, result)
        if "mirrors.rank" in result.done and not ctx.dry_run and self.mirrorlist.is_file():
            top = pacman.top_mirrors(self.mirrorlist.read_text(encoding="utf-8"))
            if top:
                ctx.log.info("Fastest mirrors (top 10):")
                for number, url in enumerate(top, 1):
                    ctx.log.info(f"  {number:>2}. {url}" + ("  <- active" if number == 1 else ""))
        return result

    def _apply_ranking_first(self, ctx: Context, plan: Plan, at: int) -> ModuleResult:
        """Mirror ranking (``plan.actions[at:]``) is optional: when it fails the old mirrorlist comes back and the
        upgrade still runs. What stands before it (removing the stale lock) is required: when that fails nothing
        else runs, every later pacman step would fail on the lock (v4.5.0, V10)."""
        end = at + len(MIRROR_STEPS)
        result = ModuleResult(plan.module_id)
        lead = run_actions(ctx, plan.module_id, plan.actions[:at])
        _add(result, lead)
        if lead.failed:
            result.messages += [f"{a.id}: not run because {lead.failed[0]} failed" for a in plan.actions[at:]]
        else:
            ranking = run_actions(ctx, plan.module_id, plan.actions[at:end])
            _add(result, ranking)
            if ranking.failed:
                self._keep_old_mirrorlist(ctx, result)
            _add(result, PackageManager.apply(ctx, Plan(plan.module_id, actions=plan.actions[end:])))
        result.status = (FAILED if not result.done else "partial") if result.failed else COMPLETED
        return result

    def _keep_old_mirrorlist(self, ctx: Context, result: ModuleResult) -> None:
        record = ctx.backup.get(self.mirrorlist)
        if record is not None:
            try:
                ctx.backup.restore(record)
            except (LinopError, OSError) as exc:
                ctx.log.warning(f"mirrorlist not restored: {exc}")
        ctx.log.warning(KEPT_MIRRORS)
        result.messages.append(KEPT_MIRRORS)

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        checks = [Check("git", ctx.runner.which("git") is not None, "git on PATH")]
        if any(a.id == "mirrors.rank" for a in plan.actions):
            text = self.mirrorlist.read_text(encoding="utf-8") if self.mirrorlist.is_file() else ""
            checks.append(Check("mirrorlist", bool(pacman.top_mirrors(text)), str(self.mirrorlist)))
        return checks

