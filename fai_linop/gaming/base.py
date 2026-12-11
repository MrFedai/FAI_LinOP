"""Shared pieces of the gaming modules (M8b).

- Paths: system files are read under ``ctx.facts["gaming.root"]`` (``/`` on a real system; tests point it into
  ``tmp_path``), the user's files under ``ctx.facts["gaming.home"]`` (default ``$HOME``).
- Approvals: a driver step, a third-party / optional source and the modeset drop-in each need their OWN explicit
  yes (brief phase 8: "Do not install GPU drivers without explicit user confirmation"). The yes is asked inside
  the interactive flow and kept in ``ctx.facts`` for THIS run only; the profile keeps the wish as the next default.
  An unattended run (`linop apply`) therefore never installs a driver: the step is skipped with the reason.
- ``GamingModule``: the ordered step runner shared with the security modules (``security/base.py``: journal,
  verified backup before a root file is replaced, undo commands, first failure stops the rest). It adds files in
  the user's home (``home_file``: backup + restore without sudo) and remembers which repositories a gaming module
  enabled in this run, so the second module does not plan the same repository again.
- No desktop dependency anywhere (D12): nothing here reads the session except to print it in the report.
"""

from __future__ import annotations

import getpass
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from rich.prompt import Confirm

from fai_linop.core.backup import BackupRecord
from fai_linop.core.errors import LinopError
from fai_linop.core.module import Action, Context, ModuleResult, Question
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED
from fai_linop.detect.gpu import GPU, GPUs, detect_gpus
from fai_linop.package import PackageManager
from fai_linop.require.resolver import home_of
from fai_linop.security.base import Outcome, SecurityModule, Step
from fai_linop.ui.keys import question_text

ROOT = "gaming.root"  # ctx.facts: system root ("/"; tests point it into tmp_path)
HOME = "gaming.home"  # ctx.facts: the user's home (default $HOME)
USER = "gaming.user"  # ctx.facts: the user name (default: the login running linop, D15)
APPROVED = "gaming.approved"  # ctx.facts: {key: bool} explicit answers given in THIS run
ENABLED_REPOS = "gaming.repos_enabled"  # ctx.facts: repositories a gaming module enabled in THIS run
UNATTENDED = ("needs your explicit yes, which only the interactive flow asks (`linop` → Gaming); "
              "skipped in an unattended run")


# ===================================================================== context helpers
def root(ctx: Context) -> Path:
    return Path(ctx.facts.get(ROOT, "/"))


def sys_path(ctx: Context, absolute: str) -> Path:
    """A system path under the run's root (``/`` on a real system)."""
    return root(ctx) / absolute.lstrip("/")


def home(ctx: Context) -> Path:
    return Path(ctx.facts.get(HOME) or home_of())


def user(ctx: Context) -> str:
    return str(ctx.facts.get(USER) or getpass.getuser())


def system(ctx: Context) -> Any:
    return ctx.facts.get("system")


def gpus(ctx: Context) -> GPUs:
    """The detected GPUs (M2); detected once here when the run has no detection facts (read-only)."""
    found = getattr(system(ctx), "gpus", None)
    if isinstance(found, GPUs):
        return found
    cached = ctx.facts.get("gaming.gpus")
    if not isinstance(cached, GPUs):
        cached = detect_gpus(ctx.runner, root(ctx))
        ctx.facts["gaming.gpus"] = cached
    return cached


def session_text(ctx: Context) -> str:
    session = getattr(system(ctx), "session", None)
    if session is None:
        return "not detected"
    desktop = getattr(session, "desktop_name", "none")
    return f"{desktop} ({getattr(session, 'session_type', 'tty')})"


def read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


# ===================================================================== approvals
@dataclass(frozen=True)
class ApprovalQuestion(Question):
    """A yes/no question whose yes counts for this run only (ConsoleUI calls ``picker(console, stream, default)``)."""

    picker: Callable[[Any, Any, Any], Any] | None = field(default=None, compare=False)


def approval_question(ctx: Context, key: str, prompt: str, detail: str = "") -> ApprovalQuestion:
    def pick(console: Any, stream: Any, previous: Any) -> bool:
        answer = Confirm.ask(question_text(prompt), default=bool(previous), console=console, stream=stream)
        ctx.facts.setdefault(APPROVED, {})[key] = answer
        ctx.log.record("info", f"{prompt} -> {'yes' if answer else 'no'}", key=key, approval=True)
        return answer

    return ApprovalQuestion(key, prompt, kind="bool", default=False, picker=pick, detail=detail)


def approve(ctx: Context, key: str, value: bool = True) -> None:
    ctx.facts.setdefault(APPROVED, {})[key] = value


def asked(ctx: Context, key: str) -> bool:
    return key in ctx.facts.get(APPROVED, {})


def approved(ctx: Context, answers: dict[str, Any], key: str) -> tuple[bool, str]:
    """(True, "") only when the yes was given in this run (and the answer, when there is one, is yes);
    else (False, why). A key another gaming module asked in this run counts here too (asked once per run)."""
    given = ctx.facts.get(APPROVED, {})
    if given.get(key) is True and answers.get(key, True):
        return True, ""
    if key in given or answers.get(key) is False:
        return False, "not approved (answered no)"
    return False, UNATTENDED


# ===================================================================== repositories enabled in this run
def drop_enabled_repos(ctx: Context, actions: Sequence[Action]) -> list[Action]:
    """Leave out repository Actions another gaming module already completed in this run."""
    done: set[str] = ctx.facts.get(ENABLED_REPOS, set())
    return [a for a in actions if not any(a.id == f"repo.{r}" or a.id.startswith(f"repo.{r}-") for r in done)]


