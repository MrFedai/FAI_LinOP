"""Package provider interface (SYS-034…SYS-046, ARCHITECTURE §9).

A provider wraps one package manager. It has three layers:

- **command builders** (pure): ``refresh_argv``, ``install_argv``, ``remove_argv``, ``upgrade_argv``,
  ``clean_cache_argv``. Plans are built from these, so a plan never runs anything.
- **queries** (read-only, ``mutating=False``, run even in dry run so the plan is accurate): ``installed``,
  ``available``, ``search``, ``info``, ``sizes``, ``dependency_impact``, ``orphans``.
- **mutations** (``mutating=True``, one sudo per command, D15): ``refresh``, ``install``, ``remove``, ``upgrade``,
  ``clean_cache``. They are idempotent: installed packages are not reinstalled, absent ones are not removed.

Every command goes through the ``CommandRunner`` (dry run, logging, timeouts). Output is parsed with
``LC_ALL=C`` so the parsers see the English labels. Package installs are never claimed to be rolled back (D6):
install Actions are ``reversible=False``.
"""

from __future__ import annotations

import difflib
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from fai_linop.core.errors import LinopError
from fai_linop.core.module import Action, ModuleResult
from fai_linop.core.runner import failure_reason, os_reason
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED

if TYPE_CHECKING:
    from fai_linop.core.module import Context
    from fai_linop.core.runner import CommandRunner, Result

C_ENV: Mapping[str, str] = {"LC_ALL": "C", "LANG": "C"}
QUERY_TIMEOUT = 120.0
INSTALL_TIMEOUT = 3600.0  # large package sets on slow mirrors

FAMILIES = ("arch", "debian", "fedora")

# --------------------------------------------------------------------- data


@dataclass(frozen=True)
class PackageInfo:
    name: str
    version: str = ""
    description: str = ""
    repository: str = ""
    installed: bool = False
    download_size: int | None = None  # bytes
    installed_size: int | None = None  # bytes
    depends: tuple[str, ...] = ()


@dataclass(frozen=True)
class SearchHit:
    name: str
    version: str = ""
    description: str = ""
    repository: str = ""
    installed: bool = False


@dataclass(frozen=True)
class Impact:
    """What removing ``requested`` would take with it (pacman -Rsp, apt-get -s remove, dnf --assumeno)."""

    requested: tuple[str, ...]
    removed: tuple[str, ...] = ()
    freed_bytes: int | None = None
    ok: bool = True
    message: str = ""

    @property
    def extra(self) -> tuple[str, ...]:
        """Packages removed on top of the requested ones (dependencies nothing else needs)."""
        asked = set(self.requested)
        return tuple(n for n in self.removed if n not in asked)


# ---------------------------------------------------------------- parsing

_UNITS = {
    "b": 1, "byte": 1, "bytes": 1,
    "k": 1024, "kib": 1024, "kb": 1000,
    "m": 1024**2, "mib": 1024**2, "mb": 1000**2,
    "g": 1024**3, "gib": 1024**3, "gb": 1000**3,
    "t": 1024**4, "tib": 1024**4, "tb": 1000**4,
}
_SIZE_RE = re.compile(r"^\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*([A-Za-z]*)\s*$")


def parse_size(text: str) -> int | None:
    """``"7.82 MiB"`` / ``"3.2 M"`` (dnf4, binary) / ``"18.9 MB"`` (apt, flatpak: SI) / ``"512 B"`` → bytes.

    Lower-case single letters (``k``) are dnf4's binary units; ``kB``/``MB`` are SI as apt and flatpak print them.
    Unknown text → None (never a guess).
    """
    m = _SIZE_RE.match(text or "")
    if not m:
        return None
    number = float(m.group(1).replace(",", ""))
    unit = m.group(2)
    factor = _UNITS.get(unit.lower()) if unit else 1
    if factor is None:
        return None
    return int(round(number * factor))


def human_size(n: int | None) -> str:
    if n is None:
        return "unknown size"
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if abs(value) < 1024 or unit == "GiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GiB"  # pragma: no cover - loop always returns


# ------------------------------------------------------------- progress (v4.3.2 K-4)


@dataclass(frozen=True)
class Step:
    """One progress line of a long command, only what the tool itself printed (nothing is made up):
    ``phase`` (Downloading / Installing …), ``percent`` of that phase (None = the tool gives none: no percent, no ETA),
    ``where`` (package / file), ``speed`` as the tool prints it ("2.3 MiB/s"; "" = not reported: no speed shown)."""

    phase: str = ""
    percent: float | None = None
    where: str = ""
    speed: str = ""


