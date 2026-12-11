"""Private wallpaper repository (D25, DSK-024) — a step of the GNOME module.

Default = no image: solid black (D18) — unless the user already chose a picture in dconf and the profile names none
(owner 2026-12-11, v4.1.1): then gno.conf's wallpaper keys are left out and the picture stays ("kept (yours)"). Only with ``wallpaper.mode = "file"`` whose file is missing and lies inside
``~/Pictures/wallp`` does FAI_LinOP clone (or fast-forward) ``wallpaper.repo`` there, with the user's OWN git
credentials (credential helper / SSH key); git never prompts (``GIT_TERMINAL_PROMPT=0``), so without access the step
fails with a clear message and the background stays black. Nothing is downloaded from the public repo (D25).
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from fai_linop.core.module import Action, Context, ModuleResult
from fai_linop.core.runner import failure_reason
from fai_linop.core.state import COMPLETED
from fai_linop.fonts.manager import StepOutcome
from fai_linop.require.resolver import home_of

WALL_DIR = "Pictures/wallp"  # v2.5 location (setup.sh:1208-1210)
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0"}
TIMEOUT = 600.0
REPO_PREFIXES = ("https://", "ssh://", "git@")  # nothing else: no options, ext:: helpers, file:// or local paths
_AUTH_ERROR = re.compile(r"Authentication failed|could not read Username|Permission denied \(publickey")


PICTURE_KEYS = ("/org/gnome/desktop/background/picture-uri", "/org/gnome/desktop/background/picture-uri-dark")


def expand(path: str, home: Path) -> Path:
    return home / path[2:] if path.startswith("~/") else Path(path)


def user_picture(ctx: Context) -> bool:
    """The user chose a picture themselves (D18, owner 2026-12-11): ``picture-uri`` or ``picture-uri-dark`` is set
    in the user's dconf database to a non-empty URI. Unset (empty output = the distribution default) or ``''`` (an
    earlier FAI_LinOP run made it solid black) is not a choice. Read-only; dconf missing = not chosen."""
    for key in PICTURE_KEYS:
        res = ctx.runner.run(("dconf", "read", key), mutating=False)
        value = res.stdout.strip() if res.ok else ""
        if value not in ("", "''", '""'):
            return True
    return False


def kept(ctx: Context) -> bool:
    """No profile picture (``wallpaper.mode`` is not "file") and the user's own picture is set: leave it alone."""
    return ctx.profile.setting("wallpaper", "mode") != "file" and user_picture(ctx)


def plan_wallpaper(ctx: Context, keep: bool = False) -> tuple[Action | None, list[str]]:
    profile = ctx.profile
    mode, file, repo = (profile.setting("wallpaper", k) for k in ("mode", "file", "repo"))
    if keep:
        return None, ["wallpaper: kept (yours)"]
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
    if not res.ok:  # credentials only for a real git auth error; otherwise the real cause (v4.1.1 204)
        if res.returncode == 128 and _AUTH_ERROR.search(res.stderr):
            why = "not reachable with your git credentials"
        else:
            why = failure_reason(res, timeout=TIMEOUT)
        return StepOutcome(False, f"wallpaper repository: {why}; the background stays solid black")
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
