"""Security tools module ``security.tools`` (SEC-001, SEC-019; dashboard SEC-002 in ``dashboard.py``).

The brief's categories (network analysis, web testing, OSINT, forensics, reverse engineering, defence, system
audit, wireless, password audit) are tables of ``data/apps.toml`` ``[security_tools.<key>]``; each lists logical
ids of ``data/packages.toml``, the one source of per-distro names (v2.5 called pacman on every distro, SEC-001).
Nothing is selected by default (D23); ``[security] items = ["tools"]`` preselects Defence + System audit (the v2.5
set: arch-audit clamav rkhunter lynis firejail nethogs → nethogs is under Network analysis).

The plan goes through ``PackageManager.plan_install``: installed tools skipped, unavailable ones reported with the
reason, Flathub per the D22 setting, and tools that need another third-party source (AUR …) listed SEPARATELY —
they install only when the "third-party sources" question was answered yes (rule 4, package/repos.py).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich.markup import escape
from rich.prompt import Prompt

from fai_linop.apps.catalog import APPS_TOML, dedupe
from fai_linop.apps.checklist import parse_numbers
from fai_linop.apps.install import PickerQuestion
from fai_linop.core.errors import UnsupportedSystem
from fai_linop.core.module import Context, ModuleResult, Plan, Problem, Question
from fai_linop.fonts.manager import package_manager, unsupported_family
from fai_linop.package.mapping import Catalog
from fai_linop.security.base import SecurityModule, wanted
from fai_linop.security.dashboard import show_dashboard
from fai_linop.ui import keys
from fai_linop.ui.keys import question_text

DEFAULT_ITEMS = ("defence", "audit")  # [security] items = ["tools"] (v2.5 SEC-001 set)
THIRD_PARTY = ("aur", "ppa", "copr")  # methods whose source needs the explicit yes (Flathub: D22 setting)


@dataclass(frozen=True)
class Category:
    key: str
    name: str
    tools: tuple[str, ...]


def load_categories(path: Path = APPS_TOML) -> dict[str, Category]:
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    return {key: Category(key, str(body.get("name", key)), tuple(str(t) for t in body.get("tools", ())))
            for key, body in data.get("security_tools", {}).items()}


def category_problems(categories: dict[str, Category], catalog: Catalog | None = None) -> list[str]:
    catalog = catalog or Catalog.load()
    out = [f"security_tools.{c.key}: no tools" for c in categories.values() if not c.tools]
    out += [f"security_tools.{c.key}: '{t}' is not in data/packages.toml"
            for c in categories.values() for t in c.tools if t not in catalog.packages]
    return out


def selected(categories: dict[str, Category], value: Any) -> list[str]:
    return [k for k in categories if isinstance(value, list) and k in value]


def category_picker(categories: dict[str, Category]):
    """Numbered category list (rich prompt; works over SSH, D34b). Enter keeps the shown selection."""

    def pick(console: Any, stream: Any, default: Any) -> list[str]:
        chosen = selected(categories, default)
        items = list(categories.values())
        if keys.interactive(console, stream):  # ↑/↓ + Space on a terminal (D37)
            labels = [f"[bold]{escape(c.name)}[/]: {escape(', '.join(c.tools))}" for c in items]
            marked = keys.pick_many(console, question_text("Security tools: categories"), labels,
                                    {i for i, c in enumerate(items) if c.key in chosen})
            return [c.key for i, c in enumerate(items) if i in marked]
        for number, cat in enumerate(items, start=1):
            mark = "[green]x[/]" if cat.key in chosen else " "
            console.print(f"  [{mark}] {number}) [bold]{escape(cat.name)}[/]: {escape(', '.join(cat.tools))}",
                          highlight=False)
        while True:
            text = Prompt.ask("Tool categories (numbers such as 1 3-5, 'all', 'none'; Enter keeps the selection)",
                              default="", show_default=False, console=console, stream=stream).strip().lower()
            if not text:
                return chosen
            if text == "all":
                return [c.key for c in items]
            if text == "none":
                return []
            numbers = parse_numbers(text, len(items))
            if numbers:
                return [items[n - 1].key for n in numbers]
            console.print(f"Not understood: '{escape(text)}' (numbers 1-{len(items)}, 'all' or 'none')", style="yellow")

    return pick


class ToolsModule(SecurityModule):
    id = "security.tools"
    title = "Security tools"
    ask = "Install security tools"
    summary = "pick categories such as network analysis, forensics, password audit"
    order = 600
    features = ("SEC-001", "SEC-002", "SEC-019", "SEC-020")  # SEC-020: dashboard.show_summary in `linop check`

    def questions(self, ctx: Context) -> list[Question]:
        categories = load_categories()
        default = list(DEFAULT_ITEMS) if wanted(ctx, "tools") else []

        def needs_third_party(answers: dict[str, Any]) -> bool:  # asked only when the selection needs it (D37)
            return bool(self.third_party(ctx, categories, answers))

        return [
            PickerQuestion("categories", "Pick security tool categories", kind="checklist", default=default,
                           picker=category_picker(categories)),
            Question("third_party", "Allow third-party sources?", default=False, when=needs_third_party,
                     detail="some selected tools come only from a third-party source such as the AUR"),
        ]

    def third_party(self, ctx: Context, categories: dict[str, Category], answers: dict[str, Any]) -> list[Any]:
        """The selected tools whose only source is a third-party one (AUR, PPA, COPR)."""
        keys = selected(categories, answers.get("categories"))
        if not keys:
            return []
        ids = dedupe(t for k in keys for t in categories[k].tools)
        try:
            resolved = package_manager(ctx).resolve(ids)
        except UnsupportedSystem:  # validate() reports it; nothing to ask
            return []
        return [r for r in resolved if r.method in THIRD_PARTY]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        problems = unsupported_family(ctx)
        problems += [Problem(f"data/apps.toml: {p}") for p in category_problems(load_categories())]
        return problems

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        categories = load_categories()
        keys = selected(categories, answers.get("categories"))
        plan = Plan(self.id)
        if not keys:
            plan.notes.append("no tool category selected")
            return plan
        ids = dedupe(t for k in keys for t in categories[k].tools)
        pm = package_manager(ctx)
        third = [r for r in pm.resolve(ids) if r.method in THIRD_PARTY]
        needed = dedupe(r.repo for r in third)
        approved = needed if answers.get("third_party") else []
        # An installed AUR helper makes the AUR count as "enabled" for the repository gate, so the gate alone would
        # install AUR packages without the yes: third-party tools are dropped here unless the answer is yes
        # (like gaming ``always_ask``; an unattended run without the saved yes skips and reports them).
        install_ids = ids if approved else [i for i in ids if i not in {r.id for r in third}]
        pkg = pm.plan_install(install_ids, approved=approved, module_id=self.id)
        plan.actions += pkg.actions
        plan.notes.append(f"{len(ids)} tool(s) from {len(keys)} categor{'y' if len(keys) == 1 else 'ies'}: "
                          + ", ".join(categories[k].name for k in keys))
        if third:
            state = "allowed" if approved else "NOT allowed — skipped"
            plan.notes.append("third-party source (shown separately, needs your yes): "
                              + ", ".join(f"{r.id} ({r.repo})" for r in third) + f" — {state}")
        plan.notes += pkg.notes
        if pkg.aur_review:
            plan.notes.append(f"AUR: review the PKGBUILD of {', '.join(pkg.aur_review)} before it is built")
        return plan

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        result = super().apply(ctx, plan)
        if not ctx.dry_run:
            show_dashboard(ctx, load_categories())
        return result