ProgressParser = Callable[[str], "Step | None"]
_PARSERS: dict[str, ProgressParser] = {}
SPEED_RE = re.compile(r"(\d[\d.,]*\s*[kKMGT]?i?B/s)")


def register_progress(program: str, parser: ProgressParser) -> None:
    """``program`` (the argv's program name, e.g. ``apt-get``) prints progress that ``parser`` understands."""
    _PARSERS[program] = parser


def program_of(argv: Sequence[str]) -> str:
    """The program an argv runs, past ``sudo --`` and ``env [-C dir] [VAR=value]…``."""
    items = list(argv)
    if items[:2] == ["sudo", "--"]:
        items = items[2:]
    if items and os.path.basename(items[0]) == "env":
        items = items[1:]
        while items and (items[0].startswith("-") or "=" in items[0]):
            items = items[2:] if items[0] in ("-C", "--chdir", "-u", "--unset") else items[1:]
    return os.path.basename(items[0]) if items else ""


def progress_parser(argv: Sequence[str]) -> ProgressParser | None:
    return _PARSERS.get(program_of(argv))


def counter_percent(number: int, total: int, *, finished: bool = False) -> float | None:
    """``(3/12)`` printed when item 3 starts -> 2 of 12 done; ``finished``: printed when it ended -> 3 of 12."""
    if total <= 0:
        return None
    return round(100.0 * min(max(number - (0 if finished else 1), 0), total) / total, 1)


def tool_speed(line: str) -> str:
    """A transfer speed the tool printed on this line ("1.2 MiB/s"), else ""."""
    found = SPEED_RE.search(line)
    return found.group(1) if found else ""


_GIT_RE = re.compile(r"^(?:remote:\s*)?(Counting|Compressing|Receiving|Resolving) (objects|deltas):\s+(\d+)%")


def parse_git(line: str) -> Step | None:
    """``git clone / fetch --progress`` (stderr): ``Receiving objects:  45% (450/1000), 1.20 MiB | 2.30 MiB/s``."""
    found = _GIT_RE.match(line.strip())
    if found is None:
        return None
    phase = "Downloading" if found.group(1) == "Receiving" else f"{found.group(1)} {found.group(2)}"
    return Step(phase, float(found.group(3)), speed=tool_speed(line) if found.group(1) == "Receiving" else "")


register_progress("git", parse_git)


def parse_key_values(block: str, sep: str = ":", *, indented_keys: bool = False) -> dict[str, str]:
    """``Key   : value`` blocks (pacman -Qi, dnf info, apt-cache show, flatpak remote-info).

    Indented continuation lines (and dnf's ``      : more``) are appended to the previous key.
    ``indented_keys=True`` (flatpak, which right-aligns its keys): an indented line is a new key when it has
    ``sep`` and does not start with it.
    """
    data: dict[str, str] = {}
    last = ""
    for raw in block.splitlines():
        if not raw.strip():
            continue
        stripped = raw.strip()
        continuation = stripped.startswith(sep) or (sep not in stripped if indented_keys else True)
        if raw[:1].isspace() and last and continuation:
            extra = stripped[1:].strip() if stripped.startswith(sep) else stripped
            data[last] = f"{data[last]} {extra}".strip()
            continue
        if sep not in raw:
            continue
        key, _, value = raw.partition(sep)
        key = key.strip()
        if not key:
            continue
        data[key] = value.strip()
        last = key
    return data


def split_blocks(text: str) -> list[str]:
    """Records separated by blank lines."""
    return [b for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]


def none_list(value: str) -> tuple[str, ...]:
    """pacman's ``Depends On : a  b>=1  c`` → ``("a", "b", "c")``; ``None`` → ``()``."""
    if not value or value.strip() == "None":
        return ()
    return tuple(re.split(r"[<>=]", part, maxsplit=1)[0] for part in value.split() if part)


# ------------------------------------------------------------- file actions


def unified_diff(old: str, new: str, path: str) -> str:
    return "".join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                        fromfile=path, tofile=path))


@dataclass
class PathAction(Action):
    """An Action on one file: ``kind="backup"`` copies it (BackupStore), ``kind="file"`` backs it up and then
    writes ``content`` (root-owned files through ``sudo install``). ``diff`` is always shown (D10)."""

    path: str = ""
    content: str | None = None
    mode: str = "0644"
    always: bool = False  # restores a temporary change: ``run_actions`` runs it even after an earlier step failed


# ---------------------------------------------------------------- provider


