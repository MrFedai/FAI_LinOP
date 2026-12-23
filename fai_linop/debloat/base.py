"""Safe package removal shared by the debloat and cleanup modules (DBL-004, brief phase 9 pipeline).

scan (installed names) -> analyse (protected set, DBL-003) -> plan -> dependency impact (the package manager's own
dry-run query through the CommandRunner: ``pacman -Rsp``, ``apt-get -s remove``, ``dnf remove --assumeno``) -> the
plan shows every name that would go, incl. the extra dependencies -> dry run / confirm (the staged flow, D30) ->
apply (protected set and broad-command check repeated right before the command) -> journal (removed names + the
reinstall command) -> recovery note. A removal whose impact is unknown, or would take a protected package along,
is refused as a whole. Package removals are never claimed reversible (D6): rollback prints the reinstall command.

Debian / Ubuntu remove with ``apt-get remove`` (without ``--autoremove``): only the listed names and the packages
that depend on them go; packages left unneeded are listed by the cleanup module, never removed silently.
"""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from fai_linop.core.errors import PlanError
from fai_linop.core.module import Check, Context, ModuleResult
from fai_linop.core.runner import failure_reason
from fai_linop.core.state import COMPLETED, SKIPPED
from fai_linop.debloat.protected import ProtectedSet, broad_command, protected_set
from fai_linop.fonts.manager import package_manager
from fai_linop.package.apt import NONINTERACTIVE, AptProvider, parse_simulation
from fai_linop.package.base import C_ENV, INSTALL_TIMEOUT, Impact, human_size
from fai_linop.security.base import Outcome, SecurityModule, Step

SHOWN = 10  # names written into the one summary line; the full list is in the notes / details


@dataclass
class RemovalStep(Step):
    names: tuple[str, ...] = ()  # the requested names (verify checks they are gone)


@dataclass
class Removal:
    requested: tuple[str, ...] = ()
    argv: tuple[str, ...] = ()
    impact: Impact | None = None
    refused: dict[str, str] = field(default_factory=dict)  # name -> protection reason
    blocked: str = ""  # why the whole removal is refused ("" = allowed)

    @property
    def removed(self) -> tuple[str, ...]:
        if self.impact is not None and self.impact.removed:
            return self.impact.removed
        return self.requested


def remove_argv(ctx: Context, names: Sequence[str]) -> tuple[str, ...]:
    native = package_manager(ctx).native
    if isinstance(native, AptProvider):
        return (*NONINTERACTIVE, "apt-get", "remove", "-y", *names)
    return native.remove_argv(names)


def dependency_impact(ctx: Context, names: Sequence[str]) -> Impact:
    """What removing ``names`` would take with it (read-only dry-run query of the package manager)."""
    native = package_manager(ctx).native
    if not isinstance(native, AptProvider):
        return native.dependency_impact(names)
    res = ctx.runner.run(["apt-get", "-s", "remove", *names], mutating=False, env=C_ENV)
    if not res.ok:
        last = res.stderr.strip().splitlines()[-1] if res.stderr.strip() else f"apt-get: {failure_reason(res)}"
        return Impact(tuple(names), ok=False, message=last)
    removed, freed = parse_simulation(res.stdout)
    return Impact(tuple(names), removed, freed)


def reinstall_command(ctx: Context, names: Sequence[str]) -> str:
    native = package_manager(ctx).native
    argv = native.install_argv(list(names))
    return ("sudo " if native.needs_sudo else "") + shlex.join(argv)


def plan_removal(ctx: Context, names: Sequence[str], protected: ProtectedSet | None = None) -> Removal:
    """Protected names are refused one by one; an unknown or protected-touching impact refuses everything."""
    protected = protected or protected_set(ctx)
    allowed, refused = protected.split(list(names))
    removal = Removal(tuple(allowed), refused=refused)
    if not allowed:
        return removal
    impact = dependency_impact(ctx, allowed)
    removal.impact = impact
    if not impact.ok:
        removal.blocked = f"dependency impact unknown ({impact.message or 'no answer'}): nothing is removed"
        return removal
    hit = {n: protected.why(n) for n in impact.removed if protected.why(n)}
    if hit:
        listed = ", ".join(f"{n} ({reason})" for n, reason in hit.items())
        removal.blocked = f"removing {', '.join(allowed)} would also remove protected packages: {listed}; nothing is removed"
        return removal
    removal.argv = remove_argv(ctx, allowed)
    why = broad_command(removal.argv)
    if why:  # never expected: remove_argv lists names explicitly
        raise PlanError(f"refused broad command ({why}): {' '.join(removal.argv)}")
    return removal


