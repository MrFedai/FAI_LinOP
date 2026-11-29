"""Run log: short coloured console output + a JSON-lines log file of everything (D14 remnant, D30, SYS-022).

Console output is short by default (one line per action); details (package names, tables) only with ``-v``.
The log file always receives every event, including the details. Secrets are masked in both.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from rich.console import Console

MASK = "****"

# key=value / key: value pairs whose value is a secret, e.g. `--password=hunter2`, `token: abc`
_SECRET_PAIR = re.compile(
    r"(?i)\b(password|passwd|passphrase|token|secret|api[_-]?key|auth[_-]?key|client[_-]?secret)(\s*[=:]\s*)(\S+)"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Masker:
    """Replaces registered secret values and ``key=value`` secret pairs with ``****``."""

    def __init__(self, secrets: list[str] | None = None) -> None:
        self._secrets: set[str] = set()
        for value in secrets or []:
            self.add(value)

    def add(self, value: str | None) -> None:
        if value and len(value) >= 3:  # never mask single characters: it would garble every line
            self._secrets.add(value)

    def mask(self, text: str) -> str:
        for secret in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(secret, MASK)
        return _SECRET_PAIR.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)

    def mask_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.mask(value)
        if isinstance(value, (list, tuple)):
            return [self.mask_value(v) for v in value]
        if isinstance(value, dict):
            return {k: self.mask_value(v) for k, v in value.items()}
        return value


class RunLog:
    """Console + JSON-lines file log for one run. The file is optional (``--version`` writes none)."""

    def __init__(
        self,
        console: Console | None = None,
        path: Path | None = None,
        *,
        verbose: bool = False,
        masker: Masker | None = None,
        run_id: str = "",
    ) -> None:
        self.console = console or Console(highlight=False)
        self.path = path
        self.verbose = verbose
        self.masker = masker or Masker()
        self.run_id = run_id
        self._fh: TextIO | None = None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = path.open("a", encoding="utf-8")

    # ------------------------------------------------------------------ file
    def record(self, level: str, message: str, **fields: Any) -> None:
        """Write one event to the log file only."""
        if self._fh is None:
            return
        event = {"ts": utc_now(), "level": level, "run": self.run_id, "msg": self.masker.mask(message)}
        for key, value in fields.items():
            event[key] = self.masker.mask_value(value)
        self._fh.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
        self._fh.flush()

    # --------------------------------------------------------------- console
    def _print(self, text: str, style: str | None) -> None:
        self.console.print(self.masker.mask(text), style=style, markup=False, highlight=False)

    def debug(self, message: str, **fields: Any) -> None:
        """Details: always in the file, on the console only with -v (D30)."""
        self.record("debug", message, **fields)
        if self.verbose:
            self._print(message, "dim")

    def info(self, message: str, **fields: Any) -> None:
        self.record("info", message, **fields)
        self._print(message, None)

    def success(self, message: str, **fields: Any) -> None:
        self.record("info", message, **fields)
        self._print(f"✓ {message}", "green")

    def warning(self, message: str, **fields: Any) -> None:
        self.record("warning", message, **fields)
        self._print(f"! {message}", "yellow")

    def error(self, message: str, **fields: Any) -> None:
        self.record("error", message, **fields)
        self._print(f"✗ {message}", "bold red")

    # ------------------------------------------------------------- lifetime
    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> RunLog:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def read_log(path: Path) -> list[dict[str, Any]]:
    """Read a JSON-lines log file back (tests, reports)."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
