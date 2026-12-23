"""Missing-driver module ``hardware.drivers`` (SYS-052; D38 b, v4.1.0 1.3).

FAI_LinOP never installs, changes or removes a driver (D38 a) — with one exception: a device with no kernel driver
bound, or whose firmware failed to load, gets the package that fixes it from the distribution's OWN repository.

1. ``detect/drivers.py`` surveys the machine read-only (lspci / lsusb / kernel log / sysfs).
2. ``data/drivers.toml`` maps each finding (firmware path prefix, PCI vendor/class, USB vendor/class) to one
   package per distribution column. No rule or no column = "no package known, reported" (never guessed); a name
   the repositories do not offer is reported, never sent to the AUR / Flathub, no repository is added.
3. Staged flow (D30 / D37): nothing missing -> passed over with "no missing driver", nothing asked. Something
   missing but nothing installable -> passed over with the report. Otherwise ONE yes/no naming the packages ->
   install -> verify (installed; "reboot needed" while the device still waits for its driver / firmware, and
   always after a failed firmware load).

A working driver is never replaced or removed: the module only installs, and only for a missing finding.
Package installs are not rolled back (D6). Ubuntu's ``ubuntu-drivers`` is not used as a source: what it suggests
is proprietary GPU drivers and DKMS packages, both excluded by D38 a / 1.3.
Graphics firmware (rules with ``report_only``) is reported, never installed (owner 2026-12-23, V29).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fai_linop.core.module import Check, Context, Module, ModuleResult, Plan, Problem
from fai_linop.core.state import SKIPPED
from fai_linop.debloat.protected import PREFIXES, bare_name
from fai_linop.detect.drivers import DriverState, Signal, detect_driver_state
from fai_linop.fonts.manager import distribution, package_manager, unsupported_family
from fai_linop.package import PackageManager
from fai_linop.package.mapping import Catalog

DRIVERS_TOML = Path(__file__).resolve().parent.parent / "data" / "drivers.toml"
COLUMNS = ("arch", "debian", "ubuntu", "fedora")
GPU_GROUP = "gpu"  # the driver packages of data/packages.toml
GPU_REASON = "GPU driver"  # debloat/protected.py PREFIXES
NOT_INSTALLED = "graphics drivers are not installed (D38)"
SURVEY = "hardware.drivers.survey"  # ctx.facts cache of the read-only survey
ROOT = "hardware.root"  # ctx.facts: system root ("/"; tests point it into tmp_path)
NO_MISSING = "no missing driver"
UNBOUND_NOTE = "firmware package; if the device still has no driver after reboot, the kernel module is missing"
RELOAD_NEEDED = "installed — reboot (or reload the driver) before the device uses it"


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    firmware: tuple[str, ...] = ()
    pci: tuple[tuple[str, str], ...] = ()  # (vendor hex, class prefix hex)
    usb: tuple[tuple[str, str], ...] = ()  # (vendor hex, lsusb -t class name)
    packages: dict[str, str] = field(default_factory=dict, compare=False, hash=False)
    report_only: bool = False  # graphics: named in the report, never installed (V29)

    def matches(self, signal: Signal) -> bool:
        if signal.firmware:
            return any(signal.firmware.startswith(p) for p in self.firmware)
        if signal.bus == "pci":
            return any(signal.vendor == v and signal.cls.startswith(c) for v, c in self.pci)
        if signal.bus == "usb":
            return any(signal.vendor == v and signal.cls == c for v, c in self.usb)
        return False


def _pairs(items: list[str]) -> tuple[tuple[str, str], ...]:
    out = []
    for item in items:
        vendor, _, cls = item.partition("/")
        out.append((vendor.strip().lower(), cls.strip().lower() if cls.strip()[:1].isdigit() else cls.strip()))
    return tuple(out)


@dataclass(frozen=True)
class DriverTable:
    rules: tuple[Rule, ...] = ()
    pci_classes: tuple[str, ...] = ()
    usb_classes: tuple[str, ...] = ()
    usb_rule_classes: tuple[str, ...] = ()
    optional_firmware: tuple[str, ...] = ()

    @classmethod
    def load(cls, path: Path = DRIVERS_TOML) -> DriverTable:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        detect = data.get("detect", {})
        rules = tuple(Rule(r["id"], r["title"], tuple(r.get("firmware", ())), _pairs(r.get("pci", [])),
                           _pairs(r.get("usb", [])), {c: r[c] for c in COLUMNS if r.get(c)}, bool(r.get("report_only")))
                      for r in data.get("rule", []))
        return cls(rules, tuple(detect.get("pci_classes", ())), tuple(detect.get("usb_classes", ())),
                   tuple(detect.get("usb_rule_classes", ())), tuple(detect.get("optional_firmware", ())))

    @property
    def usb_rule_vendors(self) -> frozenset[tuple[str, str]]:
        return frozenset(pair for r in self.rules for pair in r.usb if pair[1] in self.usb_rule_classes)

    def match(self, signal: Signal) -> Rule | None:
        return next((r for r in self.rules if r.matches(signal)), None)

    def problems(self) -> list[str]:
        """Table checks (unit test): ids unique, every rule matches something, only known columns."""
        out: list[str] = []
        ids = [r.id for r in self.rules]
        out += [f"duplicate rule id {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
        for r in self.rules:
            if not (r.firmware or r.pci or r.usb):
                out.append(f"{r.id}: matches nothing (firmware / pci / usb)")
            if not r.packages:
                out.append(f"{r.id}: no package for any distribution")
        return out


@dataclass
class Finding:
    signal: Signal
    rule: Rule | None = None
    package: str = ""  # "" = no package known for this column


@dataclass
class Survey:
    state: DriverState
    column: str = ""
    findings: list[Finding] = field(default_factory=list)
    install: dict[str, list[str]] = field(default_factory=dict)  # package -> device labels (offered, not installed)
    pending: dict[str, list[str]] = field(default_factory=dict)  # package already installed: reboot / newer one
    unavailable: dict[str, list[str]] = field(default_factory=dict)  # not offered by the repositories
    unknown: list[str] = field(default_factory=list)  # findings without a package, one line each
    reported: list[str] = field(default_factory=list)  # graphics findings: never installed (V29), one line each

    @property
    def missing(self) -> bool:
        return self.state.missing

    def lines(self) -> list[str]:
        out = [f"no package known, reported: {line}" for line in self.unknown]
        out += self.reported
        out += [f"{pkg} is not in the {self.column} repositories (FAI_LinOP adds no repository), reported: "
                f"{'; '.join(labels)}" for pkg, labels in self.unavailable.items()]
        out += [f"{pkg} is already installed: reboot, or a newer {pkg} is needed — {'; '.join(labels)}"
                for pkg, labels in self.pending.items()]
        out += list(self.state.problems)
        return out


def graphics_driver(name: str, catalog: Catalog) -> bool:
    """``name`` (a logical id or a distribution package) belongs to the graphics driver stack: FAI_LinOP installs none
    of it (D38; owner 2026-12-23, V28). The ``gpu`` group of data/packages.toml — its ids and the names it maps to —
    plus the "GPU driver" prefixes of the protected list (``nvidia-driver-570``)."""
    name = bare_name(name)
    if not name:
        return False
    pkg = catalog.by_v25(name)
    if pkg is not None:
        return GPU_GROUP in pkg.groups
    if any(name.startswith(p) or name == p.rstrip("-") for p, reason in PREFIXES if reason == GPU_REASON):
        return True
    return any(catalog.resolve(pid, column).name == name for pid in catalog.group(GPU_GROUP) for column in COLUMNS)


def root_of(ctx: Context) -> Path:
    return Path(ctx.facts.get(ROOT, "/"))


def survey(ctx: Context, *, fresh: bool = False, table: DriverTable | None = None) -> Survey:
    """Read-only; cached in ``ctx.facts`` (skip_reason, ask_prompt, plan and verify share one survey)."""
    cached = ctx.facts.get(SURVEY)
    if isinstance(cached, Survey) and not fresh:
        return cached
    table = table or DriverTable.load()
    state = detect_driver_state(ctx.runner, root=root_of(ctx), pci_classes=table.pci_classes,
                                usb_classes=table.usb_classes, usb_rule_classes=table.usb_rule_classes,
                                usb_rule_vendors=table.usb_rule_vendors, optional_firmware=table.optional_firmware)
    out = Survey(state)
    ctx.facts[SURVEY] = out
    if not state.missing:
        return out
    dist = distribution(ctx)
    pm: PackageManager | None = package_manager(ctx) if dist is not None and dist.family else None
    out.column = pm.column if pm is not None else ""
    for signal in state.signals:
        rule = table.match(signal)
        if rule is not None and rule.report_only:
            out.findings.append(Finding(signal, rule))
            out.reported.append(f"{signal.label}: {signal.reason} ({rule.title}: reported, not installed)")
            continue
        package = rule.packages.get(out.column, "") if rule is not None else ""
        out.findings.append(Finding(signal, rule, package))
        if rule is None:
            out.unknown.append(f"{signal.label}: {signal.reason}")
        elif not package:
            where = out.column or "this unknown distribution"
            out.unknown.append(f"{signal.label}: {signal.reason} ({rule.title}: no package for {where})")
    wanted = list(dict.fromkeys(f.package for f in out.findings if f.package))
    if pm is None or not wanted:
        return out
    installed = pm.native.installed(wanted)
    offered = pm.native.available([p for p in wanted if p not in installed])
    for finding in out.findings:
        pkg = finding.package
        if not pkg:
            continue
        bucket = out.pending if pkg in installed else out.install if pkg in offered else out.unavailable
        labels = bucket.setdefault(pkg, [])
        if finding.signal.label not in labels:
            labels.append(finding.signal.label)
    return out


class MissingDriversModule(Module):
    id = "hardware.drivers"
    title = "Missing drivers"
    ask = "Install missing drivers"
    summary = "firmware / driver packages from the distribution's own repository"
    default_on = False  # D38 b: installed only after a yes
    features = ("SYS-052",)
    order = 120  # right after system.base: later modules may need Wi-Fi / Bluetooth
    menu = "apps"
    reversible = False  # package installs are not rolled back (D6)

    def ask_detail(self, ctx: Context | None = None) -> str:
        if ctx is None:
            return super().ask_detail(ctx)
        found = survey(ctx)
        if not found.install:
            return super().ask_detail(ctx)
        return ", ".join(f"{pkg} for {len(labels)} devices" if len(labels) > 1 else f"{pkg} for {labels[0]}"
                         for pkg, labels in found.install.items())

    def skip_reason(self, ctx: Context) -> str:
        found = survey(ctx)
        if not found.missing:
            extra = f" ({'; '.join(found.state.problems)})" if found.state.problems else ""
            return NO_MISSING + extra
        if not found.install:
            return "nothing to install — " + "; ".join(found.lines())
        return ""

    def detect(self, ctx: Context) -> dict[str, Any]:
        found = survey(ctx, fresh=True)
        return {"missing": [f"{s.label}: {s.reason}" for s in found.state.signals],
                "install": {pkg: list(labels) for pkg, labels in found.install.items()}}

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        found = survey(ctx)
        plan = Plan(self.id, notes=found.lines())
        if not found.install:
            if not found.missing:
                plan.notes.insert(0, NO_MISSING)
            return plan
        pm = package_manager(ctx)
        action = pm.native.install_action(list(found.install))
        if action is None:  # installed meanwhile: nothing to do (idempotent)
            return plan
        action.id = "drivers.install"
        action.description = f"Install missing driver package(s): {', '.join(action.details)}"
        action.needs_reboot = True
        action.details = [f"{pkg} — for {'; '.join(found.install.get(pkg, []))}" for pkg in action.details]
        plan.actions.append(action)
        plan.notes += [f"{f.signal.label}: {UNBOUND_NOTE}" for f in found.findings
                       if f.package in found.install and f.signal.kind == "unbound" and f.signal.bus == "pci"
                       and f.rule is not None and f.rule.firmware]
        plan.notes.append("only installs: no working driver is replaced or removed (D38)")
        return plan

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        return PackageManager.apply(ctx, plan)

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        planned = [line.split(" — ")[0] for a in plan.actions if a.id == "drivers.install" for line in a.details]
        if not planned:
            return []
        installed = package_manager(ctx).native.installed(planned)
        # from the plan's survey: once the file is on disk a new one no longer shows the failure, but the driver
        # that failed to load it has not read it yet
        firmware = {f.package for f in survey(ctx).findings if f.signal.firmware}
        after = survey(ctx, fresh=True)
        still = {f.package for f in after.findings if f.package}
        checks = []
        for pkg in planned:
            if pkg not in installed:
                checks.append(Check(pkg, False, "not installed"))
            elif pkg in firmware:
                checks.append(Check(pkg, True, RELOAD_NEEDED))
            elif pkg in still:
                checks.append(Check(pkg, True, "installed — reboot needed before the device uses it"))
            else:
                checks.append(Check(pkg, True, "installed, driver / firmware in place"))
        return checks

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        return ModuleResult(self.id, status=SKIPPED, messages=[
            f"{self.id}: package installs are not rolled back (D6); remove the firmware package by hand if wanted"])
