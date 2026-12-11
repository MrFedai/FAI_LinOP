"""Shared pieces of the security modules (M8a, D23: everything kept, everything opt-in).

- ``Step``: one plan line. A step writes a root-owned file (``path`` + ``content``: verified backup first, then
  ``sudo install`` through the CommandRunner — never ``open()`` on a system file), runs its ``argv``, or calls
  ``run`` (work that needs apply-time data: the USBGuard policy, the strap.sh checksum). ``undo`` holds the commands
  rollback runs when the step completed.
- ``SecurityModule``: ``apply`` runs the steps in order and journals each one (started / completed / failed, with
  its undo commands and file backup); the first failure stops the module and the later steps are reported as not
  run. ``rollback`` restores or removes the files the module wrote (newest first), then runs the recorded undo
  commands (newest first). Package installs and ONE-WAY steps are never claimed to be rolled back (D6, D16).
- ``typed_question``: the D23 typed confirmation. It is asked inside the interactive flow and kept for this run
  only (never read back from the profile), so an unattended run (`linop apply`) skips the step with the reason.
- Read-only probes: systemd units, files the user may not be allowed to read, the ``[security] items`` defaults.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from rich.markup import escape
from rich.prompt import Confirm, Prompt

from fai_linop.core.backup import BackupRecord
from fai_linop.core.errors import LinopError
from fai_linop.core.module import Action, Context, Module, ModuleResult, Plan, Question
from fai_linop.core.runner import CommandRunner
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED, STARTED
from fai_linop.fonts.manager import distribution, package_manager
from fai_linop.package.base import INSTALL_TIMEOUT
from fai_linop.require.resolver import home_of

ROOT = "security.root"  # ctx.facts: system root ("/"; tests point it into tmp_path)
HOME = "security.home"  # ctx.facts: the user's home (default $HOME)
CONFIRMED = "security.confirmed"  # ctx.facts: typed confirmations given in THIS run
UNATTENDED = ("needs the typed confirmation (D23), which only the interactive flow asks "
              "(`linop` → Cybersecurity); step skipped")


# ===================================================================== steps
@dataclass
class Outcome:
    ok: bool
    message: str = ""
    extra: dict[str, Any] = field(default_factory=dict)  # journal fields (path, backup, created, rc …)


StepRun = Callable[[Context, "Step"], Outcome]


@dataclass
class Step(Action):
    path: str = ""
    content: str | None = None
    mode: str = "0644"
    undo: tuple[tuple[str, ...], ...] = ()
    run: StepRun | None = field(default=None, compare=False, repr=False)
    timeout: float | None = None


# ===================================================================== context helpers
def sys_path(ctx: Context, absolute: str | Path) -> Path:
    """A system path under the run's root (``/`` on a real system)."""
    root = Path(ctx.facts.get(ROOT, "/"))
    return root / str(absolute).lstrip("/")


def home(ctx: Context) -> Path:
    return Path(ctx.facts.get(HOME) or home_of())


def family(ctx: Context) -> str | None:
    dist = distribution(ctx)
    return getattr(dist, "family", None)


def wanted(ctx: Context, item: str) -> bool:
    """Default of a step's question: on only when the profile lists it in ``[security] items`` (D23, D26)."""
    items = ctx.profile.setting("security", "items")
    return isinstance(items, list) and item in items


def unit_state(runner: CommandRunner, verb: str, unit: str) -> str:
    return runner.run(["systemctl", verb, unit], mutating=False).stdout.strip()


def is_active(runner: CommandRunner, unit: str) -> bool:
    return unit_state(runner, "is-active", unit) == "active"


def is_enabled(runner: CommandRunner, unit: str) -> bool:
    return unit_state(runner, "is-enabled", unit) == "enabled"


def first_active(runner: CommandRunner, units: Iterable[str]) -> str | None:
    return next((u for u in units if is_active(runner, u)), None)


def read_text(ctx: Context, path: Path) -> str | None:
    """Content of a (system) file, read with sudo through the runner when the user may not read it; None = absent."""
    if path.is_file() and os.access(path, os.R_OK):
        return path.read_text(encoding="utf-8", errors="replace")
    if path.is_file() or (path.parent.exists() and not os.access(path.parent, os.X_OK)):
        res = ctx.runner.run(["cat", str(path)], sudo=True, mutating=False)
        return res.stdout if res.ok else None
    return None


