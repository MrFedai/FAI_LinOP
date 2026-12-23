"""CommandRunner: the single gateway for every system command (SYS-020, ARCHITECTURE §3.1).

Rules:
- argv is a list of strings; there is no shell and no shell string.
- ``sudo=True`` elevates that one command (D15); passwords are never stored or passed by FAI_LinOP.
- ``mutating=True`` commands do not execute in dry run: they are recorded and return ``Result(dry_run=True)``.
  Read-only probes (``mutating=False``) still run in dry run so the plan is accurate.
- A command that writes firmware, the boot loader or a raw disk is refused before anything else happens, in dry run
  too, whatever ``mutating`` says (``core/firmware_lock.py``, SYS-055): ``ForbiddenCommand``, no call recorded.
- Every call is logged (argv, rc, duration) with secrets masked; every call has a timeout.
- ``on_line`` (v4.3.2 K-4): the command's output is read as it comes and every line (stdout and stderr; ``\\r``
  ends a line too, progress meters use it) is handed to the callback — for progress bars. The ``Result`` still holds
  the full stdout / stderr, the log file gets the full output, the timeout still stops the command. Not called in
  dry run (a mutating command does not run).
- At the timeout the command and every process below it get TERM, after ``TERM_GRACE`` KILL (v4.5.0, V3). The command
  keeps linop's session and process group: sudo needs the terminal for its password prompt. What runs as root is
  signalled with ``sudo -n kill`` (never a new prompt); what still runs after that is named in one warning.

``subprocess`` is imported in this module only (a unit test scans the package for it).
"""

from __future__ import annotations

import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fai_linop.core.errors import CommandFailed, ForbiddenCommand
from fai_linop.core.firmware_lock import forbidden_reason
from fai_linop.core.log import RunLog
from fai_linop.core.process_tree import Process, alive, tree

DEFAULT_TIMEOUT = 300.0  # seconds; long steps pass their own timeout
TIMEOUT_RC = 124  # same code as coreutils `timeout`
NOT_FOUND_RC = 127
CANNOT_RUN_RC = 126  # found but not runnable (permission, bad cwd, argument list too long)
PIPE_GRACE = 5.0  # after a kill: how long to wait for the output pipes (a child of sudo may still hold them)

TERM_GRACE = 5.0  # between TERM and KILL: a package manager closes its database and removes its lock
KILL_GRACE = 2.0  # after KILL: how long to wait for the processes to go

LineHandler = Callable[[str], None]
_LINE_END = re.compile(r"\r\n|\r|\n")


def output_lines(text: str) -> list[str]:
    """``text`` cut into lines the way a progress meter writes them (``\\n`` and ``\\r``); empty lines left out."""
    return [line for line in _LINE_END.split(text) if line.strip()]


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
        on_line: LineHandler | None = None,
    ) -> Result:
        """``on_line``: read the output as it comes and hand every line to it (progress, v4.3.2 K-4)."""
        args = validate_argv(argv)
        final = ("sudo", "--", *args) if sudo else args
        shown = self.log.masker.mask(" ".join(final))
        refused = forbidden_reason(args, cwd)
        if refused:
            self.log.debug(f"refused: {shown} ({refused})", argv=list(final))
            raise ForbiddenCommand(f"refused, FAI_LinOP never runs this: {refused}")
        if self.dry_run and mutating:
            self.calls.append(Call(final, sudo, mutating, executed=False, input=input))
            self.log.debug(f"[dry-run] would run: {shown}", argv=list(final), dry_run=True)
            return Result(final, 0, dry_run=True)
        self.calls.append(Call(final, sudo, mutating, executed=True, input=input))
        streamed = {"on_line": self._safe(on_line)} if on_line is not None else {}  # back-ends without it still fit
        result = self._execute(final, timeout=timeout or self.default_timeout, input=input, env=env, cwd=cwd,
                               **streamed)
        # a streamed command is a long one (an upgrade, an install): its whole output goes to the log file
        output = {"stdout": result.stdout, "stderr": result.stderr} if on_line is not None else {
            "stderr": result.stderr[-2000:]}
        self.log.record(
            "debug",
            f"ran: {shown}",
            argv=list(final),
            rc=result.returncode,
            duration=round(result.duration, 3),
            timed_out=result.timed_out,
            **output,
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

    def _safe(self, on_line: LineHandler) -> LineHandler:
        """A progress display that breaks never stops the command: the first error is logged, later lines dropped."""
        broken = False

        def handle(line: str) -> None:
            nonlocal broken
            if broken:
                return
            try:
                on_line(line)
            except Exception as exc:  # noqa: BLE001 - only the display is lost, the command goes on
                broken = True
                self.log.record("warning", f"progress display stopped: {exc}")

        return handle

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
        on_line: LineHandler | None = None,
    ) -> Result:
        """Execute argv for real (RealRunner) or answer from a script (FakeRunner)."""


