"""Package domain (M3): provider selection (SYS-008) and the planner modules use to install / remove packages.

``select_provider(family, runner, distro_id)`` picks the native provider from an explicit list (no ``if OS ==``
chains): ``family`` ∈ {"arch", "debian", "fedora"} comes from detection (M2); ``distro_id == "ubuntu"`` selects the
Ubuntu variant of the one apt provider (D4).

``PackageManager`` turns logical ids (data/packages.toml) into a plan:
native repo installs (one batch), AUR installs (every AUR step carries its PKGBUILD review, K-201), Flathub installs labelled "Flatpak" (D22),
and third-party repositories as separate, approval-gated lines (repos.py). The Flathub remote is added only after
the one shared yes (D38 g: ``approvals`` reads the profile's ``[apps.install] approved_repos``); without it the
Flatpak packages are reported as needing that yes. Installed packages are skipped
(idempotent); unknown / unavailable ids and names missing from the repositories are reported, never guessed.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fai_linop.core.errors import UnsupportedSystem
from fai_linop.core.module import Action, Context, ModuleResult, Plan
from fai_linop.core.runner import CommandRunner
from fai_linop.core.state import Paths
from fai_linop.package.apt import AptProvider, UbuntuAptProvider
from fai_linop.package.aur import AurProvider
from fai_linop.package.base import FAMILIES, PackageProvider, Report, run_actions
from fai_linop.package.dnf import DnfProvider
from fai_linop.package.flatpak import FlatpakProvider
from fai_linop.package.mapping import Catalog, Resolution, column_for
from fai_linop.package.pacman import PacmanProvider
from fai_linop.package.repos import RepoState, gate, repo_for

# Explicit registration, most specific first (Ubuntu before generic Debian).
NATIVE_PROVIDERS: tuple[type[PackageProvider], ...] = (PacmanProvider, UbuntuAptProvider, AptProvider, DnfProvider)
# SYS-044 (v2.5: bc git base-devel reflector / build-essential). bc is no longer needed (registry, M0) and stays
# in the table only as a mapped name; reflector is added on Arch.
BASE_IDS = ("git", "base-devel")
FLATHUB = "flathub"  # the one shared approval (D38 g)
FLATHUB_YES = "Flatpak needs your yes to Flathub"  # the note when that yes is missing


def select_provider(family: str, runner: CommandRunner, distro_id: str | None = None) -> PackageProvider:
    facts = {"family": family, "distro_id": distro_id}
    for cls in NATIVE_PROVIDERS:
        if cls.supports(facts):
            return cls(runner)
    raise UnsupportedSystem(f"no package provider for family '{family}' (supported: {', '.join(FAMILIES)})")


def register_providers(registry: Any, runner: CommandRunner) -> None:
    """Add the native providers to the core registry (``registry.select_provider("package", facts)``)."""
    for cls in NATIVE_PROVIDERS:
        registry.register_provider("package", cls(runner))


@dataclass
class PackagePlan(Plan):
    report: Report = field(default_factory=Report)
    aur_review: list[str] = field(default_factory=list)  # PKGBUILDs to show before the AUR install
    refused_repos: list[str] = field(default_factory=list)  # ask the user, then plan again with them approved


class PackageManager:
    def __init__(
        self,
        runner: CommandRunner,
        family: str,
        *,
        distro_id: str | None = None,
        version: str | None = None,
        catalog: Catalog | None = None,
        aur_helper: str = "yay",
        aur_commit: str = "",
        flatpak_fallback: bool = True,
        state_dir: Path | None = None,
        repo_state: RepoState | None = None,
        approvals: Callable[[], Collection[str]] | None = None,
    ) -> None:
        self.runner = runner
        self.family = family
        self.column = column_for(family, distro_id)
        self.version = version
        self.catalog = catalog or Catalog.load()
        self.native = select_provider(family, runner, distro_id)
        self.flatpak = FlatpakProvider(runner)
        helper = AurProvider.detect_helper(runner, aur_helper) or aur_helper if family == "arch" else ""
        self.aur = AurProvider(runner, helper) if family == "arch" else None
        self.aur_commit = aur_commit
        self.flatpak_fallback = flatpak_fallback
        self.state_dir = state_dir or Paths.from_env().state_dir
        self.repos = repo_state or RepoState(runner)
        self.approvals = approvals  # D38 g: the sources the user allowed once, read at plan time (shared yes)
        # D39: module id -> package ids whose Flatpak waits for that yes; the overview flow asks once, before its
        # ONE confirmation, for every module of the run (core/flow.py reads it; core never imports this package)
        self.flathub_wanted: dict[str, list[str]] = {}
        # True in the overview flow: its question names the waiting packages itself, so the plan notes do not say
        # "needs your yes" / "not approved" for Flathub a second time (V431 #1); staged / batch flows keep them
        self.flathub_later = False

    # ------------------------------------------------------------ resolve
    def resolve(self, ids: Iterable[str]) -> list[Resolution]:
        return self.catalog.resolve_all(ids, self.column, self.version)

    def native_names(self, ids: Iterable[str]) -> list[str]:
        """Native package names of the ids that install from the distro repositories (for detection)."""
        return [r.name for r in self.resolve(ids) if r.method in ("repo", "ppa", "copr")]

    # ------------------------------------------------------------ install
    def plan_install(self, ids: Iterable[str] = (), *, custom: Sequence[str] = (), approved: Collection[str] = (),
                     module_id: str = "packages") -> PackagePlan:
        """A missing Flathub remote is added only when "flathub" is in ``approved`` or in the shared ``approvals``
        (D38 g, one yes for every module); the D22 ``flatpak_fallback`` setting alone never adds it."""
        plan = PackagePlan(module_id)
        report = plan.report
        native: list[tuple[str, str, str]] = []  # (id, name, required repo)
        aur: list[str] = []
        flat: list[str] = []
        flat_ids: list[str] = []  # the package id of each Flatpak, named by the Flathub question (D39)
        for r in self.resolve(ids):
            if r.method == "unknown":
                report.unknown.append(f"{r.id}: {r.reason}")
            elif r.method == "unavailable":
                if r.fallback and self.flatpak_fallback:
                    flat.append(r.fallback)
                    flat_ids.append(r.id)
                    report.flatpak.append(f"{r.id} → {r.fallback} ({r.reason})")
                else:
                    report.unavailable.append(f"{r.id} on {self.column}: {r.reason}")
            elif r.method == "flatpak":
                flat.append(r.name)
                flat_ids.append(r.id)
            elif r.method == "aur":
                aur.append(r.name)
            else:
                native.append((r.id, r.name, r.repo))

        # names the repositories do not offer: Flathub fallback (D22) or a report — never an AUR guess (SYS-040)
        checkable = [n for _, n, repo in native if not repo or self.repos.enabled(repo)]
        offered = self.native.available(checkable) if checkable else set()
        unchecked = self.native.query_failure if checkable else ""
        check_notes = [f"could not check the {self.column} repositories: {unchecked}"] if unchecked else []
        kept: list[tuple[str, str, str]] = []
        for pid, name, repo in native:
            if unchecked and name in checkable:  # neither "not in the repositories" nor a Flathub fallback (#101)
                continue
            if name in checkable and name not in offered:
                fallback = self.catalog.packages[pid].flatpak if pid in self.catalog else ""
                if fallback and self.flatpak_fallback:
                    flat.append(fallback)
                    flat_ids.append(pid)
                    report.flatpak.append(f"{pid} → {fallback} ({name} is not in the {self.column} repositories)")
                else:
                    report.unavailable.append(f"{pid}: {name} is not in the {self.column} repositories")
                continue
            kept.append((pid, name, repo))
        custom_offered = self.native.available(list(custom)) if custom else set()
        custom_unchecked = self.native.query_failure if custom else ""
        if custom_unchecked and not unchecked:
            check_notes = [f"could not check the {self.column} repositories: {custom_unchecked}"]
        for name in custom:
            if custom_unchecked:
                continue
            if name in custom_offered:
                kept.append((name, name, ""))
            else:
                report.unknown.append(f"{name}: not in the {self.column} repositories (custom list; not sent to the AUR)")

        if self.aur and aur:  # installed ones need neither the helper nor the AUR (pacman's local database knows them)
            aur = self.aur.missing(aur)

        # third-party / optional repositories: separate lines, only with approval (SYS-041)
        shared = set(self.approvals()) if self.approvals is not None else set()
        allowed = set(approved) | ({FLATHUB} & shared)
        needed = [repo for _, _, repo in kept if repo] + (["aur"] if aur else []) + ([FLATHUB] if flat else [])
        gated = gate(needed, allowed, self.repos, distro=self.column, state_dir=self.state_dir, version=self.version,
                     aur_helper=self.aur.helper if self.aur else "yay", aur_commit=self.aur_commit)
        plan.refused_repos = gated.refused
        refused = set(gated.refused)
        for pid, name, repo in kept:
            if repo in refused:
                report.needs_repo.append(f"{pid} ({repo})")
        if "aur" in refused:
            report.needs_repo += [f"{n} (aur)" for n in aur]
            aur = []
        if FLATHUB in refused:
            if not self.flathub_later:
                report.needs_repo += [f"{n} (flathub)" for n in flat]
                gated.messages.append(f"{FLATHUB_YES} (asked once in Applications): {', '.join(flat)}")
            wanted = self.flathub_wanted.setdefault(module_id, [])
            wanted += [i for i in dict.fromkeys(flat_ids) if i not in wanted]
            flat = []
        native_names = [name for _, name, repo in kept if repo not in refused]
        flatpak_pkg: list[str] = []
        if flat and not self.flatpak.present():
            flatpak_pkg = self.native_names(["flatpak"])
            native_names += flatpak_pkg

        # flatpak itself comes with the native step, so the Flathub remote can only follow it (v4.1.2 #2)
        late = [a for a in gated.actions if a.id == "repo.flathub"] if flatpak_pkg else []
        plan.actions += [a for a in gated.actions if a not in late]
        actions: list[Action | None] = [
            self.native.install_action(native_names),
            *late,
            self.aur.install_action(aur, label="AUR") if self.aur and aur else None,
            self.flatpak.install_action(flat, label="Flatpak") if flat else None,
        ]
        plan.actions += [a for a in actions if a is not None]
        if self.aur and aur:
            plan.aur_review = list(aur)
        self._review_aur(plan)
        lines = report.lines() + gated.messages + check_notes
        if FLATHUB in refused:  # one note says it ("Flatpak needs your yes to Flathub …"), not three (v4.1.1 406)
            flathub = repo_for(FLATHUB).title
            lines = [n for n in lines if not n.endswith(f" ({FLATHUB})") and not n.startswith(flathub)]
        plan.notes += lines
        return plan

    def _review_aur(self, plan: PackagePlan) -> None:
        """K-201: every AUR step (helper bootstrap ``aur.*`` and ``aur.install``) carries one review: the staged
        flow prints the PKGBUILDs and asks ``AurProvider.review_question`` (default no); a "no" or a batch run
        leaves these steps out and reports them. The PKGBUILD is compared again right before a build (V9)."""
        steps = [a for a in plan.actions if a.id.startswith("aur.")]
        if not steps or self.aur is None:
            return
        bootstrap = any(a.id == "aur.build" for a in steps)  # repos.enable_actions("aur") builds <helper>-bin
        helper_pkg = f"{self.aur.helper}-bin" if bootstrap else ""
        review = self.aur.review(plan.aur_review, bootstrap=helper_pkg, commit=self.aur_commit if bootstrap else "",
                                 owner=plan.module_id)
        for action in steps:
            action.review = review

    # ------------------------------------------------------------- remove
    def plan_remove(self, ids: Iterable[str] = (), *, names: Sequence[str] = (),
                    module_id: str = "packages") -> PackagePlan:
        """Remove installed packages only; each line shows the dependency impact (what else goes, space freed)."""
        plan = PackagePlan(module_id)
        native, aur, flat = list(names), [], []
        for r in self.resolve(ids):
            if r.method in ("repo", "ppa", "copr"):
                native.append(r.name)
            elif r.method == "aur":
                aur.append(r.name)
            elif r.method == "flatpak":
                flat.append(r.name)
            elif r.method == "unknown":
                plan.report.unknown.append(f"{r.id}: {r.reason}")
            else:
                plan.report.unavailable.append(f"{r.id} on {self.column}: {r.reason}")
        native += aur  # AUR packages are removed through pacman
        actions = [self.native.remove_action(native), self.flatpak.remove_action(flat) if flat else None]
        plan.actions += [a for a in actions if a is not None]
        plan.notes += plan.report.lines()
        return plan

    # ------------------------------------------------------- cache, upgrade
    def plan_clean(self, keep: int = 2, *, module_id: str = "packages") -> PackagePlan:
        plan = PackagePlan(module_id)
        action = self.native.clean_cache_action(keep)
        if action is None and isinstance(self.native, PacmanProvider):
            plan.notes.append("paccache (pacman-contrib) is not installed: cache not cleaned (pacman -Scc is never used)")
        actions = [action, self.flatpak.clean_cache_action(keep) if self.flatpak.present() else None]
        plan.actions += [a for a in actions if a is not None]
        return plan

    def plan_upgrade(self, *, module_id: str = "packages") -> PackagePlan:
        plan = PackagePlan(module_id, [self.native.upgrade_action()])
        if self.aur and self.aur.present():
            plan.actions.append(self.aur.upgrade_action())
        if self.flatpak.present():
            plan.actions.append(self.flatpak.upgrade_action())
        return plan

    def plan_base(self, *, module_id: str = "system.base") -> PackagePlan:
        """SYS-044: build prerequisites + full upgrade. Arch: ``-Syu`` first (no install on a stale database)."""
        ids = list(BASE_IDS) + (["reflector"] if self.family == "arch" else [])
        install = self.plan_install(ids, module_id=module_id)
        plan = PackagePlan(module_id, notes=install.notes, report=install.report)
        if self.family == "arch":
            plan.actions = [self.native.upgrade_action(), *install.actions]
        else:
            plan.actions = [self.native.refresh_action(), *install.actions, self.native.upgrade_action()]
        return plan

    # -------------------------------------------------------------- apply
    @staticmethod
    def apply(ctx: Context, plan: Plan) -> ModuleResult:
        result = run_actions(ctx, plan.module_id, plan.actions)
        if any(a.kind == "package" and a.id.endswith(".install") for a in plan.actions if a.id in result.done):
            result.messages.append("package installs are not rolled back automatically (D6)")
        return result
