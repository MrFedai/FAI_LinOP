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
from rich.text import Text

from fai_linop.core.state import private_dir, private_open

MASK = "****"

# key=value / key: value pairs whose value is a secret, e.g. `--password=hunter2`, `token: abc`
_SECRET_PAIR = re.compile(
    r"(?i)\b(password|passwd|passphrase|token|secret|api[_-]?key|auth[_-]?key|client[_-]?secret)(\s*[=:]\s*)(\S+)"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# ------------------------------------------------------------------ short console text (D30, v4.1.1 406)
NOTE_MAX = 100  # a default-output note line, indent and "note: " included
NOTE_PREFIX = "  note: "
FULL_DIFF_HINT = "-v shows the full diff"  # the dim line under a one-line file diff (v4.3.2 K-1)
# decision / milestone / registry codes of this repository: D6, D34e, M6a, CFG-032 — never shown by default
INTERNAL_CODE = re.compile(r"\b(?:D\d{1,2}[a-z]?|M\d{1,2}[ab]?|[A-Z]{3}-\d{3})\b(?: (?:[a-z]|#\d+)\b(?![-'’]))?")
# repository folders: "configs/gno.conf" -> "gno.conf" (the user's files are named by their own name)
_CODE_WORD = re.compile(" ?" + INTERNAL_CODE.pattern)  # the code and the space before it
_REPO_DIR = re.compile(r"(?<![\w./~-])(?:configs|data|legacy)/(?=[\w.-])")
_EMPTY_BRACKETS = re.compile(r"\s*[(\[][\s,;#·]*[)\]]")
_OPEN_SEP = re.compile(r"([(\[])[\s,;]+")
_CLOSE_SEP = re.compile(r"[\s,;]+([)\]])")
_PARENS = re.compile(r"\s+\([^()]*\)")
_BRACKETS = re.compile(r"\s+\[[^\[\]]*\]")
# what a user must know: a fallback, something not available / skipped / refused / failed, a restart
_ATTENTION = re.compile(
    r"fallback|unsupported|unavailable|not available|no package|skipped|needs your yes|not approved|not added|fail|missing|"
    r"not installed|cannot|could not|restart|reboot|review the PKGBUILD|never removed|not removed|refused",
    re.IGNORECASE)
_QUIET = re.compile(r"already present|already the default|nothing to do", re.IGNORECASE)


class Note(str):
    """A note that brings its own short console form (v4.1.1 406): ``short`` is a meaningful sentence of at most
    92 characters, written where the note is made; the note itself stays the full text (-v, log file). Without
    ``short`` the console falls back to ``brief()`` (last resort: it may cut the reason)."""

    short: str

    def __new__(cls, text: str, short: str = "") -> Note:
        note = super().__new__(cls, text)
        note.short = short
        return note


def short_note(note: str) -> str:
    """The default-output form of a note: its own ``short`` when it has one and it fits, else ``brief()``."""
    short = plain(getattr(note, "short", "") or "").strip()
    return short if short and len(short) <= NOTE_MAX - len(NOTE_PREFIX) else brief(short or note)


def plain(text: str) -> str:
    """Console text without internal codes and repository folders: ``Deploy configs/x (D8)`` -> ``Deploy x``."""
    text = _REPO_DIR.sub("", text)
    if not INTERNAL_CODE.search(text):
        return text
    text = _CODE_WORD.sub("", text)
    text = _EMPTY_BRACKETS.sub("", text)
    text = _OPEN_SEP.sub(r"\1", text)
    return _CLOSE_SEP.sub(r"\1", text).rstrip()


def _strip(pattern: re.Pattern[str], text: str) -> str:
    while True:
        shorter = pattern.sub("", text)
        if shorter == text:
            return text
        text = shorter


def brief(text: str, limit: int = NOTE_MAX - len(NOTE_PREFIX)) -> str:
    """The one-line form of a note: no "source · " head, no reasons in brackets, no codes, at most ``limit``."""
    head, sep, rest = text.partition(" · ")
    if sep and len(head) < 40:  # "gno.conf · font X: …", "dependency terminator/config · font X: …"
        text = rest
    text = plain(_strip(_BRACKETS, _strip(_PARENS, text))).strip()
    if len(text) > limit:
        cut = text.rfind(" ", 0, limit - 1)
        text = text[:cut if cut > limit // 2 else limit - 1].rstrip(" ,;:—-") + "…"
    return text


def print_line(console: Console, text: str | Text, style: str | None = None) -> None:
    """Print ``text`` as ONE terminal line: what does not fit ends in "…" (v4.3.2 K-1; the list row rule, D37).
    The shared cut of every one-line row (``ui/keys.print_row``); the caller logs the full text."""
    console.print(text, style=style, no_wrap=True, overflow="ellipsis", markup=False, highlight=False)


# ------------------------------------------------------------------ report rows (owner 2026-12-13, D30)
ROW_MAX = 60    # a report row is worded to fit 60 columns; a narrower terminal cuts it with "…"
ROW_LABEL = 10  # the label column: the longest label ("Packages") + 2
# the colours of a row, in one place: label, value, a count that is fine, a count / state that is not
ROW_STYLES = {"label": "bold", "value": "dim", "good": "green", "bad": "bold red"}
_ROW_MARK = re.compile(r"(?P<good>\b0 failed\b)|(?P<bad>\b[1-9]\d* failed\b|\bFAILED\b|\bNO\b)")


def row_text(label: str, value: str, *, quiet: bool = False) -> Text:
    """One report row, ``  Boot      33.8s · 0 failed``: the label in an aligned column (bold), the value dim,
    ``0 failed`` green, ``2 failed`` / ``FAILED`` / ``NO`` red. ``quiet``: the label is dim too (the log file row)."""
    row = Text("  ")
    row.append(label.ljust(ROW_LABEL), style=ROW_STYLES["value" if quiet else "label"])
    at = 0
    for mark in _ROW_MARK.finditer(value):
        row.append(value[at:mark.start()], style=ROW_STYLES["value"])
        row.append(mark.group(), style=ROW_STYLES[mark.lastgroup or "value"])
        at = mark.end()
    row.append(value[at:], style=ROW_STYLES["value"])
    return row


def needs_attention(text: str) -> bool:
    """A note the default output shows: something the user must know, not an "already present" / info line."""
    return bool(_ATTENTION.search(text)) and not _QUIET.search(text)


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
        self._seen: set[str] = set()
        self._fh: TextIO | None = None
        if path is not None:
            private_dir(path.parent)  # logs: owner-only (v4.1.1 301)
            self._fh = open(path, "a", encoding="utf-8", opener=private_open)  # noqa: SIM115 - closed in close()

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
    def once(self, text: str) -> bool:
        """True the first time ``text`` is shown in this run: the same note is printed once (v4.1.1 406)."""
        if text in self._seen:
            return False
        self._seen.add(text)
        return True

    def text(self, text: str) -> str:
        """What the console shows: by default without internal codes / repository folders, -v as written."""
        return text if self.verbose else plain(text)

    def _print(self, text: str, style: str | None, one_line: bool = False) -> None:
        """``one_line``: a summary row — without -v cut to one terminal line ("…"); -v and the file keep it whole."""
        text = self.masker.mask(self.text(text))
        if one_line and not self.verbose:
            print_line(self.console, text, style)
        else:
            self.console.print(text, style=style, markup=False, highlight=False)

    def debug(self, message: str, **fields: Any) -> None:
        """Details: always in the file, on the console only with -v (D30)."""
        self.record("debug", message, **fields)
        if self.verbose:
            self._print(message, "dim")

    def info(self, message: str, *, short: str | None = None, one_line: bool = False, **fields: Any) -> None:
        """``short``: the console line without -v; the log file and -v keep ``message`` (v4.1.1 406).
        ``one_line``: the console line never wraps without -v (v4.3.2); the log file keeps the full text."""
        self.record("info", message, **fields)
        self._print(short if short is not None and not self.verbose else message, None, one_line)

    def row(self, label: str, value: str, message: str, *, cut: bool = True, quiet: bool = False,
            **fields: Any) -> None:
        """A report row (``row_text``): ``label`` + short ``value`` on ONE terminal line; -v and the log file keep
        the full ``message``. ``cut=False``: never shortened — a path the user copies (the terminal wraps it)."""
        self.record("info", message, **fields)
        if self.verbose:
            self._print(message, None)
            return
        text = row_text(label, self.masker.mask(self.text(value)), quiet=quiet)
        if cut:
            print_line(self.console, text)
        else:
            self.console.print(text, soft_wrap=True, markup=False, highlight=False)

    def block(self, title: str, text: str) -> None:
        """A text the user must read as it is (a PKGBUILD before the AUR build, K-201): printed and logged verbatim,
        never shortened or cleaned of codes / folders like the other console lines."""
        self.record("info", title, text=text)
        self.console.print(f"── {title} ──", style="bold", markup=False, highlight=False)
        self.console.print(text.rstrip("\n"), markup=False, highlight=False)

    def success(self, message: str, **fields: Any) -> None:
        self.record("info", message, **fields)
        self._print(f"✓ {message}", "green")

    def warning(self, message: str, *, short: str | None = None, **fields: Any) -> None:
        """``short``: the console line without -v, ONE terminal line ("…", v4.3.2); -v and the file keep
        ``message``."""
        self.record("warning", message, **fields)
        if short is not None and not self.verbose:
            self._print(f"! {short}", "yellow", one_line=True)
        else:
            self._print(f"! {message}", "yellow")

    def error(self, message: str, *, one_line: bool = False, **fields: Any) -> None:
        """``one_line``: a failed step with its reason, ONE terminal line without -v (D30); the file keeps it whole."""
        self.record("error", message, **fields)
        self._print(f"✗ {message}", "bold red", one_line)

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