def install_plan(ctx: Context, module_id: str, ids: Sequence[str], *, approved: Iterable[str] = ()) -> Plan:
    """Package Actions + notes for logical ids (data/packages.toml); installed ones are skipped (idempotent)."""
    pkg = package_manager(ctx).plan_install(list(ids), approved=list(approved), module_id=module_id)
    plan = Plan(module_id, list(pkg.actions), list(pkg.notes))
    if pkg.aur_review:
        plan.notes.append(f"AUR: review the PKGBUILD of {', '.join(pkg.aur_review)} before it is built")
    return plan


def resolvable(ctx: Context, pid: str) -> tuple[bool, str]:
    """Can the logical id install here? (False, reason) when the mapping says unavailable / unknown."""
    res = package_manager(ctx).resolve([pid])[0]
    if res.method in ("unavailable", "unknown"):
        return False, res.reason
    return True, ""


# ===================================================================== files
def write_file(ctx: Context, path: Path, content: str, mode: str = "0644") -> Outcome:
    """Back up ``path`` (verified copy) and replace it with ``content`` through ``sudo install``; dry run writes nothing."""
    current = read_text(ctx, path)
    extra: dict[str, Any] = {"path": str(path)}
    if current == content:
        return Outcome(True, "already up to date", extra)
    extra["created"] = current is None
    if current is not None:
        extra["backup"] = asdict(ctx.backup.backup(path))
    staging = ctx.paths.run_dir(ctx.journal.run_id or "staging") / "staging" / path.name
    if not ctx.dry_run:
        staging.parent.mkdir(parents=True, exist_ok=True)
        staging.write_text(content, encoding="utf-8")
        staging.chmod(0o600)
    res = ctx.runner.run(["install", "-D", "-m", mode, str(staging), str(path)], sudo=True)
    return Outcome(res.ok, "" if res.ok else f"writing {path} failed (exit code {res.returncode})", extra)


def restore_file(ctx: Context, entry: dict[str, Any]) -> Outcome:
    """Rollback of one file step: put the backup back (bytes, mode, owner) or remove a file FAI_LinOP created."""
    path = str(entry["path"])
    if entry.get("user_file"):  # a file in $HOME FAI_LinOP created (no sudo needed)
        if not ctx.dry_run:
            Path(path).unlink(missing_ok=True)
        return Outcome(True)
    if entry.get("backup"):
        record = BackupRecord(**entry["backup"])
        if not ctx.backup.verify(record):
            return Outcome(False, f"backup of {path} is missing or does not verify; not restored")
        argv = ["install", "-m", format(record.mode, "o"), "-o", str(record.uid), "-g", str(record.gid),
                record.copy, path]
    elif entry.get("created"):
        argv = ["rm", "-f", path]
    else:
        return Outcome(True, "unchanged")
    res = ctx.runner.run(argv, sudo=True)
    return Outcome(res.ok, "" if res.ok else f"restoring {path} failed (exit code {res.returncode})")


# ===================================================================== execution
def execute(ctx: Context, action: Action) -> Outcome:
    run = getattr(action, "run", None)
    if run is not None:
        return run(ctx, action)
    path, content = getattr(action, "path", ""), getattr(action, "content", None)
    if action.kind == "backup" and path:  # PathAction from package/repos.py
        if Path(path).is_file():
            return Outcome(True, extra={"backup": asdict(ctx.backup.backup(Path(path)))})
        return Outcome(True)
    if action.kind == "file" and path and content is not None:
        return write_file(ctx, Path(path), content, getattr(action, "mode", "0644"))
    if action.argv:
        timeout = INSTALL_TIMEOUT if action.kind == "package" else getattr(action, "timeout", None)
        res = ctx.runner.run(action.argv, sudo=action.sudo, mutating=action.mutating, timeout=timeout)
        return Outcome(res.ok, "" if res.ok else f"exit code {res.returncode}", {"rc": res.returncode})
    return Outcome(True, "nothing to execute")