class PackageProvider(ABC):
    """One package manager. Subclasses fill the command builders and the parsers."""

    name: ClassVar[str]  # "pacman", "apt", "dnf", "flatpak", "aur"
    source: ClassVar[str]  # catalog method it serves: "repo" | "aur" | "flatpak"
    families: ClassVar[tuple[str, ...]] = ()
    binary: ClassVar[str] = ""
    needs_sudo: ClassVar[bool] = True
    query_failure: str = ""  # why the last ``available()`` could not check the repositories ("" = it could)

    def __init__(self, runner: CommandRunner) -> None:
        self.runner = runner

    # ---------------------------------------------------------- selection
    @classmethod
    def supports(cls, facts: Mapping[str, Any]) -> bool:
        """Registry hook (core/registry.py): ``facts["family"]`` ∈ {"arch", "debian", "fedora"} (from M2)."""
        return facts.get("family") in cls.families

    def present(self) -> bool:
        return self.runner.which(self.binary) is not None

    # --------------------------------------------------- command builders
    @abstractmethod
    def refresh_argv(self) -> tuple[str, ...]: ...

    @abstractmethod
    def install_argv(self, names: Sequence[str]) -> tuple[str, ...]: ...

    @abstractmethod
    def remove_argv(self, names: Sequence[str]) -> tuple[str, ...]: ...

    @abstractmethod
    def upgrade_argv(self) -> tuple[str, ...]: ...

    @abstractmethod
    def clean_cache_argv(self, keep: int = 2) -> tuple[str, ...]:
        """Safe cache cleaning (rule 2: never ``pacman -Scc``). Empty tuple = this provider has nothing to clean."""

    # ------------------------------------------------------------ queries
    @abstractmethod
    def installed(self, names: Sequence[str]) -> set[str]:
        """Which of ``names`` are installed (one batch call)."""

    @abstractmethod
    def available(self, names: Sequence[str]) -> set[str]:
        """Which of ``names`` the configured repositories offer (one batch call)."""

    @abstractmethod
    def search(self, term: str) -> list[SearchHit]: ...

    @abstractmethod
    def info(self, name: str) -> PackageInfo | None: ...

    @abstractmethod
    def dependency_impact(self, names: Sequence[str]) -> Impact: ...

    @abstractmethod
    def orphans(self) -> list[str]: ...

    def is_installed(self, name: str) -> bool:
        return name in self.installed([name])

    def sizes(self, names: Sequence[str]) -> dict[str, tuple[int | None, int | None]]:
        """``{name: (download bytes, installed bytes)}``; unknown packages are left out."""
        out: dict[str, tuple[int | None, int | None]] = {}
        for name in names:
            info = self.info(name)
            if info is not None:
                out[name] = (info.download_size, info.installed_size)
        return out

    # ---------------------------------------------------------- mutations
    def refresh(self) -> Result:
        return self._mutate(self.refresh_argv())

    def install(self, names: Sequence[str]) -> Result | None:
        """Install the missing ones only; None when everything is already installed (idempotent)."""
        missing = self.missing(names)
        return self._mutate(self.install_argv(missing), timeout=INSTALL_TIMEOUT) if missing else None

    def remove(self, names: Sequence[str]) -> Result | None:
        """Remove the installed ones only; None when none of them is installed."""
        present = self.present_of(names)
        return self._mutate(self.remove_argv(present)) if present else None

    def upgrade(self) -> Result:
        return self._mutate(self.upgrade_argv(), timeout=INSTALL_TIMEOUT)

    def clean_cache(self, keep: int = 2) -> Result | None:
        argv = self.clean_cache_argv(keep)
        return self._mutate(argv) if argv else None

    # ------------------------------------------------------------- plans
    def missing(self, names: Sequence[str]) -> list[str]:
        names = list(dict.fromkeys(names))
        have = self.installed(names) if names else set()
        return [n for n in names if n not in have]

    def present_of(self, names: Sequence[str]) -> list[str]:
        names = list(dict.fromkeys(names))
        have = self.installed(names) if names else set()
        return [n for n in names if n in have]

    def install_action(self, names: Sequence[str], *, label: str = "") -> Action | None:
        """One batch install Action for the missing names (None = nothing to do)."""
        missing = self.missing(names)
        if not missing:
            return None
        tag = f" ({label})" if label else ""
        return Action(
            id=f"{self.name}.install",
            description=f"Install {len(missing)} package(s) with {self.name}{tag}",
            kind="package",
            reversible=False,  # D6: installs are not rolled back unless verified
            needs_network=True,
            argv=self.install_argv(missing),
            sudo=self.needs_sudo,
            details=[f"{n}{tag}" for n in missing],
        )

    def remove_action(self, names: Sequence[str]) -> Action | None:
        present = self.present_of(names)
        if not present:
            return None
        impact = self.dependency_impact(present)
        details = list(present)
        if impact.extra:
            details.append("also removes: " + " ".join(impact.extra))
        if impact.freed_bytes is not None:
            details.append(f"frees {human_size(impact.freed_bytes)}")
        if not impact.ok and impact.message:
            details.append(f"impact unknown: {impact.message}")
        return Action(
            id=f"{self.name}.remove",
            description=f"Remove {len(present)} package(s) with {self.name}",
            kind="package",
            reversible=False,  # reinstalling is possible, but rollback never claims it (D6)
            argv=self.remove_argv(present),
            sudo=self.needs_sudo,
            details=details,
        )

    def clean_cache_action(self, keep: int = 2) -> Action | None:
        argv = self.clean_cache_argv(keep)
        if not argv:
            return None
        return Action(
            id=f"{self.name}.clean-cache",
            description=f"Clean the {self.name} package cache (safe: keeps installed versions)",
            kind="command",
            reversible=False,
            argv=argv,
            sudo=self.needs_sudo,
        )

    def upgrade_action(self) -> Action:
        return Action(
            id=f"{self.name}.upgrade",
            description=f"Upgrade all packages with {self.name}",
            kind="package",
            reversible=False,
            needs_network=True,
            argv=self.upgrade_argv(),
            sudo=self.needs_sudo,
        )

    def refresh_action(self) -> Action:
        return Action(
            id=f"{self.name}.refresh",
            description=f"Refresh the {self.name} package database",
            kind="command",
            reversible=False,
            needs_network=True,
            argv=self.refresh_argv(),
            sudo=self.needs_sudo,
        )

    # ------------------------------------------------------------ helpers
    def _query(self, argv: Sequence[str], *, sudo: bool = False, timeout: float = QUERY_TIMEOUT) -> Result:
        if sudo:  # sudo resets the environment: pass the locale through env(1)
            return self.runner.run(["env", "LC_ALL=C", *argv], sudo=True, mutating=False, timeout=timeout)
        return self.runner.run(list(argv), mutating=False, env=C_ENV, timeout=timeout)

    def _mutate(self, argv: Sequence[str], *, timeout: float | None = None) -> Result:
        return self.runner.run(list(argv), sudo=self.needs_sudo, mutating=True, timeout=timeout)


