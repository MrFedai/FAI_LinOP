"""GPU drivers module ``gaming.drivers`` (GAM-001, GAM-003…005, GAM-008, GAM-010; brief phase 8).

1. ``detect`` surveys the machine (read-only) and prints the compatibility report (``report.py``) before any
   question: GPUs and their drivers, the recommended driver per GPU on this distro, 32-bit / external sources,
   Vulkan, Secure Boot, ``nvidia_drm.modeset``.
2. Questions, each its OWN yes (``base.approval_question``): one per driver step (NVIDIA / AMD / Intel — a hybrid
   machine gets one per vendor), one per optional / external source a step needs ([multilib], the AUR, RPM Fusion,
   the Debian non-free component), one for the modeset drop-in. A yes counts for this run only: an unattended run
   (`linop apply`) never installs a driver.
3. ``plan``: the provider of this distro (``arch.py`` · ``apt.py`` Debian + Ubuntu · ``fedora.py``) names the
   logical package ids; ``PackageManager.plan_install`` turns them into per-distro names (data/packages.toml),
   skips installed ones (idempotent), reports missing mappings and gates every repository (package/repos.py).
   Repository lines are separate plan lines; the summary ends with what will and will not be done.

Package installs are never claimed reversible (D6); rollback removes the modeset drop-in and rebuilds the
initramfs, and restores pacman.conf when [multilib] was enabled here. Nothing depends on a desktop (D12).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fai_linop.core.module import Action, Check, Context, Plan, Problem, Question
from fai_linop.fonts.manager import distribution, package_manager, unsupported_family
from fai_linop.gaming.apt import DebianDrivers, UbuntuDrivers
from fai_linop.gaming.arch import ArchDrivers
from fai_linop.gaming.base import (
    DriverProvider,
    DriverStep,
    GamingModule,
    approval_question,
    approved,
    drop_enabled_repos,
    gpus,
    read,
    root,
    session_text,
    sys_path,
)
from fai_linop.gaming.fedora import FedoraDrivers
from fai_linop.gaming.modeset import DROPIN, DROPIN_CONTENT, MANUAL, Modeset, check_modeset, initramfs_argv
from fai_linop.gaming.report import Compatibility, compatibility, will_lines
from fai_linop.package import PackageManager
from fai_linop.package.base import unified_diff
from fai_linop.package.repos import enable_actions, repo_for
from fai_linop.security.base import Step

# Explicit registration, most specific first (Ubuntu before Debian).
PROVIDERS: tuple[type[DriverProvider], ...] = (ArchDrivers, UbuntuDrivers, DebianDrivers, FedoraDrivers)
SURVEY = "gaming.survey"  # ctx.facts cache of the read-only survey
INITRAMFS_TIMEOUT = 900.0


def select_drivers(ctx: Context, pm: PackageManager) -> DriverProvider | None:
    for cls in PROVIDERS:
        if cls.supports(pm.column):
            return cls(ctx, pm)
    return None


VENDOR_NAMES = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}  # DriverStep.key -> the short question


def repo_prompt(repo_id: str, ids: list[str]) -> str:
    repo = repo_for(repo_id)
    verb = "Use" if repo_id.startswith("debian-") else "Enable"
    prompt = f"{verb} {repo.title}?"
    return prompt if len(prompt) <= 50 else f"{verb} this extra source?"


def repo_detail(repo_id: str, ids: list[str]) -> str:
    what = f"for {', '.join(ids)}; " if ids else ""
    return f"{repo_for(repo_id).title}: {what}a third-party / optional source, separate from the driver"


@dataclass
class Survey:
    provider: DriverProvider
    steps: list[tuple[str, DriverStep]] = field(default_factory=list)  # (GPU label, step)
    needed: dict[str, list[str]] = field(default_factory=dict)  # step key -> repositories its packages need
    ask_repos: dict[str, list[str]] = field(default_factory=dict)  # repository -> ids that need it (asked)
    modeset: Modeset | None = None
    report: Compatibility = field(default_factory=Compatibility)

    @property
    def nvidia(self) -> bool:
        return any(step.key == "nvidia" for _, step in self.steps)


def survey(ctx: Context, *, fresh: bool = False) -> Survey | None:
    """Read-only look at the machine; None on an unknown distribution family (validate reports it)."""
    cached = ctx.facts.get(SURVEY)
    if isinstance(cached, Survey) and not fresh:
        return cached
    dist = distribution(ctx)
    if dist is None or dist.family is None:
        return None
    pm = package_manager(ctx)
    provider = select_drivers(ctx, pm)
    if provider is None:
        return None
    found = gpus(ctx)
    out = Survey(provider)
    seen: set[str] = set()
    for gpu in found.devices:
        if gpu.vendor not in ("nvidia", "amd", "intel") or gpu.vendor in seen:
            continue
        seen.add(gpu.vendor)
        step = provider.nvidia(gpu, found) if gpu.vendor == "nvidia" else provider.mesa(gpu.vendor)
        blocker = provider.blocker(step) if step.installs else ""
        if blocker:
            step.reason = blocker
        out.steps.append((gpu.label, step))
    for _, step in out.steps:
        if not step.installs:
            continue
        needs: list[str] = []
        for res in pm.resolve(step.ids):
            if res.repo and res.method in ("repo", "aur") and res.repo not in needs:
                needs.append(res.repo)
        out.needed[step.key] = needs
        for repo_id in needs:
            enableable = not repo_id.startswith("debian-")
            if (enableable and not pm.repos.enabled(repo_id)) or repo_id in provider.always_ask:
                ids = [r.id for r in pm.resolve(step.ids) if r.repo == repo_id]
                out.ask_repos.setdefault(repo_id, [])
                out.ask_repos[repo_id] += [i for i in ids if i not in out.ask_repos[repo_id]]
    if out.nvidia:
        out.modeset = check_modeset(root(ctx))
    missing = [r for r in out.ask_repos if not pm.repos.enabled(r)]
    out.report = compatibility(root(ctx), found, out.steps, distro=pm.column, thirty_two_bit=provider.thirty_two_bit(),
                               repos=missing, modeset=out.modeset, session=session_text(ctx))
    ctx.facts[SURVEY] = out
    return out


class DriversModule(GamingModule):
    id = "gaming.drivers"
    title = "Gaming: GPU drivers"
    ask = "Install graphics drivers for gaming"
    summary = "GPU driver and 32-bit libraries, each step after its own yes"
    order = 700
    features = ("GAM-001", "GAM-003", "GAM-004", "GAM-005", "GAM-008", "GAM-010")

    def detect(self, ctx: Context) -> dict[str, Any]:
        found = survey(ctx, fresh=True)
        if found is None:
            return {}
        ctx.log.info("Gaming compatibility report (before anything is installed):")
        for line in found.report.lines:
            ctx.log.info(f"  {line}")
        return {"report": list(found.report.lines), "secure_boot": found.report.secure_boot}

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        problems = unsupported_family(ctx)
        if not problems and survey(ctx) is None:
            problems.append(Problem("no GPU driver knowledge for this distribution"))
        return problems

    def questions(self, ctx: Context) -> list[Question]:
        found = survey(ctx)
        if found is None:
            return []
        sb_note = ("Secure Boot is ON: at the next boot a blue 'Enroll MOK' screen may appear — choose 'Enroll MOK'"
                   " and type the password you set, otherwise the NVIDIA driver does not load (screen stays on the"
                   " fallback driver)") if found.report.secure_boot == "enabled" else ""
        out: list[Question] = [
            approval_question(ctx, step.key, f"Install the {VENDOR_NAMES.get(step.key, step.key)} graphics driver?",
                              detail=step.title + (f". {sb_note}" if sb_note and step.key == "nvidia" else ""))
            for _, step in found.steps if step.installs]
        out += [approval_question(ctx, repo_id, repo_prompt(repo_id, ids), detail=repo_detail(repo_id, ids))
                for repo_id, ids in found.ask_repos.items()]
        if found.modeset is not None and found.modeset.wants_change:
            out.append(approval_question(ctx, "modeset", "Turn on NVIDIA kernel modesetting?",
                                         detail=f"nvidia_drm.modeset=1 in {DROPIN}, initramfs rebuilt; "
                                                "the bootloader is not touched"))
        return out

    # ------------------------------------------------------------------ plan
    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        found = survey(ctx)
        if found is None:
            plan.notes.append("no GPU driver knowledge for this distribution")
            return plan
        pm, provider = found.provider.pm, found.provider
        will: list[str] = []
        wont: list[str] = []
        notes: list[str] = []
        planned: set[str] = set()
        nvidia_planned = nvidia_approved = False  # NVIDIA packages planned now / the NVIDIA step approved
        if not found.steps:
            wont.append("no NVIDIA / AMD / Intel GPU detected: no driver step")
        for _, step in found.steps:
            if not step.installs:
                if step.reason:
                    wont.append(f"{step.title}: {step.reason}")
                continue
            ok, why = approved(ctx, answers, step.key)
            if not ok:
                wont.append(f"{step.title}: {why}")
                continue
            needs = found.needed.get(step.key, [])
            refused = [r for r in needs if r in provider.always_ask and not approved(ctx, answers, r)[0]]
            if refused:
                wont.append(f"{step.title}: {', '.join(repo_for(r).title for r in refused)} not approved")
                continue
            nvidia_approved = nvidia_approved or step.key == "nvidia"
            repos_ok = [r for r in needs if approved(ctx, answers, r)[0]]
            actions = self._companions(plan, pm, provider, repos_ok)
            ids = [i for i in step.ids if i not in planned]
            planned.update(ids)
            pkg = pm.plan_install(ids, approved=repos_ok, module_id=self.id)
            existing = {a.id for a in plan.actions} | {a.id for a in actions}
            for action in pkg.actions:
                if action.id.startswith("repo."):
                    if action.id in existing:
                        continue
                else:
                    action.id = f"{step.key}.{action.id}"
                    action.description = f"{action.description} — {step.title}"
                actions.append(action)
            actions += step.actions
            notes += step.notes + list(pkg.notes)
            if pkg.aur_review:
                notes.append(f"AUR: review the PKGBUILD of {', '.join(pkg.aur_review)} before it is built")
            if any(a.kind == "package" for a in actions):
                will.append(step.title)
                nvidia_planned = nvidia_planned or step.key == "nvidia"
                for action in actions:
                    action.needs_reboot = action.needs_reboot or (step.kernel_module and action.kind == "package")
            elif pkg.report.lines() or pkg.refused_repos:
                wont.append(f"{step.title}: nothing installable (see the notes below)")
            else:
                wont.append(f"{step.title}: already installed")
            plan.actions += actions
        self._modeset(ctx, answers, found, plan, will, wont, nvidia_approved)
        plan.actions = drop_enabled_repos(ctx, plan.actions)
        plan.notes += will_lines(will, wont) + list(dict.fromkeys(notes))
        if found.report.secure_boot == "enabled" and nvidia_planned:
            plan.notes.append("Secure Boot is enabled: sign the NVIDIA module (MOK) or it will not load after reboot")
        return plan

    @staticmethod
    def _companions(plan: Plan, pm: PackageManager, provider: DriverProvider, repos_ok: list[str]) -> list[Action]:
        out: list[Action] = []
        have = {a.id for a in plan.actions}
        for repo_id in repos_ok:
            if pm.repos.enabled(repo_id):
                continue
            for companion in provider.companions.get(repo_id, ()):
                if pm.repos.enabled(companion) or f"repo.{companion}" in have:
                    continue
                out += enable_actions(companion, distro=pm.column, state_dir=pm.state_dir, version=pm.version)
        return out

    def _modeset(self, ctx: Context, answers: dict[str, Any], found: Survey, plan: Plan, will: list[str],
                 wont: list[str], nvidia_approved: bool) -> None:
        state = found.modeset
        if state is None:
            return
        if not state.wants_change:
            wont.append(f"nvidia_drm.modeset: {state.state}, nothing to change")
            return
        nvidia_driver = nvidia_approved or any(g.driver == "nvidia" for g in gpus(ctx).devices)
        if not nvidia_driver:
            wont.append("nvidia_drm.modeset: only relevant once the NVIDIA driver is in use")
            return
        ok, why = approved(ctx, answers, "modeset")
        if not ok:
            wont.append(f"nvidia_drm.modeset drop-in: {why}")
            return
        family = getattr(distribution(ctx), "family", None)
        argv = initramfs_argv(family, ctx.runner)
        if argv is None:
            wont.append(f"nvidia_drm.modeset: no known initramfs tool installed — manual step: {MANUAL}")
            return
        path = sys_path(ctx, DROPIN)
        current = read(path) or ""
        plan.actions += [
            Step("modeset.dropin", f"Write {DROPIN} (options nvidia_drm modeset=1)", kind="file", path=str(path),
                 content=DROPIN_CONTENT, diff=unified_diff(current, DROPIN_CONTENT, DROPIN),
                 details=["owned by FAI_LinOP; rollback removes it"]),
            Step("modeset.initramfs", f"Rebuild the initramfs ({' '.join(argv)})", argv=argv, sudo=True,
                 needs_reboot=True, undo=(argv,), timeout=INITRAMFS_TIMEOUT,
                 details=["rollback rebuilds it again after the drop-in is removed"]),
        ]
        will.append("nvidia_drm.modeset=1 through the FAI_LinOP modprobe drop-in (active after reboot)")

    # ---------------------------------------------------------------- verify
    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        checks: list[Check] = []
        found = survey(ctx)
        for action in plan.actions:
            native = action.id.endswith(".install") and ".flatpak." not in f".{action.id}"
            if action.kind == "package" and native and found is not None:
                names = [d.split(" (")[0] for d in action.details]
                missing = [n for n in names if n not in found.provider.installed(*names)] if names else []
                checks.append(Check(action.id, not missing, "missing: " + ", ".join(missing) if missing else "installed"))
            if action.id == "modeset.dropin":
                content = read(sys_path(ctx, DROPIN))
                checks.append(Check(action.id, content == DROPIN_CONTENT, f"{DROPIN} (active after reboot)"))
        return checks