class RealRunner(CommandRunner):
    """Executes commands with ``subprocess.Popen`` (list argv, no shell); ``on_line`` reads the pipes as they come."""

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    def _execute(self, argv, *, timeout, input, env, cwd, on_line=None):  # noqa: A002
        full_env = {**os.environ, **env} if env else None
        start = time.monotonic()
        if on_line is not None:
            try:
                return _stream(argv, timeout=timeout, input=input, env=full_env, cwd=cwd, on_line=on_line,
                               stop=self._stop)
            except OSError as exc:
                return _start_failure(argv, exc, cwd, start)
        try:
            proc = subprocess.Popen(  # noqa: S603 - argv list, shell=False
                list(argv),
                stdin=subprocess.PIPE if input is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=full_env,
                cwd=cwd,
                shell=False,
            )
        except OSError as exc:
            return _start_failure(argv, exc, cwd, start)
        try:
            stdout, stderr = proc.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            self._stop(proc)
            out, err = _rest(proc)
            return Result(argv, TIMEOUT_RC, out, err, time.monotonic() - start, timed_out=True)
        except BaseException:  # Ctrl+C …: the command does not outlive linop (as ``subprocess.run`` does it)
            _signal([Process(proc.pid, "")], signal.SIGKILL)
            raise
        return Result(argv, proc.returncode, stdout, stderr, time.monotonic() - start)

    def _stop(self, proc: subprocess.Popen[Any]) -> None:
        """Stop a command that ran into its timeout, with every process it started; never raises."""
        left = tree(proc.pid)
        for sig, grace in ((signal.SIGTERM, TERM_GRACE), (signal.SIGKILL, KILL_GRACE)):
            denied = _signal(left, sig)
            if denied:
                _sudo_kill(denied, sig)
            deadline = time.monotonic() + grace
            while True:
                proc.poll()  # reaps the command itself
                left = [p for p in left if alive(p)]
                if not left or time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
            if not left:
                return
            left = list(dict.fromkeys(p for each in left for p in [each, *tree(each.pid)]))  # started meanwhile
        pids = ", ".join(str(p.pid) for p in left)
        self.log.warning(f"still running after its timeout, could not be stopped: process {pids}")