# ------------------------------------------------------------- execution


def write_root_file(ctx: Context, path: Path, content: str, mode: str = "0644") -> bool:
    """Back up ``path`` (verified copy, journal-able) and replace it with ``content`` via ``sudo install``.

    The content goes to root on stdin (``install … /dev/stdin <path>``), never through a file the user can
    change between the plan and the sudo prompt (v4.1.1 301). In dry run nothing is written. Returns True when
    the file was (or would be) changed.
    """
    current = path.read_text(encoding="utf-8") if path.is_file() else None
    if current == content:
        return False
    if current is not None:
        ctx.backup.backup(path)
    ctx.runner.run(stdin_install_argv(path, mode), sudo=True, mutating=True, check=True, input=content)
    return True


def stdin_install_argv(path: Path, mode: str, *, parents: bool = False) -> list[str]:
    """``install [-D] -m <mode> /dev/stdin <path>``: the root file is written from stdin, never from a staging file."""
    return ["install", *(["-D"] if parents else []), "-m", mode, "/dev/stdin", str(path)]


def run_with_progress(ctx: Context, argv: Sequence[str], *, label: str, sudo: bool = False, mutating: bool = True,
                      timeout: float | None = None, parser: ProgressParser | None = None) -> Result:
    """Run one long command with a progress bar under the running module's row (v4.3.2 K-4): phase, percent and ETA
    when the tool prints them (``parser``, else the one registered for the argv's program), the tool's own speed
    when it prints one, otherwise the label + elapsed time. Dry run: no command, no bar. No terminal: no bar."""
    from fai_linop.ui.progress import follow  # ui sits above package: imported where it is used

    parse = parser or progress_parser(argv)
    with follow(ctx.log.console, label, show=not ctx.dry_run) as feed:
        return ctx.runner.run(list(argv), sudo=sudo, mutating=mutating, timeout=timeout,
                              on_line=feed.handler(parse))


def long_running(action: Action) -> bool:
    """Steps that get a progress bar: package steps, network steps, programs with a progress parser."""
    return bool(action.argv) and (action.kind == "package" or action.needs_network
                                  or progress_parser(action.argv) is not None)


