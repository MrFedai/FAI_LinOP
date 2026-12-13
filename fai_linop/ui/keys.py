"""Arrow-key lists (owner 2026-11-29, D37): ↑/↓ move, Space selects, Enter confirms — like the v2.5 menus, but no
re-typing. Stdlib only (termios cbreak mode, no curses / Textual, works over SSH). When stdin is not a terminal (tests,
pipes, ``linop < answers``) the callers keep their numbered prompts, so nothing depends on this module to work.

Row rule (owner 2026-12-12, every checklist): ONE terminal line per row — ``[x]`` + name (bold) + a one-word tag
(a level: safe green, recommended cyan, advanced yellow) + a short note (dim); what does not fit ends in ``…``.
``[x]`` is bold green, ``[ ]`` dim. The cursor reverses only ``❯ [x] name``, so the coloured tag stays readable. After
the list ONE short line (``8 of 10 selected``); the names only with ``-v`` (the log file always has the answer).

Esc never quits (owner 2026-12-12): in a list or a sub-screen it goes back one screen and keeps the selection; the
top screen ignores it. Quitting is Ctrl+C (cbreak keeps it a ``KeyboardInterrupt``). A lone Esc and an arrow key
(``ESC [ A``) stay apart: a sequence arrives in one burst (``read_key``).
"""

from __future__ import annotations

import os
import select
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.markup import escape
from rich.text import Text

from fai_linop.core.log import print_line

UP, DOWN, SPACE, ENTER, ESC = "up", "down", "space", "enter", "esc"
_SEQUENCES = {"\x1b[A": UP, "\x1bOA": UP, "\x1b[B": DOWN, "\x1bOB": DOWN, " ": SPACE, "\r": ENTER, "\n": ENTER,
              "\x1b": ESC, "k": UP, "j": DOWN}
HELP_STYLE = "dim"
QUESTION = "bold yellow"  # v2.5 colours: questions bold yellow ">> …"; progress "[*]" green (ui/report.py)
CURSOR_STYLE = "reverse"
DETAIL_STYLE = "dim"  # D37: what a question does, one line printed before it
# The one place for the level colours of every checklist (owner 2026-12-12); standard rich colour names.
LEVEL_STYLES = {"safe": "green", "recommended": "cyan", "advanced": "yellow", "experimental": "magenta"}
NAME_STYLE = "bold"
NOTE_STYLE = "dim"
MARK_ON_STYLE = "bold green"
MARK_OFF_STYLE = "dim"
NAME_MAX = 24  # name column cap; a longer name is cut with "…"
TAG_MAX = 11   # "recommended"

KeySource = Callable[[], str]


def question_text(prompt: str) -> str:
    return f"[{QUESTION}]>> {escape(prompt)}[/]"


def detail_text(text: str) -> Text:
    """The dim line before a question (D37: what it does), indented under the question text after ">> "."""
    return Text(f"   {text}", style=DETAIL_STYLE)


def interactive(console: Console, stream: Any) -> bool:
    """Arrow keys only on a real terminal, never when answers come from a stream (tests) or a pipe."""
    if stream is not None or os.environ.get("LINOP_NUMBERED"):
        return False
    try:
        return console.is_terminal and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


@contextmanager
def _cbreak() -> Iterator[int]:
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)  # no echo, no line buffering; output processing (\n -> \r\n) stays on, Ctrl+C still works
        yield fd
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def read_key(fd: int) -> str:
    raw = os.read(fd, 1)
    if raw == b"":  # EOF (closed terminal): without this key_loop would spin forever (v4.1.2 104)
        raise EOFError
    data = raw.decode(errors="ignore")
    if data == "\x1b":  # an escape sequence arrives in one burst; a lone Esc does not
        while select.select([fd], [], [], 0.03)[0]:
            data += os.read(fd, 1).decode(errors="ignore")
            if len(data) >= 3:
                break
    return _SEQUENCES.get(data, data.lower() if len(data) == 1 else data)


