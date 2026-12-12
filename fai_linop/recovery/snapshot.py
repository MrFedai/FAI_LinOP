"""Pre-run filesystem snapshot (REC-012, REC-014, D6 hybrid rollback).

The flow calls ``take_snapshot`` once, right before the first module that really changes something (D30,
``core/flow.py`` ``_prepare_once``, after preflight). Tool choice, first match wins:

1. Snapper with a ``root`` configuration (``/etc/snapper/configs/root``) on a Btrfs root.
2. Timeshift that has been set up (``/etc/timeshift/timeshift.json``; Btrfs or rsync mode).
3. Plain Btrfs, only where it is safe: ``/`` is Btrfs, ``btrfs`` is installed, ``/`` is a subvolume and a
   ``/.snapshots`` directory already exists — a read-only snapshot ``/.snapshots/linop-<run id>`` goes there.
   FAI_LinOP never creates subvolumes or folders in ``/`` for this.

No tool → no snapshot: the run continues with per-file backups only (D6) and says so; the summary says that
Timeshift is in the application list (Essential), never installed on its own here. A snapshot is not
restored automatically: rolling a whole system back needs a reboot and discards everything after it, so
`linop rollback` prints the exact restore command for the owner to run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fai_linop.core.module import Context
from fai_linop.core.runner import CommandRunner, failure_reason
from fai_linop.package.mapping import Catalog, column_for

SNAPPER, TIMESHIFT, BTRFS = "snapper", "timeshift", "btrfs"
SNAPPER_CONFIG = "etc/snapper/configs/root"
TIMESHIFT_CONFIG = "etc/timeshift/timeshift.json"
BTRFS_DIR = ".snapshots"
_TIMESHIFT_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}")


@dataclass(frozen=True)
class SnapshotTool:
    name: str  # snapper | timeshift | btrfs | "" (none)
    reason: str  # why this tool, or why none


@dataclass(frozen=True)
class SnapshotResult:
    taken: bool
    tool: str = ""
    ref: str = ""  # snapper number / timeshift snapshot name / btrfs snapshot path
    message: str = ""

    def __bool__(self) -> bool:
        return self.taken

    @property
    def journal(self) -> dict[str, Any]:
        """Extra journal fields of the run's ``snapshot`` entry (read back by rollback)."""
        return {"tool": self.tool or None, "ref": self.ref or None, "message": self.message or None}


def root_fstype(runner: CommandRunner) -> str:
    res = runner.run(["findmnt", "-n", "-o", "FSTYPE", "/"], mutating=False, timeout=15)
    return res.stdout.strip() if res.ok else ""


def detect_tool(runner: CommandRunner, root: Path = Path("/")) -> SnapshotTool:
    """Read-only: which snapshot tool this machine can use (see module docstring for the order)."""
    fstype = root_fstype(runner)
    if fstype == "btrfs" and runner.which("snapper") and (root / SNAPPER_CONFIG).is_file():
        return SnapshotTool(SNAPPER, "Snapper 'root' configuration on a Btrfs root")
    if runner.which("timeshift") and (root / TIMESHIFT_CONFIG).is_file():
        return SnapshotTool(TIMESHIFT, "Timeshift is set up")
    if fstype == "btrfs":
        if not runner.which("btrfs"):
            return SnapshotTool("", "Btrfs root but btrfs-progs is not installed")
        if not (root / BTRFS_DIR).is_dir():
            return SnapshotTool("", "Btrfs root without Snapper / Timeshift and no /.snapshots folder")
        if not runner.run(["btrfs", "subvolume", "show", "/"], sudo=True, mutating=False, timeout=30).ok:
            return SnapshotTool("", "/ is not a Btrfs subvolume")
        return SnapshotTool(BTRFS, "Btrfs root with /.snapshots")
    if runner.which("snapper") or runner.which("timeshift"):
        return SnapshotTool("", "Snapper / Timeshift installed but not set up")
    return SnapshotTool("", f"no snapshot tool (root filesystem: {fstype or 'unknown'})")


def install_hint(ctx: Context) -> str:
    """The distro-mapped name of the ``timeshift`` package (recovery group, REC-014) — reported, never installed."""
    dist = getattr(ctx.facts.get("system"), "distribution", None)
    if dist is None or dist.family is None:
        return "install a snapshot tool (Timeshift or Snapper) to get filesystem snapshots"
    res = Catalog.load().resolve("timeshift", column_for(dist.family, dist.id), dist.version_id or None)
    if not res.installable:
        return f"no mapped snapshot package for this distribution ({res.reason or res.method})"
    return (f"Timeshift is in the application list (Essential): install '{res.name}' there "
            "and set it up to get filesystem snapshots")


def take_snapshot(ctx: Context, *, root: Path = Path("/")) -> SnapshotResult:
    """Take the pre-run snapshot; never raises for a missing tool or a failed snapshot (per-file backups remain)."""
    log, runner = ctx.log, ctx.runner
    tool = detect_tool(runner, root)
    label = f"FAI_LinOP {ctx.journal.run_id or 'run'}"
    if not tool.name:
        message = f"no filesystem snapshot: {tool.reason}; per-file backups only (D6). {install_hint(ctx)}"
        log.warning(message)
        return SnapshotResult(False, message=message)
    if tool.name == SNAPPER:
        res = runner.run(["snapper", "-c", "root", "create", "--type", "single", "--cleanup-algorithm", "number",
                          "--print-number", "--description", label], sudo=True, timeout=600)
        ref = res.stdout.strip().splitlines()[-1] if res.ok and res.stdout.strip() else ""
    elif tool.name == TIMESHIFT:
        log.info("Taking a Timeshift snapshot (rsync mode can take several minutes)…")
        res = runner.run(["timeshift", "--create", "--scripted", "--comments", label, "--tags", "O"],
                         sudo=True, timeout=3600)
        found = _TIMESHIFT_NAME.search(res.stdout)
        ref = found.group(0) if found else ""
    else:
        target = f"/{BTRFS_DIR}/linop-{ctx.journal.run_id or 'run'}"
        res = runner.run(["btrfs", "subvolume", "snapshot", "-r", "/", target], sudo=True, timeout=600)
        ref = target
    if res.dry_run:
        return SnapshotResult(False, tool.name, message=f"dry run: a {tool.name} snapshot would be taken")
    if not res.ok:
        out = res.stdout.strip().splitlines()  # Timeshift reports its errors on stdout
        reason = failure_reason(res) if res.stderr.strip() or res.timed_out or not out else out[-1]
        message = f"{tool.name} snapshot failed ({reason}); per-file backups only (D6)"
        log.warning(message)
        return SnapshotResult(False, tool.name, message=message)
    message = f"{tool.name} snapshot taken{f': {ref}' if ref else ''} ({tool.reason})"
    log.success(message)
    return SnapshotResult(True, tool.name, ref, message)


def restore_hint(tool: str, ref: str) -> str:
    """How the owner restores the whole system from the pre-run snapshot (never run by FAI_LinOP)."""
    if tool == SNAPPER and ref:
        return f"sudo snapper -c root rollback {ref}   (then reboot)"
    if tool == TIMESHIFT and ref:
        return f"sudo timeshift --restore --snapshot '{ref}'   (then reboot)"
    if tool == BTRFS and ref:
        return (f"read-only snapshot {ref}: boot a rescue system and make it the default subvolume "
                "(btrfs subvolume snapshot + set-default), or copy single files back from it")
    if tool:
        return f"a {tool} snapshot was taken before this run; restore it with {tool}"
    return ""