def left_out(ctx: Context, module_id: str, action: Action, result: ModuleResult) -> bool:
    """Every executor calls this right before a step: a step with an AUR build review is compared once more (V9).
    What changed since the review leaves ``action.argv`` and is reported; True = nothing of the step is left, go on
    with the next one. Dry run: nothing is read again."""
    recheck = getattr(action.review, "recheck", None)
    if recheck is None or ctx.dry_run:
        return False
    runs, messages = recheck(action)
    for message in messages:
        ctx.log.record("warning", f"{action.id}: {message}")  # the screen: on the module's row (result.messages)
        ctx.journal.record(module_id, "review", SKIPPED, phase="apply", message=message)
    result.messages += messages
    if not runs:
        ctx.journal.record(module_id, action.id, SKIPPED, kind=action.kind, phase="apply",
                           message="; ".join(messages) or "its AUR build was left out")
    return not runs


def close_status(result: ModuleResult) -> None:
    """The status of a finished sequence; nothing done and nothing failed, only steps left out: skipped."""
    if result.failed:
        result.status = FAILED if not result.done else "partial"
    elif result.messages and not result.done:
        result.status = SKIPPED


def run_actions(ctx: Context, module_id: str, actions: Iterable[Action]) -> ModuleResult:
    """Execute package / repo / file Actions in order, journaling each step (used by package-installing modules).

    ``PathAction`` kinds ``backup`` and ``file`` go through the BackupStore; every other Action runs its argv.
    A failed step stops the sequence: later steps are reported as not run, except ``PathAction(always=True)``
    steps (they restore a temporary change, e.g. pacman.conf), which still run.
    """
    result = ModuleResult(module_id)
    stopped_by = ""
    for action in actions:
        if stopped_by and not getattr(action, "always", False):
            result.messages.append(f"{action.id}: not run because {stopped_by} failed")
            continue
        if left_out(ctx, module_id, action, result):
            continue
        ctx.journal.record(module_id, action.id, "started", kind=action.kind, phase="apply",
                           reversible=action.reversible, one_way=action.one_way or None)
        ok = True
        rc: int | None = None
        reason = ""
        if isinstance(action, PathAction) and action.kind in ("backup", "file"):
            target = Path(action.path)
            try:  # a failed backup / root write closes its step and stops the sequence (v4.1.1 303)
                if action.kind == "backup":
                    if target.is_file():
                        ctx.backup.backup(target)
                else:
                    write_root_file(ctx, target, action.content or "", action.mode)
            except (LinopError, OSError) as exc:
                ok, reason = False, os_reason(exc)
        elif action.argv:
            # network command steps (pacman -Sy, reflector, git clone) are as slow as installs: not the 300 s default
            timeout = INSTALL_TIMEOUT if action.kind == "package" or action.needs_network else None
            if long_running(action):
                res = run_with_progress(ctx, action.argv, label=action.description, sudo=action.sudo,
                                        mutating=action.mutating, timeout=timeout)
            else:
                res = ctx.runner.run(action.argv, sudo=action.sudo, mutating=action.mutating, timeout=timeout)
            ok, rc = res.ok, res.returncode
            if not ok:
                reason = failure_reason(res, timeout=timeout or ctx.runner.default_timeout)
        else:
            ctx.journal.record(module_id, action.id, SKIPPED, kind=action.kind, phase="apply",
                               detail="nothing to execute")
            continue
        ctx.journal.record(module_id, action.id, COMPLETED if ok else FAILED, kind=action.kind, phase="apply",
                           rc=rc, dry_run=ctx.dry_run or None, message=reason or None)
        if ok:
            result.done.append(action.id)
            result.needs_reboot = result.needs_reboot or action.needs_reboot
            continue
        ctx.log.error(f"{action.id}: {reason}", one_line=True)
        result.messages.append(f"{action.id}: {reason}")
        result.failed.append(action.id)
        stopped_by = stopped_by or action.id
    close_status(result)
    return result


@dataclass
class Report:
    """Problems found while planning: shown in the summary, never hidden (SYS-040)."""

    unavailable: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    needs_repo: list[str] = field(default_factory=list)
    flatpak: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"unavailable: {x}" for x in self.unavailable]
        out += [f"unknown package (reported, not guessed): {x}" for x in self.unknown]
        out += [f"needs a third-party repository that was not approved: {x}" for x in self.needs_repo]
        out += [f"Flatpak: {x}" for x in self.flatpak]
        return out
