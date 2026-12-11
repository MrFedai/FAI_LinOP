"""System paths under a run's root: ``/`` on a real system; tests point the root into ``tmp_path``."""

from __future__ import annotations

from pathlib import Path

from fai_linop.core.module import Context
from fai_linop.require.resolver import home_of

HOME = "user.home"  # ctx.facts: the user's home for the gaming / security / debloat modules (default $HOME; tests: tmp_path)


def user_home(ctx: Context) -> Path:
    """The user's home: ``ctx.facts["user.home"]`` when set (tests), otherwise ``$HOME``."""
    return Path(ctx.facts.get(HOME) or home_of())


def sys_path(ctx: Context, absolute: str | Path, *, root_key: str) -> Path:
    """``absolute`` under ``ctx.facts[root_key]`` (each module family has its own root fact)."""
    return Path(ctx.facts.get(root_key, "/")) / str(absolute).lstrip("/")
