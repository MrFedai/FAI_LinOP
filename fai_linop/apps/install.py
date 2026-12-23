"""Applications module ``apps.install`` (M7: APP-001…APP-007, APP-014…APP-019; brief phase 7).

Staged flow (D30): one yes/no → the checklist (the recommended preset + single apps, ``checklist.py``) and one question per
third-party source the selection needs → short summary → one confirmation → apply → answers saved to the profile.
``linop apply`` / ``linop plan`` take the selection from the profile (``packages.groups`` + ``packages.extra`` +
``packages.custom_file``) without a question.

Plan: the selected apps' logical ids + the custom list, de-duplicated and sorted (APP-018), go through
``PackageManager.plan_install`` (data/packages.toml: one source of per-distro names; installed packages skipped;
unavailable / unknown reported; AUR, multilib, PPA, COPR and the Flathub remote only when approved — Flathub is
asked once, D38 g; without the yes the Flatpak apps are skipped and reported, native installs go on).
The summary adds sizes the provider reports (APP-017) and, with ``-v``, each package's dependencies.
Apply: one batch per native / AUR source; when a batch fails, every package of it is retried alone so one broken
package never hides the others (v3.1.0 lesson 3.3, APP-019). Flatpaks are installed one command each, so the progress
bar (it counts packages) moves during long downloads. Services follow a successful native install (APP-015).
Package installs are never claimed to be rolled back (D6); rollback disables the services this module enabled.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from fai_linop.apps.catalog import PRESETS, AppCatalog, Selection, dedupe, read_custom_list
from fai_linop.apps.checklist import Checklist, inventory
from fai_linop.apps.services import ServiceAction, is_enabled, plan_services, rollback_services, run_service
from fai_linop.core.module import Action, Check, Context, Module, ModuleResult, Plan, Problem, Question
from fai_linop.core.profile import APPROVED_KEY, APPROVED_SECTION, DECLINED_FACT, Profile, approved_repos
from fai_linop.core.runner import Result, failure_reason
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED, STARTED
from fai_linop.fonts.manager import package_manager, unsupported_family
from fai_linop.package import FLATHUB_YES, PackageManager
from fai_linop.package.base import (
    INSTALL_TIMEOUT,
    PackageProvider,
    close_status,
    human_size,
    left_out,
    progress_parser,
    run_actions,
)
from fai_linop.package.drivers import NOT_INSTALLED, graphics_driver
from fai_linop.package.flatpak import UNREACHABLE_NOTE
from fai_linop.security.blackarch import blackarch_active, cyber_skipped
from fai_linop.ui.progress import Feed, follow

MODULE_ID = APPROVED_SECTION  # [apps.install] approved_repos: third-party sources the user allowed (asked once)
SOURCE_OF = {"repo.flathub": "flathub"}  # repository Action → source whose install Action depends on it
INSTALL_SOURCE = {"aur.install": "aur", "flatpak.install": "flathub"}


@dataclass(frozen=True)
class PickerQuestion(Question):
    """A question answered by the module's own rich checklist (ConsoleUI calls ``picker(console, stream, default)``).
    Unattended runs never call it: they take the saved answer (D30)."""

    picker: Callable[[Any, Any, Any], Any] | None = field(default=None, compare=False)


def saved_selection(profile: Profile) -> bool:
    """The profile already holds an application selection (``packages.groups`` or ``packages.extra``)."""
    return any(profile.get("packages", key) is not None for key in ("groups", "extra"))


def default_extra(profile: Profile, catalog: AppCatalog | None = None) -> list[str]:
    """``packages.extra``; with no saved selection yet, plus the apps marked ``default = true`` in data/apps.toml
    (ticked, still removable, never base). A saved selection wins."""
    extra = [str(e) for e in profile.setting("packages", "extra")]
    if not saved_selection(profile):
        catalog = catalog or AppCatalog.load()
        extra += [a.id for a in catalog.apps.values() if a.default and a.id not in extra]
    return extra


class _Session:
    """One interactive selection: the checklist answers ``groups``; ``extra`` is derived from the same screen."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.extra: list[str] | None = None

    def pick(self, console: Any, stream: Any, default: Any) -> list[str]:
        ctx = self.ctx
        catalog = AppCatalog.load()
        groups = list(default) if isinstance(default, list) else ctx.profile.setting("packages", "groups")
        selection = Selection.from_profile(catalog, groups, default_extra(ctx.profile, catalog))
        checklist = Checklist(catalog, selection, package_manager(ctx), console, stream)
        checklist.run()
        previous = approved_repos(ctx.profile)
        approved = checklist.approve(previous, ctx.facts.setdefault(DECLINED_FACT, set()))
        if approved != previous:  # saved with the module's answers (D30)
            ctx.profile.set(MODULE_ID, APPROVED_KEY, approved)
        groups, self.extra = selection.to_profile(catalog)
        return groups

    def derived_extra(self, console: Any, stream: Any, default: Any) -> list[str]:
        if self.extra is not None:
            return self.extra
        return list(default) if isinstance(default, list) else []


