"""Files (Nautilus): Ctrl+D moves the selection to the trash (owner 2026-11-30).

Nautilus has no setting for its own shortcuts; a script in ``~/.local/share/nautilus/scripts`` with a line in
``~/.config/nautilus/scripts-accels`` is the supported way to bind a key. Both are FAI_LinOP's own files (not a
dotfile, D8): the script is written whole; in ``scripts-accels`` only our line is added or fixed, other lines stay.
``gio trash`` moves to the trash — nothing is deleted permanently. Nautilus reads the files when it starts.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from fai_linop.core.module import Action, Context
from fai_linop.dotfiles.diff import SAME, FileChange, read_bytes
from fai_linop.fonts.manager import StepOutcome, file_action

SCRIPT_NAME = "Trash"  # shown in the right-click Scripts menu; one word: scripts-accels lines are "<accel> <name>"
SCRIPT = f".local/share/nautilus/scripts/{SCRIPT_NAME}"  # relative to $HOME
ACCELS = ".config/nautilus/scripts-accels"
ACCEL = "<Control>d"
SCRIPT_TEXT = """#!/bin/sh
# FAI_LinOP: Ctrl+D in Files moves the selected files / folders to the trash (gio trash, never a permanent delete)
printf '%s\\n' "$NAUTILUS_SCRIPT_SELECTED_URIS" | while IFS= read -r uri; do
    [ -n "$uri" ] && gio trash -- "$uri"
done
"""


@dataclass
class ChmodAction(Action):
    path: str = ""


def make_executable(ctx: Context, module_id: str, action: Action) -> StepOutcome:
    """chmod 755 the script (a file in the user's own home: no command, no sudo)."""
    assert isinstance(action, ChmodAction)
    if not ctx.dry_run:
        try:
            os.chmod(action.path, 0o755)
        except OSError as exc:
            return StepOutcome(False, f"chmod {action.path}: {exc}")
    return StepOutcome(True)


def accels_text(old: str) -> str:
    """``old`` with exactly one line binding our script to Ctrl+D; every other line kept as it was."""
    lines = [line for line in old.splitlines() if line.split()[1:2] != [SCRIPT_NAME]]
    return "\n".join([*lines, f"{ACCEL} {SCRIPT_NAME}"]) + "\n"


def trash_shortcut_actions(home: Path) -> list[Action]:
    script, accels = home / SCRIPT, home / ACCELS
    actions: list[Action] = []
    change = FileChange(SCRIPT_NAME, script, SCRIPT_TEXT.encode(), read_bytes(script), f"live:~/{SCRIPT}",
                        "generated:Nautilus trash script")
    if change.status != SAME:
        actions.append(file_action(change, f"Files: Ctrl+D script ~/{SCRIPT} (moves the selection to the trash)"))
    if change.status != SAME or not (script.stat().st_mode & 0o100):
        actions.append(ChmodAction(id="nautilus:chmod", kind="chmod", description=f"Make ~/{SCRIPT} executable",
                                   path=str(script), helper=True))
    old = read_bytes(accels)
    new = accels_text(old.decode("utf-8", "replace") if old is not None else "").encode()
    change = FileChange("scripts-accels", accels, new, old, f"live:~/{ACCELS}", "generated:Ctrl+D line")
    if change.status != SAME:
        bind = file_action(change, f"Files: bind Ctrl+D to the trash script in ~/{ACCELS}")
        bind.helper = any(not a.helper for a in actions)  # with the script: one line for the shortcut (D30)
        actions.append(bind)
    return actions
