"""CommandRunner: the single gateway for every system command (SYS-020, ARCHITECTURE §3.1).

Rules:
- argv is a list of strings; there is no shell and no shell string.
- ``sudo=True`` elevates that one command (D15); passwords are never stored or passed by FAI_LinOP.
- ``mutating=True`` commands do not execute in dry run: they are recorded and return ``Result(dry_run=True)``.
  Read-only probes (``mutating=False``) still run in dry run so the plan is accurate.
- Every call is logged (argv, rc, duration) with secrets masked; every call has a timeout.

``subprocess`` is imported in this module only (a unit test scans the package for it).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from fai_linop.core.errors import CommandFailed
from fai_linop.core.log import RunLog

DEFAULT_TIMEOUT = 300.0  # seconds; long steps pass their own timeout
TIMEOUT_RC = 124  # same code as coreutils `timeout`
NOT_FOUND_RC = 127
CANNOT_RUN_RC = 126  # found but not runnable (permission, bad cwd, argument list too long)


@dataclass(frozen=True)
class Result:
    argv: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    duration: float = 0.0
    dry_run: bool = False
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def failure_reason(res: Result, *, timeout: float | None = None) -> str:
    """Why a command failed, in a few words (v4.1.1 204): the user sees the cause, not only a code.

    timed out -> "timed out after N s" (``timeout`` = the limit the caller passed; else the measured duration);
    rc 127 -> "<prog> not found"; otherwise "exit code N: <last stderr line>" (just "exit code N" without stderr).
    """
    if res.timed_out:
        limit = timeout if timeout is not None else res.duration
        return f"timed out after {round(limit)} s" if limit else "timed out"
    argv = res.argv[2:] if res.argv[:2] == ("sudo", "--") else res.argv
    if res.returncode == NOT_FOUND_RC:
        return f"{os.path.basename(argv[0]) if argv else 'command'} not found"
    lines = [line.strip() for line in res.stderr.splitlines() if line.strip()]
    return f"exit code {res.returncode}: {lines[-1][:200]}" if lines else f"exit code {res.returncode}"


def os_reason(exc: BaseException) -> str:
    """A step that raised, in a few words: "<path>: <strerror>" for an OSError, the message otherwise."""
    if isinstance(exc, OSError) and exc.strerror:
        return f"{exc.filename}: {exc.strerror}" if exc.filename else exc.strerror
    return str(exc)


@dataclass(frozen=True)
class Call:
    """One recorded call (both runners keep a history; tests assert on it)."""

    argv: tuple[str, ...]  # final argv, including the sudo prefix
    sudo: bool
    mutating: bool
    executed: bool  # False when skipped by dry run
    input: str | None = None  # stdin (root files are written this way, never through a user-writable file)


def validate_argv(argv: Sequence[str]) -> tuple[str, ...]:
    """Reject shell strings and anything that is not a non-empty list of strings."""
    if isinstance(argv, (str, bytes)):
        raise TypeError("argv must be a list of arguments, not a shell string")
    items = tuple(argv)
    if not items:
        raise ValueError("argv is empty")
    for item in items:
        if not isinstance(item, str):
            raise TypeError(f"argv items must be str, got {type(item).__name__}: {item!r}")
        if "\0" in item:
            raise ValueError("argv items must not contain NUL bytes")
    return items


class CommandRunner(ABC):
    """Common behaviour: validation, sudo prefix, dry run, logging, masking, history."""

    def __init__(self, *, dry_run: bool = False, log: RunLog | None = None, default_timeout: float = DEFAULT_TIMEOUT):
        self.dry_run = dry_run
        self.log = log or RunLog()
        self.default_timeout = default_timeout
        self.calls: list[Call] = []

    # ------------------------------------------------------------------ API
    def run(
        self,
        argv: Sequence[str],
        *,
        sudo: bool = False,
        check: bool = False,
        timeout: float | None = None,
        input: str | None = None,  # noqa: A002 - mirrors subprocess
        env: Mapping[str, str] | None = None,
        cwd: str | Path | None = None,
        mutating: bool = True,
    ) -> Result:
        args = validate_argv(argv)
        final = ("sudo", "--", *args) if sudo else args
        shown = self.log.masker.mask(" ".join(final))
        if self.dry_run and mutating:
            self.calls.append(Call(final, sudo, mutating, executed=False, input=input))
            self.log.debug(f"[dry-run] would run: {shown}", argv=list(final), dry_run=True)
            return Result(final, 0, dry_run=True)
        self.calls.append(Call(final, sudo, mutating, executed=True, input=input))
        result = self._execute(final, timeout=timeout or self.default_timeout, input=input, env=env, cwd=cwd)
        self.log.record(
            "debug",
            f"ran: {shown}",
            argv=list(final),
            rc=result.returncode,
            duration=round(result.duration, 3),
            timed_out=result.timed_out,
            stderr=result.stderr[-2000:],
        )
        if check and not result.ok:
            reason = failure_reason(result, timeout=timeout or self.default_timeout)
            raise CommandFailed(f"command failed ({reason}): {shown}", result.returncode)
        return result

    @abstractmethod
    def which(self, name: str) -> str | None:
        """Path of an executable on PATH, or None."""

    @property
    def executed_mutating(self) -> list[Call]:
        """Mutating calls that really executed (empty in dry run)."""
        return [c for c in self.calls if c.mutating and c.executed]

    # ---------------------------------------------------------- back-ends
    @abstractmethod
    def _execute(
        self,
        argv: tuple[str, ...],
        *,
        timeout: float,
        input: str | None,  # noqa: A002
        env: Mapping[str, str] | None,
        cwd: str | Path | None,
    ) -> Result:
        """Execute argv for real (RealRunner) or answer from a script (FakeRunner)."""


class RealRunner(CommandRunner):
    """Executes commands with ``subprocess.run`` (list argv, no shell)."""

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    def _execute(self, argv, *, timeout, input, env, cwd):  # noqa: A002
        full_env = {**os.environ, **env} if env else None
        start = time.monotonic()
        try:
            proc = subprocess.run(  # noqa: S603 - argv list, shell=False
                list(argv),
                input=input,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=full_env,
                cwd=cwd,
                check=False,
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            return Result(
                argv,
                TIMEOUT_RC,
                _text(exc.stdout),
                _text(exc.stderr),
                time.monotonic() - start,
                timed_out=True,
            )
        except FileNotFoundError as exc:
            if cwd is not None and not os.path.isdir(cwd):  # the folder is missing, not the program (v4.1.2 104)
                return Result(argv, CANNOT_RUN_RC, "", f"{cwd}: no such directory", time.monotonic() - start)
            return Result(argv, NOT_FOUND_RC, "", str(exc), time.monotonic() - start)
        except OSError as exc:  # PermissionError, E2BIG, bad cwd…: a failed step, not a traceback (v4.1.2 104)
            return Result(argv, CANNOT_RUN_RC, "", os_reason(exc), time.monotonic() - start)
        return Result(argv, proc.returncode, proc.stdout, proc.stderr, time.monotonic() - start)


def _text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    return value.decode(errors="replace") if isinstance(value, bytes) else value


Responder = Callable[[tuple[str, ...]], Result]


@dataclass
class _Rule:
    pattern: tuple[str, ...]
    regex: bool
    response: Result | Responder


class FakeRunner(CommandRunner):
    """Test double: scripted responses by argv pattern + a record of calls.

    ``on(["pacman", "-Q", "zsh"], stdout="zsh 5.9")`` matches the exact argv (sudo prefix excluded);
    ``on(["pacman", "-Q"], prefix=True, ...)`` matches every argv starting with those items;
    ``on_regex(r"^fc-list", ...)`` matches the joined argv. Unmatched calls return ``default`` (rc 0).
    """

    def __init__(
        self,
        *,
        dry_run: bool = False,
        log: RunLog | None = None,
        programs: Mapping[str, str] | None = None,
        default: Result | None = None,
    ) -> None:
        super().__init__(dry_run=dry_run, log=log)
        self.programs = dict(programs or {})
        self.default = default
        self._rules: list[tuple[_Rule, bool]] = []
        self.timeouts: list[float] = []

    def on(
        self,
        argv: Sequence[str],
        *,
        stdout: str = "",
        stderr: str = "",
        returncode: int = 0,
        prefix: bool = False,
        timed_out: bool = False,
        respond: Responder | None = None,
    ) -> FakeRunner:
        pattern = validate_argv(argv)
        response = respond or Result(pattern, returncode, stdout, stderr, timed_out=timed_out)
        self._rules.append((_Rule(pattern, False, response), prefix))
        return self

    def on_regex(self, regex: str, *, stdout: str = "", stderr: str = "", returncode: int = 0) -> FakeRunner:
        self._rules.append((_Rule((regex,), True, Result((), returncode, stdout, stderr)), False))
        return self

    def which(self, name: str) -> str | None:
        return self.programs.get(name)

    def _execute(self, argv, *, timeout, input, env, cwd):  # noqa: A002
        self.timeouts.append(timeout)
        bare = argv[2:] if argv[:2] == ("sudo", "--") else argv
        for rule, prefix in reversed(self._rules):  # later rules override earlier ones
            if rule.regex:
                matched = re.search(rule.pattern[0], " ".join(bare)) is not None
            elif prefix:
                matched = bare[: len(rule.pattern)] == rule.pattern
            else:
                matched = bare == rule.pattern
            if matched:
                if callable(rule.response):
                    return rule.response(argv)
                r = rule.response
                return Result(argv, r.returncode, r.stdout, r.stderr, 0.0, timed_out=r.timed_out)
        if self.default is not None:
            d = self.default
            return Result(argv, d.returncode, d.stdout, d.stderr)
        return Result(argv, 0)
