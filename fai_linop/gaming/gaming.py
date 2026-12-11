"""Gaming setup module ``gaming.setup`` (GAM-001, GAM-002, GAM-006, GAM-007, GAM-009).

The applications are the ``gaming`` category of the M7 catalog (data/apps.toml: Steam, Lutris, Heroic, Wine,
GameMode, MangoHud); the choice is the profile's ``[gaming] items``. Package names per distro come only from
data/packages.toml through ``PackageManager.plan_install``: installed ones are skipped, Flathub is the D22 fallback
(Steam / Heroic outside Arch), missing mappings are reported. Arch needs [multilib] for the 32-bit pieces and the
AUR for Heroic: each needs its own yes, asked right after the selection when the selection needs it (once per run,
shared with ``gaming.drivers``); it is kept for this run only, so an unattended run skips those packages.

GameMode (when selected): the per-user config ``~/.config/gamemode.ini`` gets ``desiredgov`` / ``igpu_desiredgov``
= performance (v2.5 wrote ``~/.config/gamemode/gamemode.ini``, a path GameMode never reads — ported as intent,
not as the bug); the rest of an existing file is kept, the diff is shown and the old file backed up. The user is
added to the ``gamemode`` group where the distribution has one (Arch); rollback removes only a membership this
module added. Nothing here depends on a desktop (D12).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from rich.markup import escape
from rich.prompt import Prompt

from fai_linop.apps.catalog import AppCatalog, dedupe
from fai_linop.apps.checklist import parse_numbers
from fai_linop.apps.install import PickerQuestion
from fai_linop.core.module import Check, Context, Plan, Problem, Question
from fai_linop.fonts.manager import distribution, package_manager, unsupported_family
from fai_linop.gaming.base import (
    GamingModule,
    approval_question,
    approved,
    asked,
    drop_enabled_repos,
    home,
    read,
    user,
    write_home_file,
)
from fai_linop.package.base import unified_diff
from fai_linop.package.repos import repo_for
from fai_linop.security.base import Step
from fai_linop.ui import keys
from fai_linop.ui.keys import detail_text, question_text

ITEMS = ("steam", "lutris", "heroic", "wine", "gamemode", "mangohud")  # [gaming] items (core/profile.py)
V25_ITEMS = ("steam", "gamemode")  # GAM-002: the v2.5 set
ASKED_REPOS = ("multilib", "aur")  # optional / third-party sources the apps may need (Arch)
CONFIG = ".config/gamemode.ini"
HEADER = "; Managed by FAI_LinOP (gaming.setup, GAM-006): CPU governor while a game runs.\n"
GOVERNOR = (("desiredgov", "performance"), ("igpu_desiredgov", "performance"))
GROUP = "gamemode"


# ===================================================================== GameMode config
def with_governor(text: str | None) -> str:
    """``text`` with ``[general]`` desiredgov / igpu_desiredgov = performance; everything else is kept."""
    if not text or not text.strip():
        return HEADER + "[general]\n" + "".join(f"{k}={v}\n" for k, v in GOVERNOR)
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    start = next((i for i, line in enumerate(lines) if line.strip().lower() == "[general]"), None)
    if start is None:
        sep = "" if not lines or lines[-1].strip() == "" else "\n"
        return "".join(lines) + sep + "[general]\n" + "".join(f"{k}={v}\n" for k, v in GOVERNOR)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    missing = []
    for key, value in GOVERNOR:
        pattern = re.compile(rf"^\s*{key}\s*=")
        hit = next((i for i in range(start + 1, end) if pattern.match(lines[i])), None)
        if hit is None:
            missing.append(f"{key}={value}\n")
        else:
            lines[hit] = f"{key}={value}\n"
    insert = end
    while insert > start + 1 and lines[insert - 1].strip() == "":
        insert -= 1
    lines[insert:insert] = missing
    return "".join(lines)


# ===================================================================== group
def group_members(ctx: Context, group: str) -> list[str] | None:
    """Members of ``group`` (``getent group``, read-only); None when the group does not exist."""
    res = ctx.runner.run(["getent", "group", group], mutating=False)
    line = res.stdout.strip().splitlines()[0] if res.ok and res.stdout.strip() else ""
    if not line:
        return None
    fields = line.split(":")
    return [m for m in fields[3].split(",") if m] if len(fields) >= 4 else []


# ===================================================================== picker
After = Callable[[Any, Any, list[str]], None]


def items_picker(catalog: AppCatalog, after: After | None = None):
    """Numbered gaming app list (rich prompt; works over SSH, D34b). Enter keeps the shown selection; ``after``
    asks what the selection needs (the source approvals) before the picker returns."""

    def choose(console: Any, stream: Any, default: Any) -> list[str]:
        apps = [catalog.apps[i] for i in ITEMS if i in catalog.apps]
        chosen = [a.id for a in apps if isinstance(default, list) and a.id in default]
        if keys.interactive(console, stream):  # ↑/↓ + Space on a terminal (D37)
            labels = [f"[bold]{escape(a.name)}[/]: {escape(a.description)}" for a in apps]
            marked = keys.pick_many(console, question_text("Gaming applications"), labels,
                                    {i for i, a in enumerate(apps) if a.id in chosen})
            return [a.id for i, a in enumerate(apps) if i in marked]
        for number, app in enumerate(apps, start=1):
            mark = "[green]x[/]" if app.id in chosen else " "
            console.print(f"  [{mark}] {number}) [bold]{escape(app.name)}[/]: {escape(app.description)}",
                          highlight=False)
        while True:
            text = Prompt.ask("Gaming applications (numbers such as 1 3-5, 'all', 'none'; Enter keeps the selection)",
                              default="", show_default=False, console=console, stream=stream).strip().lower()
            if not text:
                return chosen
            if text in ("all", "none"):
                return [a.id for a in apps] if text == "all" else []
            numbers = parse_numbers(text, len(apps))
            if numbers:
                return [apps[n - 1].id for n in numbers]
            console.print(f"Not understood: '{escape(text)}' (numbers 1-{len(apps)}, 'all' or 'none')", style="yellow")

    def pick(console: Any, stream: Any, default: Any) -> list[str]:
        chosen = choose(console, stream, default)
        if after is not None:
            after(console, stream, chosen)
        return chosen

    return pick


def selected(value: Any) -> list[str]:
    return [i for i in ITEMS if isinstance(value, list) and i in value]


# ===================================================================== module
class SetupModule(GamingModule):
    id = "gaming.setup"
    title = "Gaming: applications and GameMode"
    ask = "Set up gaming"
    summary = "Steam, Lutris, Heroic, Wine, GameMode, MangoHud — pick what you want"
    order = 710
    features = ("GAM-001", "GAM-002", "GAM-006", "GAM-007", "GAM-009")

    @property
    def profile_section(self) -> str:
        return "gaming"  # [gaming] items (core/profile.py schema)

    def questions(self, ctx: Context) -> list[Question]:
        catalog = AppCatalog.load()

        def sources(console: Any, stream: Any, chosen: list[str]) -> None:
            for repo_id, users in self.sources_to_ask(ctx, catalog, chosen).items():
                title = repo_for(repo_id).title
                prompt = f"{'Allow' if repo_id == 'aur' else 'Enable'} {title}?"
                if len(prompt) > 50:
                    prompt = "Enable this extra source?"
                console.print(detail_text(f"{title} for {', '.join(users)}: a third-party / optional source, "
                                          "asked once per run"))
                approval_question(ctx, repo_id, prompt).picker(console, stream, False)  # type: ignore[misc]

        # only "items" is answered (saved as [gaming] items); source approvals stay in this run (base.py)
        return [PickerQuestion("items", "Pick gaming applications", kind="checklist", default=list(V25_ITEMS),
                               picker=items_picker(catalog, sources))]

    @staticmethod
    def sources_to_ask(ctx: Context, catalog: AppCatalog, chosen: list[str]) -> dict[str, list[str]]:
        """Optional / third-party sources the selection needs that were not asked in this run yet."""
        if unsupported_family(ctx):
            return {}
        pm = package_manager(ctx)
        ids = dedupe(pid for item in selected(chosen) for pid in catalog.apps[item].packages)
        out: dict[str, list[str]] = {}
        for res in pm.resolve(ids):
            repo_id = res.repo
            if res.method not in ("repo", "aur") or repo_id not in ASKED_REPOS or asked(ctx, repo_id):
                continue
            if repo_id == "aur" or not pm.repos.enabled(repo_id):
                out.setdefault(repo_id, []).append(res.id)
        return out

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        items = selected(answers.get("items"))
        if not items:
            plan.notes.append("no gaming application selected")
            return plan
        catalog = AppCatalog.load()
        pm = package_manager(ctx)
        ids = dedupe(pid for item in items for pid in catalog.apps[item].packages)
        resolved = pm.resolve(ids)
        split = [r.id for r in resolved if r.method == "unavailable" and r.id.startswith("lib32-")]
        if split:
            plan.notes.append(f"32-bit variants ({', '.join(split)}) are Arch multilib packages; on {pm.column} "
                              "the 32-bit libraries come with the distribution's multiarch")
        ids = [i for i in ids if i not in split]
        repos_ok: list[str] = []
        for repo_id in dedupe(r.repo for r in resolved if r.repo and r.method in ("repo", "aur") and r.id in ids):
            ok, why = approved(ctx, answers, repo_id)
            if ok:
                repos_ok.append(repo_id)
            elif repo_id in ASKED_REPOS and (repo_id == "aur" or not pm.repos.enabled(repo_id)):
                users = [r.id for r in resolved if r.repo == repo_id]
                plan.notes.append(f"{repo_for(repo_id).title}: {why} — {', '.join(users)} not installed")
                ids = [i for i in ids if i not in users]
        pkg = pm.plan_install(ids, approved=repos_ok, module_id=self.id)
        plan.actions += pkg.actions
        plan.notes += pkg.notes
        if pkg.aur_review:
            plan.notes.append(f"AUR: review the PKGBUILD of {', '.join(pkg.aur_review)} before it is built")
        if "gamemode" in items:
            self._gamemode(ctx, plan, installing="gamemode" in ids)
        plan.actions = drop_enabled_repos(ctx, plan.actions)
        plan.notes.insert(0, f"{len(items)} gaming application(s): {', '.join(catalog.apps[i].name for i in items)}")
        return plan

    def _gamemode(self, ctx: Context, plan: Plan, *, installing: bool) -> None:
        path = home(ctx) / CONFIG
        current = read(path) if path.is_file() else None
        new = with_governor(current)
        if new != current:
            plan.actions.append(Step("gamemode.config", f"~/{CONFIG}: desiredgov / igpu_desiredgov = performance"
                                     + (" (new file)" if current is None else " (the rest of the file is kept)"),
                                     kind="file", path=str(path), content=new,
                                     diff=unified_diff(current or "", new, f"~/{CONFIG}") if current else None,
                                     run=write_home_file))
        name = user(ctx)
        members = group_members(ctx, GROUP)
        family = getattr(distribution(ctx), "family", None)
        if members is not None and name in members:
            return
        if members is None and not (family == "arch" and installing):
            plan.notes.append(f"no '{GROUP}' group on this system: membership not needed")
            return
        plan.actions.append(Step("gamemode.group", f"Add {name} to the '{GROUP}' group (effective at the next login)",
                                 kind="group", argv=("usermod", "-aG", GROUP, name), sudo=True,
                                 undo=(("gpasswd", "-d", name, GROUP),),
                                 details=["the Arch gamemode package creates the group" if members is None else
                                          f"current members: {', '.join(members) or 'none'}"]))

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        checks: list[Check] = []
        for action in plan.actions:
            if action.id == "gamemode.config":
                checks.append(Check(action.id, read(home(ctx) / CONFIG) == getattr(action, "content", None),
                                    f"~/{CONFIG}"))
            elif action.id == "gamemode.group":
                members = group_members(ctx, GROUP) or []
                checks.append(Check(action.id, user(ctx) in members, f"'{GROUP}' members: {', '.join(members)}"))
        return checks