def _repos_of(action_ids: Iterable[str]) -> set[str]:
    out = set()
    for aid in action_ids:
        if aid == "repo.multilib-sync":
            out.add("multilib")
        elif aid.startswith("repo.rpmfusion-"):
            out.add(aid[len("repo."):])
    return out


# ===================================================================== home files
def write_home_file(ctx: Context, step: Step) -> Outcome:
    """A file in the user's home: verified backup of the old one, then the new content (no sudo)."""
    path = Path(step.path)
    current = read(path) if path.is_file() else None
    extra: dict[str, Any] = {"path": str(path), "home_file": True}
    if current == step.content:
        return Outcome(True, "already up to date", extra)
    extra["created"] = current is None
    if current is not None:
        extra["backup"] = asdict(ctx.backup.backup(path))
    if not ctx.dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(step.content or "", encoding="utf-8")
    return Outcome(True, "", extra)


def _restore_home_file(ctx: Context, entry: dict[str, Any]) -> Outcome:
    path = Path(str(entry["path"]))
    if entry.get("backup"):
        record = BackupRecord(**entry["backup"])
        try:
            ctx.backup.restore(record)
        except LinopError as exc:
            return Outcome(False, str(exc))
        return Outcome(True)
    if entry.get("created") and not ctx.dry_run:
        path.unlink(missing_ok=True)
    return Outcome(True)


# ===================================================================== driver providers (arch.py, apt.py, fedora.py)
MAXWELL_MIN_DEVICE = 0x1340  # approximate PCI device-id start of Maxwell (GM108); Turing+ = NVIDIA_OPEN_MIN_DEVICE


def nvidia_generation(gpu: GPU) -> str:
    """turing+ (open kernel modules) · maxwell-volta (580xx legacy branch) · kepler-or-older (no current driver).
    From PCI device-id ranges (approximate below Turing; the open-module threshold is verified, M2)."""
    if gpu.nvidia_open_capable:
        return "turing+"
    return "maxwell-volta" if gpu.device_id >= MAXWELL_MIN_DEVICE else "kepler-or-older"


@dataclass
class DriverStep:
    """One driver step with its own yes. ``ids`` = logical ids of data/packages.toml (names per distro live only
    there); ``actions`` = extra commands (``ubuntu-drivers install``); ``reason`` = why nothing is planned."""

    key: str  # approval key: nvidia | amd | intel
    title: str
    recommended: str = ""  # what the report recommends for this GPU
    ids: tuple[str, ...] = ()
    actions: list[Action] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    kernel_module: bool = False  # out-of-tree module (DKMS / akmod / prebuilt): the Secure Boot note applies
    reason: str = ""

    @property
    def installs(self) -> bool:
        return bool(self.ids or self.actions) and not self.reason


class DriverProvider:
    """Driver knowledge of one distro (mapping column). Subclasses fill ``nvidia`` / ``mesa`` and the 32-bit note."""

    columns: ClassVar[tuple[str, ...]] = ()
    # repositories asked about even when they are already enabled (installing non-free software is the user's call)
    always_ask: ClassVar[tuple[str, ...]] = ()
    # repositories enabled together with a needed one (RPM Fusion nonfree needs free)
    companions: ClassVar[dict[str, tuple[str, ...]]] = {}

    def __init__(self, ctx: Context, pm: PackageManager) -> None:
        self.ctx = ctx
        self.pm = pm

    @classmethod
    def supports(cls, column: str) -> bool:
        return column in cls.columns

    def nvidia(self, gpu: GPU, found: GPUs) -> DriverStep:
        raise LinopError(f"{type(self).__name__}: no NVIDIA driver knowledge")

    def mesa(self, vendor: str) -> DriverStep:
        raise LinopError(f"{type(self).__name__}: no Mesa driver knowledge")

    def thirty_two_bit(self) -> str:
        return ""

    def blocker(self, step: DriverStep) -> str:
        """Why the step cannot be planned here at all ("" = it can), e.g. apt components FAI_LinOP does not edit."""
        return ""

    # helpers ------------------------------------------------------------
    def installed(self, *names: str) -> set[str]:
        return self.pm.native.installed(list(names))

    def in_use(self, gpu: GPU, found: GPUs) -> str:
        """"" when no NVIDIA kernel driver drives this GPU, else a description of the one in use."""
        if gpu.driver != "nvidia":
            return ""
        flavour = found.nvidia_module or "unknown flavour"
        return f"NVIDIA {flavour} module {found.nvidia_driver}".strip()


# ===================================================================== module
class GamingModule(SecurityModule):
    menu = "gaming"

    def apply(self, ctx: Context, plan: Any) -> ModuleResult:
        result = super().apply(ctx, plan)
        if not ctx.dry_run:
            ctx.facts.setdefault(ENABLED_REPOS, set()).update(_repos_of(result.done))
        return result

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        mine = [e for e in entries if e.get("module") == self.id and e.get("phase") == "apply"
                and e.get("status") == COMPLETED and not e.get("dry_run") and e.get("home_file")
                and (e.get("backup") or e.get("created"))]
        result = super().rollback(ctx, [e for e in entries if not e.get("home_file")])
        if not mine:
            return result
        if result.status == SKIPPED:
            result.status = COMPLETED
            result.messages = [m for m in result.messages if "nothing recorded" not in m]
        for entry in reversed(mine):
            out = _restore_home_file(ctx, entry)
            (result.done if out.ok else result.failed).append(f"restore:{entry['path']}")
            if not out.ok:
                result.messages.append(out.message)
        if result.failed:
            result.status = FAILED if not result.done else "partial"
        return result
