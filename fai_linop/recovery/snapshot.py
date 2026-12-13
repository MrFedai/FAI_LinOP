"""Pre-run filesystem snapshot (REC-012, REC-014, D6 hybrid rollback).

The flow calls ``take_snapshot`` once, right before the first module that really changes something (D30,
``core/flow.py`` ``_prepare_once``, after preflight). Tool choice, first match wins:

1. Snapper with a ``root`` configuration (``/etc/snapper/configs/root``) on a Btrfs root.
2. Timeshift that has been set up (``/etc/timeshift/timeshift.json``; Btrfs or rsync mode).
3. Plain Btrfs, only where it is safe: ``/`` is Btrfs, ``btrfs`` is installed, ``/`` is a subvolume and a
   ``/.snapshots`` directory already exists — a read-only snapshot ``/.snapshots/linop-<run id>`` goes there.
   FAI_LinOP never creates subvolumes or folders in ``/`` for this.

At the start of a run only an instant (copy-on-write) snapshot is taken (owner 2026-12-13, v4.4.0 K-1: "it keeps us
waiting"): a Timeshift in rsync mode copies the whole root file system, so it is passed over there and the order
goes on — a plain Btrfs snapshot when it is safe, else none (one screen line, per-file backups, D6). Timeshift's mode
is read from ``timeshift.json`` (``"btrfs_mode" : "true"``, a string as Timeshift writes it); unreadable, broken or
without the key -> rsync. Snapper comes before Timeshift anyway. The end-of-run snapshot keeps every tool.

No tool → no snapshot: the run continues with per-file backups only (D6) and says so; the summary says that
Timeshift is in the application list (Essential), never installed on its own here. A snapshot is not
restored automatically: rolling a whole system back needs a reboot and discards everything after it, so
`linop rollback` prints the exact restore command for the owner to run.

The end-of-run snapshot (``optimize.snapshot``, K-1) uses the same ``snapshot_argv`` / ``run_snapshot``; it also
covers a Timeshift that is installed but not set up (its first scripted run sets it up), so later runs get the
pre-run snapshot by themselves.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fai_linop.core.flow import RUN_PLANS_FACT, SNAPSHOT_NONE
from fai_linop.core.module import Context
from fai_linop.core.runner import CommandRunner, failure_reason
from fai_linop.core.state import COMPLETED
from fai_linop.package.base import Step, register_progress, run_with_progress
from fai_linop.package.mapping import Catalog, column_for

SNAPPER, TIMESHIFT, BTRFS = "snapper", "timeshift", "btrfs"
END_OF_RUN = "optimize.snapshot"  # the module that takes the snapshot of the finished system (K-1)
SNAPPER_CONFIG = "etc/snapper/configs/root"
TIMESHIFT_CONFIG = "etc/timeshift/timeshift.json"
BTRFS_DIR = ".snapshots"
_TIMESHIFT_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}")
SNAPSHOT_NAMES = {SNAPPER: "Snapper", TIMESHIFT: "Timeshift"}  # else Btrfs
# why no snapshot is taken at the start of a run with a Timeshift in rsync mode (K-1 v4.4.0), and its screen line
TIMESHIFT_RSYNC = "Timeshift (rsync) is slow"
RSYNC_LINE = "no start snapshot (Timeshift rsync is slow) · file backups"  # with "! " exactly 60 columns

# Timeshift progress (v4.3.2 K-4), candidate format: rsync mode prints ``Synching files with rsync...`` and then
# ``45.23% complete (2m 10s remaining)`` lines (``\r``-separated); without them: the stage + elapsed time.
_TS_PERCENT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)%\s+complete(?:\s*\((.+?)\s+remaining\))?")
_TS_STAGES = (("Estimating system size", "Estimating size"), ("Synching files", "Copying files"),
              ("Creating new snapshot", "Creating snapshot"), ("Creating new backup", "Creating snapshot"),
              ("Saving to device", "Saving"))


def parse_timeshift(line: str) -> Step | None:
    """One Timeshift output line -> a progress Step (its own percent; its remaining time is left to the ETA)."""
    found = _TS_PERCENT_RE.search(line)
    if found is not None:
        return Step("Copying files", float(found.group(1)))
    text = line.strip()
    stage = next((phase for start, phase in _TS_STAGES if text.startswith(start)), "")
    return Step(stage) if stage else None


register_progress(TIMESHIFT, parse_timeshift)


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


def timeshift_btrfs_mode(runner: CommandRunner, root: Path = Path("/")) -> bool:
    """Read-only: True only when ``timeshift.json`` says ``"btrfs_mode" : "true"`` (Timeshift writes every value as a
    string; a JSON ``true`` counts too). Unreadable, broken JSON or no key -> False (rsync: not taken at the start)."""
    path = root / TIMESHIFT_CONFIG
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except PermissionError:  # a root-only file: read through the runner (preflight took the sudo password)
        res = runner.run(["cat", str(path)], sudo=True, mutating=False, timeout=15)
        text = res.stdout if res.ok else ""
    except OSError:
        return False
    try:
        config = json.loads(text or "{}")
    except ValueError:
        return False
    return isinstance(config, dict) and str(config.get("btrfs_mode", "")).lower() == "true"


def detect_tool(runner: CommandRunner, root: Path = Path("/"), *, at_start: bool = False) -> SnapshotTool:
    """Read-only: which snapshot tool this machine can use (see module docstring for the order). ``at_start``: the
    pre-run snapshot — a Timeshift in rsync mode is passed over (K-1 v4.4.0) and the order goes on."""
    fstype = root_fstype(runner)
    if fstype == "btrfs" and runner.which("snapper") and (root / SNAPPER_CONFIG).is_file():
        return SnapshotTool(SNAPPER, "Snapper 'root' configuration on a Btrfs root")
    slow = ""
    if runner.which("timeshift") and (root / TIMESHIFT_CONFIG).is_file():
        if not at_start:
            return SnapshotTool(TIMESHIFT, "Timeshift is set up")
        if timeshift_btrfs_mode(runner, root):
            return SnapshotTool(TIMESHIFT, "Timeshift is set up (Btrfs mode)")
        slow = TIMESHIFT_RSYNC
    if fstype == "btrfs":
        if not runner.which("btrfs"):
            return SnapshotTool("", slow or "Btrfs root but btrfs-progs is not installed")
        if not (root / BTRFS_DIR).is_dir():
            return SnapshotTool("", slow or "Btrfs root without Snapper / Timeshift and no /.snapshots folder")
        if not runner.run(["btrfs", "subvolume", "show", "/"], sudo=True, mutating=False, timeout=30).ok:
            return SnapshotTool("", slow or "/ is not a Btrfs subvolume")
        return SnapshotTool(BTRFS, "Btrfs root with /.snapshots" + (" (Timeshift is in rsync mode)" if slow else ""))
    if slow:
        return SnapshotTool("", slow)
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


def snapshot_argv(tool: str, label: str, btrfs_target: str = "") -> tuple[str, ...]:
    """The one command that takes a ``tool`` snapshot (run with sudo). Timeshift's ``--create --scripted`` on a
    machine where it was never set up picks a device and mode itself and writes ``timeshift.json`` (first run)."""
    if tool == SNAPPER:
        return ("snapper", "-c", "root", "create", "--type", "single", "--cleanup-algorithm", "number",
                "--print-number", "--description", label)
    if tool == TIMESHIFT:
        return ("timeshift", "--create", "--scripted", "--comments", label, "--tags", "O")
    return ("btrfs", "subvolume", "snapshot", "-r", "/", btrfs_target)


def run_snapshot(ctx: Context, tool: SnapshotTool, label: str, btrfs_target: str = "") -> SnapshotResult:
    """Take one ``tool`` snapshot (pre-run and end-of-run); never raises, a failure is in the result's message."""
    if tool.name == TIMESHIFT:  # the bar shows the progress; the log file keeps the note
        ctx.log.debug("Taking a Timeshift snapshot (rsync mode can take several minutes)…")
    res = run_with_progress(ctx, snapshot_argv(tool.name, label, btrfs_target), sudo=True,
                            label=f"{SNAPSHOT_NAMES.get(tool.name, 'Btrfs')} snapshot",
                            timeout=3600 if tool.name == TIMESHIFT else 600)
    if tool.name == SNAPPER:
        ref = res.stdout.strip().splitlines()[-1] if res.ok and res.stdout.strip() else ""
    elif tool.name == TIMESHIFT:
        found = _TIMESHIFT_NAME.search(res.stdout)
        ref = found.group(0) if found else ""
    else:
        ref = btrfs_target
    if res.dry_run:
        return SnapshotResult(False, tool.name, message=f"dry run: a {tool.name} snapshot would be taken")
    if not res.ok:
        out = res.stdout.strip().splitlines()  # Timeshift reports its errors on stdout
        reason = failure_reason(res) if res.stderr.strip() or res.timed_out or not out else out[-1]
        return SnapshotResult(False, tool.name, message=f"{tool.name} snapshot failed ({reason})")
    return SnapshotResult(True, tool.name, ref, f"{tool.name} snapshot taken{f': {ref}' if ref else ''} ({tool.reason})")


