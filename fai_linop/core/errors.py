"""Exception hierarchy and exit codes (ARCHITECTURE §13)."""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0
    FAILURE = 1
    USAGE = 2
    PARTIAL = 3  # some actions failed, others succeeded
    UNSUPPORTED = 4  # not Linux (D31) or an unsupported system
    ABORTED = 130  # user abort / Ctrl+C


class LinopError(Exception):
    """Base class of every error FAI_LinOP raises on purpose."""

    exit_code: ExitCode = ExitCode.FAILURE


class UnsupportedSystem(LinopError):
    exit_code = ExitCode.UNSUPPORTED


class PreflightFailed(LinopError):
    exit_code = ExitCode.FAILURE


class RootRefused(PreflightFailed):
    """The whole process runs as root (D15): only single commands may be elevated."""


class PlanError(LinopError):
    exit_code = ExitCode.FAILURE


class ApplyError(LinopError):
    exit_code = ExitCode.FAILURE


class CommandFailed(ApplyError):
    """A command run with ``check=True`` returned a non-zero exit code or timed out."""

    def __init__(self, message: str, returncode: int | None = None) -> None:
        super().__init__(message)
        self.returncode = returncode


class ForbiddenCommand(ApplyError):
    """A command that writes firmware, the boot loader or a raw disk (core/firmware_lock.py); it did not run."""


class BackupError(LinopError):
    """A backup could not be taken or did not verify (sha256 mismatch)."""

    exit_code = ExitCode.FAILURE


class ProfileError(LinopError):
    exit_code = ExitCode.FAILURE


class UserAbort(LinopError):
    exit_code = ExitCode.ABORTED