class SecurityModule(Module):
    menu = "security"

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        result = ModuleResult(self.id)
        steps = list(plan.actions)
        for index, action in enumerate(steps):
            ctx.journal.record(self.id, action.id, STARTED, kind=action.kind, phase="apply",
                               reversible=action.reversible, one_way=action.one_way or None)
            try:
                out = execute(ctx, action)
            except LinopError as exc:
                out = Outcome(False, str(exc))
            undo = [list(argv) for argv in getattr(action, "undo", ())] if out.ok else []
            ctx.journal.record(self.id, action.id, COMPLETED if out.ok else FAILED, kind=action.kind, phase="apply",
                               undo=undo or None, message=out.message or None, one_way=action.one_way or None,
                               dry_run=ctx.dry_run or None, **out.extra)
            if out.ok:
                result.done.append(action.id)
                result.needs_reboot = result.needs_reboot or action.needs_reboot
                continue
            result.failed.append(action.id)
            result.messages.append(f"{action.id}: {out.message}")
            ctx.log.error(f"{self.title}: {action.description} — {out.message}")
            result.messages += [f"{later.id}: not run because {action.id} failed" for later in steps[index + 1:]]
            break
        if any(a.kind == "package" for a in steps if a.id in result.done):
            result.messages.append("package installs are not rolled back automatically (D6)")
        if result.failed:
            result.status = FAILED if not result.done else "partial"
        return result

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        result = ModuleResult(self.id)
        mine = [e for e in entries if e.get("module") == self.id and e.get("phase") == "apply"
                and e.get("status") == COMPLETED and not e.get("dry_run")]
        for entry in reversed(mine):  # files first: an undo command may reload what the file configured
            if entry.get("path") and (entry.get("backup") or entry.get("created")):
                out = restore_file(ctx, entry)
                (result.done if out.ok else result.failed).append(f"restore:{entry['path']}")
                if not out.ok:
                    result.messages.append(out.message)
        for entry in reversed(mine):
            for argv in entry.get("undo") or ():
                res = ctx.runner.run([str(a) for a in argv], sudo=True)
                if not res.ok:
                    result.failed.append(f"undo:{entry['action']}")
                    result.messages.append(f"undo of {entry['action']} failed: {' '.join(argv)}")
                    break
            else:
                if entry.get("undo"):
                    result.done.append(f"undo:{entry['action']}")
        one_way = [e["action"] for e in mine if e.get("one_way")]
        if one_way:
            result.messages.append(f"not undone (ONE-WAY, D16): {', '.join(one_way)}")
        if any(e.get("kind") == "package" for e in mine):
            result.messages.append("package installs are not rolled back (D6)")
        if result.failed:
            result.status = FAILED if not result.done else "partial"
        elif not result.done:
            result.status = SKIPPED
            result.messages.append(f"{self.id}: nothing recorded that can be rolled back")
        return result


# ===================================================================== typed confirmation (D23)
@dataclass(frozen=True)
class TypedQuestion(Question):
    """A yes/no question followed by a typed word (ConsoleUI calls ``picker(console, stream, default)``)."""

    picker: Callable[[Any, Any, Any], Any] | None = field(default=None, compare=False)
    word: str = ""


def typed_question(ctx: Context, key: str, prompt: str, *, word: str, warning: str, default: bool,
                   detail: str = "") -> TypedQuestion:
    """``key`` is saved in the profile as the wish; the confirmation itself is kept in ``ctx.facts`` for this run."""

    def pick(console: Any, stream: Any, previous: Any) -> bool:
        confirmed = ctx.facts.setdefault(CONFIRMED, set())
        confirmed.discard(key)
        if not Confirm.ask(escape(prompt), default=bool(previous), console=console, stream=stream):
            return False
        console.print(f"[bold yellow]{escape(warning)}[/]")
        typed = Prompt.ask(f"Type {word} to confirm (anything else skips this step)", default="",
                           show_default=False, console=console, stream=stream)
        if typed.strip() != word:
            console.print("Not confirmed: this step is skipped.", style="yellow")
            ctx.log.record("info", f"{prompt} -> typed confirmation refused", key=key)
            return False
        confirmed.add(key)
        ctx.log.record("info", f"{prompt} -> typed confirmation given", key=key)
        return True

    return TypedQuestion(key, prompt, kind="typed", default=default, picker=pick, word=word, detail=detail)


def confirmed(ctx: Context, key: str) -> bool:
    return key in ctx.facts.get(CONFIRMED, set())
