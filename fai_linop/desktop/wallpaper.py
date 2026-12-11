"""Private wallpaper repository (D25, DSK-024) — a step of the GNOME module.

Default = no image: solid black (D18). Only with ``wallpaper.mode = "file"`` whose file is missing and lies inside
``~/Pictures/wallp`` does FAI_LinOP clone (or fast-forward) ``wallpaper.repo`` there, with the user's OWN git
credentials (credential helper / SSH key); git never prompts (``GIT_TERMINAL_PROMPT=0``), so without access the step
fails with a clear message and the background stays black. Nothing is downloaded from the public repo (D25).
"""

from __future__ import annotations

import shutil
from pathlib import Path

from fai_linop.core.module import Action, Context, ModuleResult
from fai_linop.core.state import COMPLETED
from fai_linop.fonts.manager import StepOutcome
from fai_linop.require.resolver import home_of

WALL_DIR = "Pictures/wallp"  # v2.5 location (setup.sh:1208-1210)
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0"}
TIMEOUT = 600.0
REPO_PREFIXES = ("https://", "ssh://", "git@")  # nothing else: no options, ext:: helpers, file:// or local paths


def expand(path: str, home: Path) -> Path:
    return home / path[2:] if path.startswith("~/") else Path(path)


def plan_wallpaper(ctx: Context) -> tuple[Action | None, list[str]]:
    profile = ctx.profile
    mode, file, repo = (profile.setting("wallpaper", k) for k in ("mode", "file", "repo"))
    if mode != "file":
        return None, ["wallpaper: none — solid black background (D18 default); the private repo is not needed"]
    home = home_of()
    image = expand(file, home)
    if image.is_file():
        return None, [f"wallpaper: {file}"]
    dest = home / WALL_DIR
    if not repo or not image.is_relative_to(dest):
        return None, [f"wallpaper: {file} does not exist and is not part of the wallpaper repository folder "
                      f"(~/{WALL_DIR}): GNOME shows the solid black background colour"]
    if (dest / ".git").is_dir():
        argv = ("git", "-C", str(dest), "pull", "--ff-only")
        text = f"Update your private wallpaper repository in ~/{WALL_DIR} (git pull --ff-only)"
    elif dest.exists() and any(dest.iterdir()):
        return None, [f"wallpaper: ~/{WALL_DIR} exists but is not a git checkout — left untouched; {file} is missing"]
    elif not str(repo).startswith(REPO_PREFIXES):
        return None, ["wallpaper: invalid repository address"]
    else:
        argv = ("git", "-c", "protocol.ext.allow=never", "clone", "--depth", "1", "--", str(repo), str(dest))
        text = f"Clone your private wallpaper repository {repo} into ~/{WALL_DIR} with your own git credentials"
    action = Action("wallpaper:repo", text, kind="wallpaper", argv=argv, needs_network=True,
                    details=["git never prompts: without access the step fails and the background stays black"])
    return action, []


def handler(ctx: Context, module_id: str, action: Action) -> StepOutcome:
    dest = home_of() / WALL_DIR
    created = not dest.exists()
    res = ctx.runner.run(action.argv, env=GIT_ENV, timeout=TIMEOUT)
    if not res.ok:
        return StepOutcome(False, f"wallpaper repository not reachable with your git credentials (exit code "
                                  f"{res.returncode}): the background stays solid black")
    ctx.journal.record(module_id, "wallpaper:clone", COMPLETED, kind="git", phase="apply", path=str(dest),
                       created=created and "clone" in action.argv, dry_run=ctx.dry_run or None)
    return StepOutcome(True)


def rollback(ctx: Context, entries: list[dict], result: ModuleResult) -> None:
    """Remove a checkout this module created; an updated (pulled) checkout stays."""
    for entry in entries:
        if entry.get("action") != "wallpaper:clone" or not entry.get("created") or entry.get("dry_run"):
            continue
        path = Path(str(entry.get("path", "")))
        if path.is_dir() and not ctx.dry_run:
            shutil.rmtree(path)
        result.done.append("remove:wallpaper-repo")
