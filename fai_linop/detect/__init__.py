"""Read-only system detection (M2): distribution, session, hardware, GPU, monitors, virtualisation.

Every detector takes ``root`` (default ``/``) so unit tests hand it a fake /etc, /sys, /proc tree under
``tmp_path``; commands (``systemd-detect-virt``, ``lspci``) go through ``CommandRunner`` only, as read-only
probes (``mutating=False``). Detection never raises for a missing file, a missing tool or a permission
error: the field stays empty and the problem is listed, so an unknown system still gets a report (D34j).

Plain functions + frozen dataclass results; ``detect.system.detect_system`` combines them.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path("/")


def under(root: Path, path: str) -> Path:
    """``/etc/os-release`` under ``root`` (absolute paths are re-rooted)."""
    return root / path.lstrip("/")


def read_bytes(path: Path) -> bytes | None:
    """File content, or None when it is missing, unreadable (permissions) or not a file."""
    try:
        return path.read_bytes()
    except (OSError, ValueError):
        return None


def read_text(path: Path) -> str | None:
    data = read_bytes(path)
    return None if data is None else data.decode("utf-8", errors="replace")


def read_line(path: Path) -> str:
    """First line, stripped; empty string when unreadable."""
    text = read_text(path)
    return text.strip().splitlines()[0].strip() if text and text.strip() else ""