def install_names(action: Action, provider: PackageProvider) -> list[str]:
    """The package names of a provider's batch install Action (its argv after the fixed command prefix)."""
    prefix = provider.install_argv([])
    return list(action.argv[len(prefix):]) if tuple(action.argv[:len(prefix)]) == tuple(prefix) else []


def providers_of(pm: PackageManager) -> dict[str, PackageProvider]:
    out: dict[str, PackageProvider] = {f"{pm.native.name}.install": pm.native, "flatpak.install": pm.flatpak}
    if pm.aur is not None:
        out["aur.install"] = pm.aur
    return out


class AppsModule(Module):
    id = MODULE_ID
    title = "Applications"
    ask = "Install applications"
    summary = "pick by category; recommended apps are marked"
    menu = "apps"
    order = 150  # early: later modules clone with git / curl from the base apps
    features = ("APP-001", "APP-002", "APP-003", "APP-004", "APP-005", "APP-006", "APP-007",
                "APP-014", "APP-015", "APP-016", "APP-017", "APP-018", "APP-019")

    @property
    def profile_section(self) -> str:
        return "packages"

    # ------------------------------------------------------------ questions
    def questions(self, ctx: Context) -> list[Question]:
        session = _Session(ctx)
        p = ctx.profile
        return [
            PickerQuestion("groups", "Pick applications", kind="checklist",
                           default=p.setting("packages", "groups"), picker=session.pick),
            PickerQuestion("extra", "Pick single applications", kind="derived",
                           default=default_extra(p), picker=session.derived_extra),
        ]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        problems = unsupported_family(ctx)
        problems += [Problem(f"data/apps.toml: {p}") for p in AppCatalog.load().problems()]
        return problems

    # ----------------------------------------------------------------- plan
    def selection(self, ctx: Context, answers: dict[str, Any], catalog: AppCatalog) -> Selection:
        groups = answers.get("groups")
        extra = answers.get("extra")
        groups = groups if isinstance(groups, list) else ctx.profile.setting("packages", "groups")
        extra = extra if isinstance(extra, list) else default_extra(ctx.profile, catalog)
        return Selection.from_profile(catalog, groups, extra)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        catalog = AppCatalog.load()
        pm = package_manager(ctx)
        sel = self.selection(ctx, answers, catalog)
        skipped = self._skip_cyber(ctx, pm, sel, catalog)
        custom = read_custom_list(ctx.profile.setting("packages", "custom_file"), catalog.packages,
                                  base_dir=ctx.profile.path.parent)
        # a graphics driver in the owner's own lists is never installed; the profile line stays (D38, V28)
        drivers = [i for i in sel.loose if graphics_driver(i, catalog.packages)]
        sel.loose = [i for i in sel.loose if i not in drivers]
        drivers = dedupe([*drivers, *custom.drivers])
        # apps this distro does not package are not offered (owner 2026-11-29): left out of the queue, log file only
        states = inventory(catalog, pm)
        absent = sorted(a for a in sel.apps if a in states and states[a].not_packaged)
        keep = {p for a in sel.apps if a not in absent for p in catalog.apps[a].packages} if absent else set()
        dropped = {p for a in absent for p in catalog.apps[a].packages} - keep
        if absent:
            ctx.log.record("info", f"not packaged on {pm.column}, not installed: {', '.join(absent)}", apps=absent)
        queue = sorted((set(sel.queue(catalog)) - dropped) | set(custom.ids))  # APP-018: duplicates removed
        pkg = pm.plan_install(queue, custom=custom.names, approved=approved_repos(ctx.profile), module_id=self.id)
        plan = Plan(self.id, list(pkg.actions))
        providers = providers_of(pm)
        planned = {n for a in plan.actions if a.id in providers for n in install_names(a, providers[a.id])}

        resolutions = {a.id: pm.resolve(a.packages) for a in catalog.apps.values() if a.id in sel.apps}
        native = dedupe(r.name for rs in resolutions.values() for r in rs if r.method in ("repo", "aur", "ppa", "copr"))
        native += [n for n in pm.native_names(sel.loose + custom.ids) if n not in native]
        installed = pm.native.installed(native) if native else set()
        flats = dedupe(r.name for rs in resolutions.values() for r in rs if r.method == "flatpak")
        installed_flat = pm.flatpak.installed(flats) if flats else set()

        groups, singles = sel.to_profile(catalog)
        groups = [g for g in groups if g in PRESETS]  # former preset names are kept in the profile, ignored here
        plan.notes.append(
            f"{len(sel.apps) - len(absent)} app(s) selected (presets: {', '.join(groups)}; {len(singles)} single), "
            f"{len(queue) + len(custom.names)} package(s) in the queue, "
            f"{len(installed) + len(installed_flat)} already installed (skipped)")
        if sel.legacy:
            plan.notes.append(f"{', '.join(sel.legacy)}: former presets, ignored — pick apps in the list")
        if skipped:
            plan.notes.append(f"cyber tools skipped: BlackArch full is selected and carries these tools (APP-004): "
                              f"{', '.join(skipped)}")
        elif pm.family == "arch" and cyber_skipped(ctx.profile) and set(catalog.preset("cyber")) & set(sel.apps):
            plan.notes.append("BlackArch not active — cyber tools installed from the repositories")
        plan.told = [f"{name}: {NOT_INSTALLED}" for name in drivers]
        plan.notes += plan.told
        plan.notes += custom.notes + [n for n in pkg.notes if not n.startswith(FLATHUB_YES)]
        later = getattr(pm, "flathub_later", False)  # overview flow: its own Flathub question names the packages (V431 #1)
        if "flathub" in pkg.refused_repos and not later:  # this module asks the Flathub question: said once
            flat = [n.removesuffix(" (flathub)") for n in pkg.report.needs_repo if n.endswith(" (flathub)")]
            plan.notes.append(f"skipped: Flathub not approved — {', '.join(flat)}")
        if [r for r in pkg.refused_repos if not (later and r == "flathub")]:
            plan.notes.append("choose 'Applications' in the menu to allow a source (asked once, saved in the profile)")
        plan.notes += self._sizes(plan, providers)
        if pm.flatpak.unreachable:
            plan.notes.append(UNREACHABLE_NOTE)
        if ctx.verbose:
            self._dependencies(plan, pm)

        services, notes = plan_services(ctx.runner, [(catalog.apps[i], rs) for i, rs in resolutions.items()],
                                        will_install=planned, installed=installed)
        plan.actions += services
        plan.notes += notes
        return plan

    @staticmethod
    def _skip_cyber(ctx: Context, pm: PackageManager, sel: Selection, catalog: AppCatalog) -> list[str]:
        """APP-004 (package review #11): with BlackArch full on Arch, the cyber group's apps are left to BlackArch —
        only when BlackArch is really active (a missing pin or a failed download must not lose the tools)."""
        if pm.family != "arch" or not cyber_skipped(ctx.profile) or not blackarch_active(ctx, pm.repos.pacman_conf):
            return []
        cyber = [a for a in catalog.preset("cyber") if a in sel.apps]
        sel.apps.difference_update(cyber)
        return cyber

    @staticmethod
    def _sizes(plan: Plan, providers: dict[str, PackageProvider]) -> list[str]:
        """APP-017: download / installed size per package and in total, when the provider can tell."""
        count = known = download = size = 0
        for action in plan.actions:
            provider = providers.get(action.id)
            if provider is None:
                continue
            names = install_names(action, provider)
            count += len(names)
            sizes = provider.sizes(names) if names else {}
            for name in names:
                dl, inst = sizes.get(name, (None, None))
                if dl is None and inst is None:
                    continue
                known += 1
                download += dl or 0
                size += inst or 0
                action.details.append(f"size {name}: {human_size(dl)} download, {human_size(inst)} installed")
        if not count:
            return []
        if not known:
            return [f"size: the package managers do not report sizes for these {count} package(s)"]
        rest = f" (not reported for {count - known})" if known < count else ""
        return [f"size: {human_size(download)} download, {human_size(size)} installed for {known} of {count} "
                f"package(s){rest}"]

    @staticmethod
    def _dependencies(plan: Plan, pm: PackageManager) -> None:
        """Dependency review (-v): what each native package pulls in, as the package manager reports it."""
        for action in plan.actions:
            if action.id != f"{pm.native.name}.install":
                continue
            for name in install_names(action, pm.native):
                info = pm.native.info(name)
                if info is not None and info.depends:
                    action.details.append(f"{name} depends on: {' '.join(info.depends)}")

    # ---------------------------------------------------------------- apply
    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        pm = package_manager(ctx)
        providers = providers_of(pm)
        result = ModuleResult(self.id)
        failed_packages: set[str] = set()
        failed_sources: set[str] = set()
        total = sum(len(install_names(a, providers[a.id])) for a in plan.actions if a.id in providers)
        # one bar for the whole step: "3/9 <package>" + the package manager's own phase / percent (v4.3.2 K-4)
        with follow(ctx.log.console, "Installing", total=total,
                    show=not ctx.dry_run and total > 0) as bar:
            for action in plan.actions:
                bar.advance(0, where=action.id)
                self._step(ctx, action, providers, result, failed_packages, failed_sources, bar)
        if any(d in providers or d.split(":", 1)[0] in providers for d in result.done):
            result.messages.append("package installs are not rolled back automatically (D6)")
        # the package count is the note on the module's row ("Applications — 3 installed", v4.3.2 K-3), not a line
        # of its own per package manager (those stay in the log file)
        installed = sum(len(install_names(a, providers[a.id])) for a in plan.actions
                        if a.id in providers and a.id in result.done)
        installed += sum(1 for d in result.done if ":" in d and d.split(":", 1)[0] in providers)
        if installed:
            result.note = f"would install {installed}" if ctx.dry_run else f"{installed} installed"
        close_status(result)
        return result

    def _step(self, ctx: Context, action: Action, providers: dict[str, PackageProvider], result: ModuleResult,
              failed_packages: set[str], failed_sources: set[str], bar: Feed) -> None:
        source = self._source(action)
        if isinstance(action, ServiceAction):
            ok = run_service(ctx, self.id, action, failed_packages)
            if ok is None:
                result.messages.append(f"{action.unit}: not enabled (a package it needs was not installed)")
            else:
                (result.done if ok else result.failed).append(action.id)
            return
        if source and source in failed_sources:
            ctx.journal.record(self.id, action.id, SKIPPED, kind=action.kind, phase="apply",
                               message=f"{source} could not be set up")
            result.messages.append(f"{action.id}: not run because setting up {source} failed")
            if action.id in providers:
                bar.advance(len(install_names(action, providers[action.id])))
            return
        provider = providers.get(action.id)
        if provider is not None:
            names = install_names(action, provider)
            nothing_left = left_out(ctx, self.id, action, result)  # V9: a PKGBUILD changed since its review
            refused = set(names) - set(install_names(action, provider))
            failed_packages.update(refused)  # a service that needs one of them is not enabled
            bar.advance(len(refused))
            if not nothing_left:
                self._install(ctx, action, provider, result, failed_packages, bar)
            return
        sub = run_actions(ctx, self.id, [action])  # repository / AUR bootstrap / backed-up file steps
        result.done += sub.done
        result.failed += sub.failed
        if sub.failed:
            result.messages.append(f"{action.id}: failed")
            if source:
                failed_sources.add(source)
        else:
            result.messages += sub.messages  # the helper's own build left out (its PKGBUILD changed, V9)

    @staticmethod
    def _source(action: Action) -> str:
        if action.id in INSTALL_SOURCE:
            return INSTALL_SOURCE[action.id]
        if action.id.startswith("aur."):  # helper bootstrap (aur.prereqs, aur.clone, aur.build …)
            return "aur"
        return SOURCE_OF.get(action.id, "")

    def _install(self, ctx: Context, action: Action, provider: PackageProvider, result: ModuleResult,
                 failed_packages: set[str], bar: Feed) -> None:
        """Native / AUR: one batch; on failure every package alone, each with its own result (APP-019).
        Flatpak: always one by one (a dry run keeps showing the one planned command)."""
        names = install_names(action, provider)
        log = ctx.log
        ctx.journal.record(self.id, action.id, STARTED, kind="package", phase="apply", reversible=False,
                           packages=names)
        if provider.name == "flatpak" and len(names) > 1 and not ctx.dry_run:
            self._install_each(ctx, action, provider, names, result, failed_packages, bar)
            return
        bar.advance(0, where=names[0] if len(names) == 1 else f"{provider.name}: {len(names)} packages")
        res = ctx.runner.run(action.argv, sudo=action.sudo, mutating=True, timeout=INSTALL_TIMEOUT,
                             on_line=bar.handler(progress_parser(action.argv)))
        ctx.journal.record(self.id, action.id, COMPLETED if res.ok else FAILED, kind="package", phase="apply",
                           rc=res.returncode, dry_run=ctx.dry_run or None)
        if res.ok:
            bar.advance(len(names))
            result.done.append(action.id)
            # the count goes on the module's row (v4.3.2 K-3): this line only in the log file and with -v
            if ctx.dry_run:  # nothing was installed: never "installed" for it (v4.1.1 406)
                log.debug(f"{provider.name}: would install {len(names)} package(s)")
            else:
                log.debug(f"{provider.name}: {len(names)} package(s) installed")
            log.debug(f"{provider.name}: {' '.join(names)}")
            return
        log.warning(f"{provider.name}: batch install failed ({failure_reason(res)}); "
                    "retrying package by package")
        lost: list[str] = []
        for number, name in enumerate(names, start=1):
            # the failed batch may have taken long: an AUR package's PKGBUILD is compared again (V9)
            single = replace(action, id=f"{action.id}:{name}", argv=provider.install_argv([name]))
            if left_out(ctx, self.id, single, result):
                failed_packages.add(name)
                bar.advance(1)
                continue
            one = self._install_one(ctx, action, provider, name, "retry", bar)
            if one.ok:
                result.done.append(f"{action.id}:{name}")
                log.debug(f"  [{number}/{len(names)}] {name}: installed")
            else:
                result.failed.append(f"{action.id}:{name}")
                failed_packages.add(name)
                lost.append(name)
                log.error(f"  [{number}/{len(names)}] {name}: failed ({failure_reason(one)})", one_line=True)
        if lost:
            result.messages.append(f"{provider.name}: not installed: {', '.join(lost)}")

    def _install_each(self, ctx: Context, action: Action, provider: PackageProvider, names: list[str],
                      result: ModuleResult, failed_packages: set[str], bar: Feed) -> None:
        """One command per package; a failed one never stops the rest (APP-019)."""
        log = ctx.log
        done: list[str] = []
        lost: list[str] = []
        rc = 0
        for number, name in enumerate(names, start=1):
            one = self._install_one(ctx, action, provider, name, "apply", bar)
            if one.ok:
                done.append(name)
            else:
                lost.append(name)
                rc = rc or one.returncode
                log.error(f"  [{number}/{len(names)}] {name}: failed ({failure_reason(one)})", one_line=True)
        ctx.journal.record(self.id, action.id, FAILED if lost else COMPLETED, kind="package", phase="apply", rc=rc)
        if done:  # the count is the module row's note (v4.3.2 K-3)
            log.debug(f"{provider.name}: {len(done)} package(s) installed")
            log.debug(f"{provider.name}: {' '.join(done)}")
        if not lost:
            result.done.append(action.id)
            return
        result.done += [f"{action.id}:{n}" for n in done]
        result.failed += [f"{action.id}:{n}" for n in lost]
        failed_packages.update(lost)
        result.messages.append(f"{provider.name}: not installed: {', '.join(lost)}")

    def _install_one(self, ctx: Context, action: Action, provider: PackageProvider, name: str, phase: str,
                     bar: Feed) -> Result:
        """Install one package: journalled, named next to the bar, the bar moves by one."""
        step = f"{action.id}:{name}"
        bar.advance(0, where=name)
        ctx.journal.record(self.id, step, STARTED, kind="package", phase=phase, reversible=False, package=name)
        argv = provider.install_argv([name])
        res = ctx.runner.run(argv, sudo=action.sudo, mutating=True, timeout=INSTALL_TIMEOUT,
                             on_line=bar.handler(progress_parser(argv)))
        ctx.journal.record(self.id, step, COMPLETED if res.ok else FAILED, kind="package", phase=phase,
                           package=name, rc=res.returncode)
        bar.advance(1)
        return res

    # --------------------------------------------------------------- verify
    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        providers = providers_of(package_manager(ctx))
        checks: list[Check] = []
        for action in plan.actions:
            provider = providers.get(action.id)
            if provider is not None:
                names = install_names(action, provider)
                have = provider.installed(names) if names else set()
                missing = [n for n in names if n not in have]
                checks.append(Check(f"installed:{provider.name}", not missing,
                                    f"missing: {' '.join(missing)}" if missing else f"{len(names)} package(s)"))
            elif isinstance(action, ServiceAction):
                checks.append(Check(f"service:{action.unit}", is_enabled(ctx.runner, action.unit)))
        return checks

    # ------------------------------------------------------------- rollback
    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        result = ModuleResult(self.id)
        rollback_services(ctx, self.id, entries, result)
        result.messages.append("package installs are not rolled back (D6)")
        if result.failed:
            result.status = FAILED if not result.done else "partial"
        elif not result.done:
            result.status = SKIPPED
        return result