def _timeshift_package(ctx: Context) -> str:
    dist = getattr(ctx.facts.get("system"), "distribution", None)
    if dist is None or dist.family is None:
        return TIMESHIFT
    res = Catalog.load().resolve("timeshift", column_for(dist.family, dist.id), dist.version_id or None)
    return res.name if res.installable and res.name else TIMESHIFT


def no_snapshot_line(ctx: Context, reason: str = "") -> str:
    """The ONE screen line when no pre-run snapshot is taken (owner 2026-12-13, v4.3.2 #6), worded from this run's
    plans (``RUN_PLANS_FACT``): ``optimize.snapshot`` selected -> "snapshot at the end of this run"; a Timeshift in
    rsync mode passed over (``reason``, K-1 v4.4.0) -> says so, never "install it"; Timeshift installed in this run
    -> says so; never "install it" when this run already does. The log has the full text."""
    plans = ctx.facts.get(RUN_PLANS_FACT) or []
    if any(mid == END_OF_RUN for mid, _ in plans):
        return "no snapshot now: snapshot at the end of this run"
    if reason == TIMESHIFT_RSYNC:
        return RSYNC_LINE
    package = _timeshift_package(ctx)
    if any(package in action.argv for _, plan in plans for action in plan.actions):
        return f"{SNAPSHOT_NONE}; Timeshift is installed in this run"
    return f"{SNAPSHOT_NONE} (Timeshift in Applications adds snapshots)"


