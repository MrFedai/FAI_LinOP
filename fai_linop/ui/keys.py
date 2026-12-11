"""Arrow-key lists (owner 2026-11-29, D37): ↑/↓ move, Space selects, Enter confirms — like the v2.5 menus, but no
re-typing. Stdlib only (termios cbreak mode, no curses / Textual, works over SSH). When stdin is not a terminal (tests,
pipes, ``linop < answers``) the callers keep their numbered prompts, so nothing depends on this module to work.
"""

from __future__ import annotations

import os
import select
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.markup import escape
from rich.text import Text

UP, DOWN, SPACE, ENTER, ESC = "up", "down", "space", "enter", "esc"
_SEQUENCES = {"\x1b[A": UP, "\x1bOA": UP, "\x1b[B": DOWN, "\x1bOB": DOWN, " ": SPACE, "\r": ENTER, "\n": ENTER,
              "\x1b": ESC, "k": UP, "j": DOWN}
HELP_STYLE = "dim"
QUESTION = "bold yellow"  # v2.5 colours: questions bold yellow ">> …"; progress "[*]" green (ui/report.py)
CURSOR_STYLE = "reverse"
DETAIL_STYLE = "dim"  # D37: what a question does, one line printed before it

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


def line(text: str, active: bool) -> Text:
    """One list row; the row under the cursor is highlighted (markup allowed in ``text``)."""
    row = Text.from_markup(("❯ " if active else "  ") + text)
    if active:
        row.stylize(CURSOR_STYLE)
    return row


def pick_one(console: Console, title: str, options: Sequence[str], hints: dict[str, str], default: int,
             *, keys: KeySource | None = None) -> str:
    """Single choice: ↑/↓ + Enter (a number jumps there and confirms)."""

    def render(cursor: int) -> RenderableType:
        rows: list[RenderableType] = [Text.from_markup(title)]
        for i, option in enumerate(options):
            hint = f"  [dim]({escape(hints[option])})[/]" if hints.get(option) else ""
            rows.append(line(f"{i + 1:>2}) [bold]{escape(option)}[/]{hint}", i == cursor))
        rows.append(Text("↑/↓ move · Enter select · number = jump and select", style=HELP_STYLE))
        return Group(*rows)

    def handle(key: str, cursor: int) -> str | None:
        return options[cursor] if key in (ENTER, SPACE) else None

    answer = key_loop(console, render, len(options), handle, start=default, keys=keys)
    console.print(Text.from_markup(f"{title} [green]{escape(answer)}[/]"))
    return answer


def pick_many(console: Console, title: str, labels: Sequence[str], chosen: set[int],
              *, keys: KeySource | None = None) -> set[int]:
    """Multiple choice: ↑/↓ move, Space toggles, a = all, n = none, Enter = done."""
    chosen = set(chosen)

    def render(cursor: int) -> RenderableType:
        rows: list[RenderableType] = [Text.from_markup(title)]
        for i, label in enumerate(labels):
            mark = "[green]x[/]" if i in chosen else " "
            rows.append(line(f"[{mark}] {label}", i == cursor))
        rows.append(Text("↑/↓ move · Space select · a all · n none · Enter done", style=HELP_STYLE))
        return Group(*rows)

    def handle(key: str, cursor: int) -> set[int] | None:
        if key == SPACE:
            chosen.symmetric_difference_update({cursor})
        elif key == "a":
            chosen.update(range(len(labels)))
        elif key == "n":
            chosen.clear()
        elif key in (ENTER, ESC):
            return chosen
        return None

    result = key_loop(console, render, len(labels), handle, keys=keys, digit=SPACE)
    names = [Text.from_markup(labels[i]).plain.split(":")[0] for i in sorted(result)]
    console.print(Text.from_markup(f"{title} [green]{escape(', '.join(names)) or 'none'}[/]"))
    return result
