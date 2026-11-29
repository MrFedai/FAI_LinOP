"""Dotfile capture (D10, D11, CFG-002): live machine -> repo ``configs/``, ONLY when the owner runs
``linop dotfiles capture`` — no module, flow or deploy ever calls it (tests/unit/test_dotfiles.py checks that).

Generated parts are not captured back: the hyprland monitor block becomes the repo's own monitor lines again,
and hyprlock's ``linop-colors.conf`` source line becomes the Ax-Shell line again, so the repo keeps the native
file and a later deploy renders the same D18 substitutions. The repo file is overwritten only after its diff
was shown, one confirmation, and a verified backup recorded in the journal (``deploy.write_changes``).
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from fai_linop.dotfiles.deploy import FILE_DOTFILES, REPO_ROOT, DeployPlan, Dotfile, get
from fai_linop.dotfiles.diff import FileChange, read_bytes
from fai_linop.dotfiles.substitute import (
    AXSHELL_SOURCE,
    LINOP_SOURCE,
    MONITOR_BEGIN,
    MONITOR_END,
    MONITOR_LINE,
)


def _decode(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def _uncapture_hyprland(live: str, repo: str) -> str:
    """Replace the generated block by the repo's monitor lines (in their original order)."""
    original = "".join(line for line in repo.splitlines(keepends=True) if MONITOR_LINE.match(line))
    out: list[str] = []
    inside = False
    for line in live.splitlines(keepends=True):
        text = line.rstrip("\r\n")
        if text == MONITOR_BEGIN:
            inside = True
            out.append(original)
            continue
        if inside:
            inside = text != MONITOR_END
            continue
        out.append(line)
    return "".join(out)


def _uncapture_hyprlock(live: str, repo: str) -> str:
    if AXSHELL_SOURCE not in repo:
        return live
    out: list[str] = []
    done = False
    for line in live.splitlines(keepends=True):
        if not done and line.strip() == LINOP_SOURCE:
            out.append(AXSHELL_SOURCE + line[len(line.rstrip("\r\n")):])
            done = True
            continue
        out.append(line)
    return "".join(out)


def captured(dotfile: Dotfile, *, home: Path, repo_root: Path = REPO_ROOT) -> bytes | None:
    """The bytes capture would write into the repo; None when the live file does not exist."""
    if dotfile.target is None:
        return None
    live = read_bytes(home / dotfile.target)
    if live is None:
        return None
    if dotfile.rule not in ("hyprland", "hyprlock"):
        return live
    repo = _decode((repo_root / dotfile.source).read_bytes())
    text = _decode(live)
    text = _uncapture_hyprland(text, repo) if dotfile.rule == "hyprland" else _uncapture_hyprlock(text, repo)
    return text.encode("utf-8", "surrogateescape")


def plan_capture(names: Iterable[str], *, home: Path, repo_root: Path = REPO_ROOT) -> DeployPlan:
    plan = DeployPlan("capture")
    for name in dict.fromkeys(names):
        d = get(name)
        if d.target is None:
            plan.notes.append(f"{d.name}: GNOME settings are captured from dconf by the GNOME module (M6a)")
            continue
        new = captured(d, home=home, repo_root=repo_root)
        if new is None:
            plan.notes.append(f"{d.name}: ~/{d.target} does not exist, nothing to capture")
            continue
        repo_file = repo_root / d.source
        plan.changes.append(FileChange(d.name, repo_file, new, read_bytes(repo_file), f"repo:{d.source}",
                                       f"live:~/{d.target}"))
    return plan


def deployed(home: Path) -> list[str]:
    """File dotfiles that exist on this machine (the default selection of ``capture``)."""
    names = []
    for d in (get(n) for n in FILE_DOTFILES):
        if d.target and (home / d.target).exists():
            names.append(d.name)
    return names