def key_loop(console: Console, render: Callable[[int], RenderableType], count: int,
             handle: Callable[[str, int], Any], *, start: int = 0, keys: KeySource | None = None,
             digit: str = ENTER) -> Any:
    """Redraw ``render(cursor)`` after every key; ``handle(key, cursor)`` returns a result to stop, None to go on.
    A number key (lists of up to 9 rows) moves there and acts as ``digit`` (Enter: choose, Space: toggle).
    ``keys`` replaces the terminal in tests."""
    cursor = max(0, min(start, count - 1)) if count else 0

    def step(next_key: KeySource) -> Any:
        nonlocal cursor
        # transient: a closed list disappears from the terminal (owner 2026-11-29); callers print a one-line result
        with Live(render(cursor), console=console, auto_refresh=False, transient=True) as live:
            while True:
                key = next_key()
                if key == UP and count:
                    cursor = (cursor - 1) % count
                elif key == DOWN and count:
                    cursor = (cursor + 1) % count
                elif key.isdigit() and 1 <= int(key) <= count:
                    cursor = int(key) - 1
                    result = handle(digit, cursor) if count <= 9 else None
                    if result is not None:
                        live.update(render(cursor), refresh=True)
                        return result
                else:
                    result = handle(key, cursor)
                    if result is not None:
                        live.update(render(cursor), refresh=True)
                        return result
                live.update(render(cursor), refresh=True)

    if keys is not None:
        return step(keys)
    with _cbreak() as fd:
        return step(lambda: read_key(fd))


def line(text: str | Text, active: bool, head: int | None = None) -> Text:
    """One list row, always ONE terminal line (cut with "…" when too wide); the row under the cursor is highlighted
    (markup allowed in a ``str``). ``head``: highlight only the first ``head`` cells after the pointer (a checklist
    row: mark + name), so a coloured tag after it stays readable; None = the whole row."""
    body = Text.from_markup(text) if isinstance(text, str) else text.copy()
    row = Text("❯ " if active else "  ") + body
    row.no_wrap = True
    row.overflow = "ellipsis"
    if active:
        row.stylize(CURSOR_STYLE, 0, len(row) if head is None else 2 + head)
    return row


@dataclass(frozen=True)
class Choice:
    """One checklist row: ``name`` (bold), ``tag`` (one word: a level from ``LEVEL_STYLES`` or a short status;
    ``tag_style`` overrides its colour), ``note`` (dim, short — data texts are at most ~40 characters)."""

    name: str
    note: str = ""
    tag: str = ""
    tag_style: str = ""


def mark(on: bool | None) -> Text:
    """``[x]`` bold green, ``[ ]`` dim, ``[*]`` (locked, always on) bold."""
    if on is None:
        return Text("[*]", style=NAME_STYLE)
    return Text("[x]", style=MARK_ON_STYLE) if on else Text("[ ]", style=MARK_OFF_STYLE)


def columns(choices: Sequence[Choice]) -> tuple[int, int]:
    """(name width, tag width) shared by every row of one list, so the tags and notes line up."""
    name = min(NAME_MAX, max((len(c.name) for c in choices), default=0))
    tag = min(TAG_MAX, max((len(c.tag) for c in choices), default=0))
    return name, tag


def _cell(text: str, width: int) -> str:
    return text if len(text) <= width else text[: max(0, width - 1)] + "…"


def choice_text(choice: Choice, on: bool | None, widths: tuple[int, int], prefix: str = "") -> tuple[Text, int]:
    """The row body (without the pointer) and its head length (mark + name) for ``line(…, head=)``."""
    name_w, tag_w = widths
    row = Text(prefix) + mark(on) + Text(" ")
    row.append(_cell(choice.name, name_w).ljust(name_w), style=NAME_STYLE)
    head = len(row.plain.rstrip())
    if tag_w:
        row.append("  ")
        row.append(_cell(choice.tag, tag_w).ljust(tag_w), style=choice.tag_style or LEVEL_STYLES.get(choice.tag, ""))
    if choice.note:
        row.append("  ")
        row.append(choice.note, style=NOTE_STYLE)
    row.rstrip()
    row.no_wrap = True  # the numbered form prints it as it is: one line there too
    row.overflow = "ellipsis"
    return row, head