def take_snapshot(ctx: Context, *, root: Path = Path("/")) -> SnapshotResult:
    """Take the pre-run snapshot; never raises for a missing tool or a failed snapshot (per-file backups remain)."""
    log = ctx.log
    tool = detect_tool(ctx.runner, root, at_start=True)
    if tool.reason == TIMESHIFT_RSYNC:  # K-1 v4.4.0: passed over on purpose — ONE screen line, no install hint
        message = (f"no filesystem snapshot at the start: {TIMESHIFT_RSYNC} (rsync copies the whole root file "
                   "system); per-file backups only (D6)")
        log.warning(message, short=no_snapshot_line(ctx, TIMESHIFT_RSYNC))  # "! …", one line, never cut at 60
        return SnapshotResult(False, message=message)
    if not tool.name:
        message = f"no filesystem snapshot: {tool.reason}; per-file backups only (D6). {install_hint(ctx)}"
        # owner 2026-12-13 (v4.3.2): a state, not a fault — the log file and -v only (D6 unchanged: the run's
        # summary still records "no snapshot"); a snapshot that FAILED below stays a warning
        log.debug(f"{no_snapshot_line(ctx)} — {message}")
        return SnapshotResult(False, message=message)
    run_id = ctx.journal.run_id or "run"
    result = run_snapshot(ctx, tool, f"FAI_LinOP {run_id}", f"/{BTRFS_DIR}/linop-{run_id}")
    if result.taken:
        log.success(result.message)
    elif result.tool and not result.message.startswith("dry run"):
        result = SnapshotResult(False, result.tool, message=f"{result.message}; per-file backups only (D6)")
        log.warning(result.message, short=result.message)  # one screen line ("…"), the whole reason in the log
    return result


def end_of_run_hint(entries: list[dict[str, Any]]) -> str:
    """How to restore the snapshot ``optimize.snapshot`` took in a run (``linop rollback`` names it, K-1)."""
    entry = next((e for e in entries if e.get("module") == END_OF_RUN and e.get("status") == COMPLETED
                  and e.get("tool") and not e.get("dry_run")), None)
    return restore_hint(str(entry["tool"]), str(entry.get("ref") or "")) if entry else ""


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
