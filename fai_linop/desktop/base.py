"""What the desktop modules share: the D35 report of their dotfiles and the packages it says to install."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from fai_linop.core.module import Context, Module, Plan, Problem
from fai_linop.fonts.manager import chains_of, package_manager, unsupported_family
from fai_linop.require.resolver import Resolved, Resolver, SystemProbe, home_of


def session_of(ctx: Context) -> Any:
    return getattr(ctx.facts.get("system"), "session", None)


def running_desktop(ctx: Context) -> str:
    return getattr(session_of(ctx), "desktop", "") or ""


class DesktopModule(Module):
    """Base of the desktop adapters: menu entry, distribution check, D35 resolution of their own dotfiles."""

    menu = "desktop"
    dotfiles: tuple[str, ...] = ()  # requirements.toml ``dotfile`` values this adapter deploys
    root = Path("/")  # where system paths (themes, extensions, polkit agent) are probed; tests use tmp_path

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def requirements(self, ctx: Context) -> list[Resolved]:
        """How each dependency of this adapter's dotfiles is satisfied here (D35), with the "already present" probe."""
        pm = package_manager(ctx)
        resolver = Resolver(pm.column, catalog=pm.catalog, fonts=chains_of(ctx.profile), version=pm.version,
                            flatpak_fallback=pm.flatpak_fallback,
                            probe=SystemProbe(ctx.runner, home=home_of(), root=self.root))
        return resolver.resolve_all(resolver.table.for_dotfiles(self.dotfiles))

    @staticmethod
    def installable(rows: Iterable[Resolved], packages: Iterable[str]) -> list[str]:
        """Logical ids among ``packages`` that the resolver satisfies natively and that are not present yet."""
        wanted = set(packages)
        out: list[str] = []
        for row in rows:
            pkg = row.package
            if pkg is not None and pkg.id in wanted and row.path == "native" and not row.present and pkg.id not in out:
                out.append(pkg.id)
        return out

    @staticmethod
    def report(plan: Plan, rows: Iterable[Resolved]) -> None:
        """Every dependency gets its summary line (D35: never silent)."""
        plan.notes += [row.line for row in rows]
