"""System paths under a run's root: ``/`` on a real system; tests point the root into ``tmp_path``."""

from __future__ import annotations

from pathlib import Path

from fai_linop.core.module import Context
from fai_linop.require.resolver import home_of

HOME = "user.home"  # ctx.facts: the user's home for the gaming / security / debloat modules (default $HOME; tests: tmp_path)

# Every module family's own root fact; ``linop`` leaves them unset ("/"), a run on a fake tree binds them all.
ROOT_FACTS = ("system.root", "hardware.root", "optimize.root", "debloat.root", "gaming.root", "security.root")


def root_facts(root: Path | None) -> dict[str, Path]:
    """The facts that point every module at ``root`` (the tree detection reads); none for the real system."""
    return {} if root is None else dict.fromkeys(ROOT_FACTS, root)


def user_home(ctx: Context) -> Path:
    """The user's home: ``ctx.facts["user.home"]`` when set (tests), otherwise ``$HOME``."""
    return Path(ctx.facts.get(HOME) or home_of())


def sys_path(ctx: Context, absolute: str | Path, *, root_key: str) -> Path:
    """``absolute`` under ``ctx.facts[root_key]`` (each module family has its own root fact)."""
    return Path(ctx.facts.get(root_key, "/")) / str(absolute).lstrip("/")