def _signal(processes: Sequence[Process], sig: signal.Signals) -> list[Process]:
    """Send ``sig``; the processes this user may not signal (started through sudo) come back."""
    denied = []
    for process in processes:
        try:
            os.kill(process.pid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            denied.append(process)
    return denied


def _sudo_kill(processes: Sequence[Process], sig: signal.Signals) -> None:
    """``sudo -n``: works while sudo still remembers the password, never asks for it."""
    argv = ["sudo", "-n", "kill", f"-{sig.name.removeprefix('SIG')}", *(str(p.pid) for p in processes)]
    try:
        subprocess.Popen(  # noqa: S603 - argv list, shell=False
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False,
        ).wait(timeout=PIPE_GRACE)
    except (OSError, subprocess.TimeoutExpired):  # no sudo, or it hangs: the caller sees who is still there
        pass


def _rest(proc: subprocess.Popen[str]) -> tuple[str, str]:
    """The output of a stopped command; a process that could not be stopped may still hold the pipes."""
    try:
        return proc.communicate(timeout=PIPE_GRACE)
    except subprocess.TimeoutExpired as exc:
        return _text(exc.stdout), _text(exc.stderr)
    except ValueError:  # bytes that are not text, cut in the middle
        return "", ""


def _start_failure(argv: tuple[str, ...], exc: OSError, cwd: str | Path | None, start: float) -> Result:
    """The command could not start: a failed step with its reason, not a traceback (v4.1.2 104)."""
    if isinstance(exc, FileNotFoundError):
        if cwd is not None and not os.path.isdir(cwd):  # the folder is missing, not the program
            return Result(argv, CANNOT_RUN_RC, "", f"{cwd}: no such directory", time.monotonic() - start)
        return Result(argv, NOT_FOUND_RC, "", str(exc), time.monotonic() - start)
    return Result(argv, CANNOT_RUN_RC, "", os_reason(exc), time.monotonic() - start)  # PermissionError, E2BIG…


def _pump(stream: Any, name: str, chunks: list[bytes], lines: queue.Queue[tuple[str, str | None]]) -> None:
    """Read one pipe to its end: keep every byte (the Result's text) and queue each finished line."""
    pending = b""
    while True:
        data = os.read(stream.fileno(), 65536)
        if not data:
            break
        chunks.append(data)
        pending += data
        *done, pending = re.split(rb"\r\n|\r|\n", pending)
        for raw in done:
            if raw.strip():
                lines.put((name, raw.decode(errors="replace")))
    if pending.strip():
        lines.put((name, pending.decode(errors="replace")))
    lines.put((name, None))


def _stream(argv: tuple[str, ...], *, timeout: float, input: str | None,  # noqa: A002
            env: Mapping[str, str] | None, cwd: str | Path | None, on_line: LineHandler,
            stop: Callable[[subprocess.Popen[Any]], None]) -> Result:
    """``subprocess.Popen`` with both pipes read by threads; lines reach ``on_line`` in the order they arrive.

    stdin stays the terminal's unless ``input`` is given (as ``subprocess.run`` does: sudo still asks on /dev/tty).
    At the timeout ``stop`` ends the command and what it started, and the Result is marked timed out.
    """
    start = time.monotonic()
    proc = subprocess.Popen(  # noqa: S603 - argv list, shell=False
        list(argv),
        stdin=subprocess.PIPE if input is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=cwd,
        shell=False,
    )
    out: list[bytes] = []
    err: list[bytes] = []
    lines: queue.Queue[tuple[str, str | None]] = queue.Queue()
    threads = [threading.Thread(target=_pump, args=(proc.stdout, "out", out, lines), daemon=True),
               threading.Thread(target=_pump, args=(proc.stderr, "err", err, lines), daemon=True)]
    if input is not None:
        threads.append(threading.Thread(target=_feed, args=(proc.stdin, input), daemon=True))
    for thread in threads:
        thread.start()
    deadline = start + timeout
    open_pipes = 2
    timed_out = False
    while open_pipes:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            break
        try:
            _, line = lines.get(timeout=min(remaining, 0.5))
        except queue.Empty:
            continue
        if line is None:
            open_pipes -= 1
        else:
            on_line(line)
    if not timed_out:
        try:
            proc.wait(timeout=max(deadline - time.monotonic(), 0.1))
        except subprocess.TimeoutExpired:  # the pipes closed but the process lives on: the limit still holds
            timed_out = True
    if timed_out:
        stop(proc)
    for thread in threads:
        thread.join(timeout=PIPE_GRACE)
    stdout, stderr = b"".join(out).decode(errors="replace"), b"".join(err).decode(errors="replace")
    duration = time.monotonic() - start
    if timed_out:
        return Result(argv, TIMEOUT_RC, stdout, stderr, duration, timed_out=True)
    return Result(argv, proc.returncode, stdout, stderr, duration)


def _feed(stdin: Any, text: str) -> None:
    try:
        stdin.write(text.encode())
        stdin.close()
    except OSError:  # the command exited without reading all of it
        pass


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

    def _execute(self, argv, *, timeout, input, env, cwd, on_line=None):  # noqa: A002
        """The scripted answer; with ``on_line`` its stdout lines, then its stderr lines, go to the callback in order
        (as a streamed real command would hand them over)."""
        result = self._answer(argv, timeout)
        if on_line is not None:
            for line in output_lines(result.stdout) + output_lines(result.stderr):
                on_line(line)
        return result

    def _answer(self, argv: tuple[str, ...], timeout: float) -> Result:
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