def short_list(names: Sequence[str]) -> str:
    shown = ", ".join(names[:SHOWN])
    return shown + (f" … (+{len(names) - SHOWN} more, see the notes)" if len(names) > SHOWN else "")


def removal_step(ctx: Context, step_id: str, label: str, removal: Removal) -> RemovalStep:
    """One package step: the summary line names what goes; apply re-checks the protected set first."""
    requested = list(removal.requested)
    extra = list(removal.impact.extra) if removal.impact else []
    details = [f"requested: {' '.join(requested)}"]
    if extra:
        details.append(f"also removes (dependency impact): {' '.join(extra)}")
    if removal.impact and removal.impact.freed_bytes is not None:
        details.append(f"frees {human_size(removal.impact.freed_bytes)}")
    reinstall = reinstall_command(ctx, requested)
    details.append(f"recovery: not rolled back automatically (D6); reinstall with: {reinstall}")
    impact_text = f" (+{len(extra)} dependenc{'y' if len(extra) == 1 else 'ies'})" if extra else ""

    def run(ctx: Context, step: Step) -> Outcome:
        protected = protected_set(ctx)
        hit = [n for n in (*requested, *extra) if protected.why(n)]
        why = broad_command(step.argv)
        if hit or why:
            return Outcome(False, f"refused at apply: {why or 'protected: ' + ', '.join(hit)}")
        res = ctx.runner.run(step.argv, sudo=step.sudo, mutating=True, timeout=INSTALL_TIMEOUT)
        return Outcome(res.ok, "" if res.ok else failure_reason(res),
                       {"rc": res.returncode, "removed": list(removal.removed), "reinstall": reinstall})

    return RemovalStep(step_id, f"Remove {label}: {short_list(requested)}{impact_text}", kind="package",
                       reversible=False, argv=removal.argv, sudo=package_manager(ctx).native.needs_sudo,
                       details=details, run=run, names=tuple(requested), removes=tuple(removal.removed))


def add_removal(ctx: Context, plan: Any, step_id: str, label: str, removal: Removal) -> None:
    """Notes for refused names / a blocked removal, else the step + the full list + the recovery note."""
    for name, reason in removal.refused.items():
        plan.notes.append(f"protected, not removed: {name} ({reason})")
    if removal.blocked:
        plan.notes.append(f"{label}: {removal.blocked}")
        return
    if not removal.requested:
        return
    plan.actions.append(removal_step(ctx, step_id, label, removal))
    plan.notes.append(f"{label} to remove: {' '.join(removal.removed)}")
    plan.notes.append(f"recovery: package removals are not rolled back (D6); a filesystem snapshot is taken first when "
                      f"available; reinstall with: {reinstall_command(ctx, removal.requested)}")


def verify_removed(ctx: Context, actions: Sequence[Any]) -> list[Check]:
    """After a real apply: every requested name of a removal step is gone."""
    if ctx.dry_run:
        return []
    names = [n for a in actions for n in getattr(a, "names", ())]
    still = set(package_manager(ctx).native.present_of(names)) if names else set()
    return [Check(f"removed:{n}", n not in still, "still installed" if n in still else "") for n in names]


class RemovalModule(SecurityModule):
    """The ordered step runner of ``security/base.py`` (journal, first failure stops); removals are not undone."""

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        result = super().rollback(ctx, entries)
        removed = [e for e in entries if e.get("module") == self.id and e.get("phase") == "apply"
                   and e.get("status") == COMPLETED and e.get("reinstall") and not e.get("dry_run")]
        if removed:
            result.messages = [m for m in result.messages if "package installs" not in m and "nothing recorded" not in m]
            result.messages += [f"not reinstalled automatically (D6): {' '.join(e.get('removed') or [])} — "
                                f"to get them back: {e['reinstall']}" for e in removed]
            if not result.done and not result.failed:
                result.status = SKIPPED
        return result