def choice_line(choice: Choice, on: bool | None, widths: tuple[int, int], active: bool, prefix: str = "") -> Text:
    """A checklist row on the arrow-key screen (the row rule in the module docstring)."""
    body, head = choice_text(choice, on, widths, prefix)
    return line(body, active, head)


def print_row(console: Console, row: Text) -> None:
    """Print one row of the numbered form as ONE line ("…" when too wide); ``console.print`` would wrap it.
    The cut is shared with the summary rows (``core.log.print_line``, v4.3.2)."""
    print_line(console, row)


def selected_line(title: str, names: Sequence[str], total: int, *, verbose: bool = False) -> Text:
    """The one line after a list: ``<title> 8 of 10 selected``; the names follow only with ``-v`` (the log file
    gets them from the caller's ``ui.ask`` record)."""
    out = Text.from_markup(title) + Text(" ") + Text(f"{len(names)} of {total} selected", style="green")
    if verbose and names:
        out.append(f": {', '.join(names)}", style="green")
    return out


def pick_one(console: Console, title: str, options: Sequence[str], hints: dict[str, str], default: int,
             *, keys: KeySource | None = None) -> str:
    """Single choice: ↑/↓ + Enter (a number jumps there and confirms)."""

    def render(cursor: int) -> RenderableType:
        rows: list[RenderableType] = [Text.from_markup(title)]
        for i, option in enumerate(options):
            hint = f"  [dim]({escape(hints[option])})[/]" if hints.get(option) else ""
            rows.append(line(f"{i + 1:>2}) [bold]{escape(option)}[/]{hint}", i == cursor))
        rows.append(Text("↑/↓ move · Enter select · number = jump and select · Esc back", style=HELP_STYLE))
        return Group(*rows)

    def handle(key: str, cursor: int) -> str | None:
        if key == ESC:  # back: the answer stays what it was
            return options[default] if 0 <= default < len(options) else options[0]
        return options[cursor] if key in (ENTER, SPACE) else None

    answer = key_loop(console, render, len(options), handle, start=default, keys=keys)
    console.print(Text.from_markup(f"{title} [green]{escape(answer)}[/]"))
    return answer


def pick_many(console: Console, title: str, labels: Sequence[str | Choice], chosen: set[int],
              *, keys: KeySource | None = None, verbose: bool = False) -> set[int]:
    """Multiple choice: ↑/↓ move, Space toggles, a = all, n = none, Enter = done, Esc = back (keeps the ticks).
    ``labels``: ``Choice`` rows (the row rule); a plain ``str`` is a name. Prints ONE line after the list."""
    chosen = set(chosen)
    choices = [c if isinstance(c, Choice) else Choice(Text.from_markup(c).plain) for c in labels]
    widths = columns(choices)

    def render(cursor: int) -> RenderableType:
        rows: list[RenderableType] = [Text.from_markup(title)]
        rows += [choice_line(c, i in chosen, widths, i == cursor) for i, c in enumerate(choices)]
        rows.append(Text("↑/↓ move · Space select · a all · n none · Enter done · Esc back", style=HELP_STYLE))
        return Group(*rows)

    def handle(key: str, cursor: int) -> set[int] | None:
        if key == SPACE:
            chosen.symmetric_difference_update({cursor})
        elif key == "a":
            chosen.update(range(len(choices)))
        elif key == "n":
            chosen.clear()
        elif key in (ENTER, ESC):
            return chosen
        return None

    result = key_loop(console, render, len(choices), handle, keys=keys, digit=SPACE)
    names = [choices[i].name for i in sorted(result)]
    console.print(selected_line(title, names, len(choices), verbose=verbose))
    return result
