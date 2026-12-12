"""Terminator (F23 / F24, TRM-001…TRM-007): package + ``configs/terminator/config`` deployed byte-identical (D8).

The config is the owner's (colours, transparency, palette, cursor, scrollback, window layout, font size): it goes
through the M4 dotfile manager (rule ``verbatim``: no D18 substitution exists for it), so an overwrite always shows
its diff and keeps a verified backup in the journal (D10). Its dependencies (the Terminator program, JetBrains Mono)
are resolved by D35 and listed in the summary; the font is installed by this module itself (``font_steps``, K-2:
also without GNOME, D12) and a font the distribution does not package is covered by the fontconfig fallback — the
dotfile itself is never edited (D34e).
"""

from __future__ import annotations

from getpass import getuser
from typing import Any

from fai_linop.core.log import Note
from fai_linop.core.module import Check, Context, Plan
from fai_linop.dotfiles import deploy
from fai_linop.dotfiles.diff import SAME, read_bytes
from fai_linop.fonts.manager import FontInspector, package_manager
from fai_linop.require.resolver import Resolver, RequirementTable, home_of
from fai_linop.terminal import StepPlan, EmulatorModule, file_action

DOTFILE = deploy.get("terminator")


class TerminatorModule(EmulatorModule):
    id = "terminal.terminator"
    title = "Terminator"
    choice_hint = "advanced tiling, your saved config"
    emulator = "terminator"
    features = ("TRM-001", "TRM-002", "TRM-003", "TRM-004", "TRM-005", "TRM-006", "TRM-007")
    order = 300
    menu = "personal"  # part of the owner's personal configuration (D26)
    packages = ("terminator",)
    command = "terminator"

    @property
    def profile_section(self) -> str:
        return "terminal"

    def font_dotfiles(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        return [DOTFILE.source]  # JetBrains Mono, also without GNOME (K-2, D12)

    def steps(self, ctx: Context, answers: dict[str, Any], out: StepPlan) -> None:
        home = home_of()
        inputs = deploy.inputs_from(ctx.profile, user=getuser(), home=home)
        change = deploy.plan_deploy([DOTFILE.name], inputs, home=home).changes[0]
        if change.target.is_symlink():
            out.notes.append(f"{change.target} is a symlink (managed elsewhere): not replaced")
        elif change.status != SAME:
            out.add(file_action(change, f"Deploy {DOTFILE.source} to ~/{DOTFILE.target} byte-identical (D8)"))
        else:
            out.notes.append(f"~/{DOTFILE.target} already matches {DOTFILE.source}")
        out.notes += dependency_lines(ctx, DOTFILE.source)

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        checks = super().verify(ctx, plan)
        if not ctx.dry_run:
            target = home_of() / str(DOTFILE.target)
            same = read_bytes(target) == (deploy.REPO_ROOT / DOTFILE.source).read_bytes()
            checks.append(Check("terminator-config-byte-identical", same, str(target)))
        return checks


def dependency_lines(ctx: Context, dotfile: str) -> list[str]:
    """D35: how every dependency of ``dotfile`` is satisfied on this distribution (never silent). Fonts are left
    out: the module's own font steps give their lines (``font_steps``, K-2)."""
    pm = package_manager(ctx)
    table = RequirementTable.load()
    fonts = FontInspector(ctx.runner)
    chains = {k: ctx.profile.setting("fonts", k) for k in ("sans", "monospace")}

    def present(req) -> bool:
        if req.kind == "font":
            return fonts.has(req.name)
        if req.kind == "app":
            return ctx.runner.which(req.command) is not None
        return False

    resolver = Resolver(pm.column, catalog=pm.catalog, table=table, fonts=chains, version=pm.version,
                        flatpak_fallback=pm.flatpak_fallback, probe=present)
    rows = [r for r in table.for_dotfiles([dotfile]) if r.kind != "font"]
    return [Note(f"dependency {row.line}", row.short) for row in resolver.resolve_all(rows)]
