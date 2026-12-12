"""End-of-run snapshot ``optimize.snapshot`` (REC-017; owner 2026-12-12, v4.2.0 K-1, D38 f).

The last module of the run, after ``optimize.cleanup``: ONE snapshot of the finished, cleaned system — its restore
point. Tool, first match wins:

- what ``recovery/snapshot.py`` ``detect_tool`` finds (Snapper ``root`` config on Btrfs, a set-up Timeshift, Btrfs
  with ``/.snapshots``) → one snapshot with it;
- Timeshift installed but never set up → its first scripted run (``timeshift --create --scripted``) picks the
  default device and mode itself and writes ``/etc/timeshift/timeshift.json`` (A: to be confirmed in a VM). When
  that fails, the report says to set Timeshift up once in its window — FAI_LinOP never writes a guessed config;
- nothing → the module is passed over with a reason (Timeshift is in Applications → Essential).

Space: rsync-mode Timeshift copies the whole root file system, so when the target has less free space than the root
file system uses, no snapshot is taken and the reason is reported. Btrfs snapshots share blocks: no check.
No schedule is turned on. A snapshot is not undone by rollback (``reversible = False``, D6): the journal keeps the
tool, the reference and the message, and the restore command is printed (``restore_hint``). Once ``timeshift.json``
exists, later runs take the pre-run snapshot by themselves (D6).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fai_linop.core.module import Context, Plan
from fai_linop.optimize.base import sys_path
from fai_linop.recovery.snapshot import (BTRFS_DIR, END_OF_RUN, SNAPPER, TIMESHIFT, TIMESHIFT_CONFIG, SnapshotTool,
                                         detect_tool, restore_hint, run_snapshot, snapshot_argv)
from fai_linop.security.base import Outcome, SecurityModule, Step, read_text

LABEL = "FAI_LinOP: after setup"
FIRST_RUN = "first run: sets up Timeshift"
NOT_INSTALLED = "Timeshift is not installed (Applications → Essential)"
SET_UP_ONCE = "set up Timeshift once in its window (Timeshift app), then run `linop -m snapshot`"
NAMES = {SNAPPER: "Snapper", TIMESHIFT: "Timeshift"}  # else Btrfs
GB = 1024 ** 3


def system_root(ctx: Context) -> Path:
    return sys_path(ctx, "/")


def choose(ctx: Context) -> SnapshotTool:
    """Read-only: the tool of the end-of-run snapshot; ``name`` empty = none (``reason`` says why)."""
    tool = detect_tool(ctx.runner, system_root(ctx))
    if tool.name:
        return tool
    if ctx.runner.which("timeshift"):
        return SnapshotTool(TIMESHIFT, FIRST_RUN)
    return SnapshotTool("", NOT_INSTALLED)


def df_bytes(ctx: Context, path: str, column: str) -> int | None:
    res = ctx.runner.run(["df", "-B1", f"--output={column}", path], mutating=False, timeout=15)
    words = res.stdout.split()  # header, value
    return int(words[-1]) if res.ok and len(words) >= 2 and words[-1].isdigit() else None


def timeshift_config(ctx: Context) -> dict[str, Any]:
    text = read_text(ctx, system_root(ctx) / TIMESHIFT_CONFIG)
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def space_check(ctx: Context, tool: SnapshotTool) -> tuple[bool, str]:
    """(enough room, line for the summary). Only rsync-mode Timeshift copies files; a first run is checked on ``/``
    (Timeshift picks the system disk by default)."""
    if tool.name != TIMESHIFT:
        return True, ""
    target = "/"
    if tool.reason != FIRST_RUN:
        config = timeshift_config(ctx)
        if str(config.get("btrfs_mode", "")).lower() == "true":
            return True, ""
        uuid = str(config.get("backup_device_uuid") or "")
        if uuid:
            res = ctx.runner.run(["findmnt", "-n", "-o", "TARGET", "--source", f"UUID={uuid}"], mutating=False,
                                 timeout=15)
            mounts = res.stdout.split() if res.ok else []
            if not mounts:
                return True, "free space: the Timeshift device is not mounted now, so Timeshift checks it itself"
            target = mounts[0]
    used, free = df_bytes(ctx, "/", "used"), df_bytes(ctx, target, "avail")
    if used is None or free is None:
        return True, "free space could not be read (df); Timeshift checks it itself"
    if free < used:
        return False, (f"no snapshot: {free / GB:.1f} GB free on {target}, the root file system uses {used / GB:.1f} GB "
                       "(rsync copies it all)")
    return True, ""


class SnapshotModule(SecurityModule):
    id = END_OF_RUN
    title = "System snapshot"
    ask = "Take a system snapshot"
    summary = "a restore point of the finished system; rsync mode can take minutes and ~10–30 GB"
    order = 995  # after optimize.cleanup (990): the snapshot of the cleaned system
    menu = "optimize"
    reversible = False  # a taken snapshot is reported, never undone (D6)
    features = ("REC-017",)

    def skip_reason(self, ctx: Context) -> str:
        tool = choose(ctx)
        return "" if tool.name else tool.reason

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        tool = choose(ctx)
        if not tool.name:
            plan.notes.append(f"no snapshot: {tool.reason}")
            return plan
        enough, line = space_check(ctx, tool)
        if line:
            plan.notes.append(line)
        if not enough:
            return plan
        first = tool.reason == FIRST_RUN
        target = f"/{BTRFS_DIR}/linop-{ctx.journal.run_id or 'run'}-after-setup"
        what = f"Take a {NAMES.get(tool.name, 'Btrfs')} snapshot of the finished system"
        plan.actions.append(Step(
            "snapshot.take", f"{what}{f' ({FIRST_RUN})' if first else ''}", kind="command", reversible=False,
            argv=snapshot_argv(tool.name, LABEL, target), sudo=True, timeout=3600,
            run=lambda c, step: self._take(c, tool, target),
            details=[tool.reason, "no schedule is turned on; rollback does not undo a snapshot, it prints how "
                     "to restore it"]))
        return plan

    def _take(self, ctx: Context, tool: SnapshotTool, target: str) -> Outcome:
        first = tool.reason == FIRST_RUN
        name = NAMES.get(tool.name, "Btrfs")
        if ctx.dry_run:  # no command at all, not even a recorded one
            message = f"would take a {name} snapshot{f' ({FIRST_RUN})' if first else ''}"
            ctx.log.info(f"{self.title}: {message}")
            return Outcome(True, message)
        result = run_snapshot(ctx, tool, LABEL, target)
        extra = {k: v for k, v in result.journal.items() if k != "message"}  # tool, ref
        if not result.taken:
            return Outcome(False, f"{result.message}{f'; {SET_UP_ONCE}' if first else ''}", extra)
        message = result.message
        if first and not (system_root(ctx) / TIMESHIFT_CONFIG).is_file():
            message += f"; Timeshift kept no settings — {SET_UP_ONCE}"
            ctx.log.warning(f"{self.title}: {message}")
        else:
            ctx.log.success(f"{self.title}: {message}")
        hint = restore_hint(result.tool, result.ref)
        if hint:
            ctx.log.info(f"  restore it later: {hint}")
        return Outcome(True, message, extra)
