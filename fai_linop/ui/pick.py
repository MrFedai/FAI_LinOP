"""The numbered multi-pick prompt: the fallback of the arrow-key lists when there is no terminal (D37)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from rich.markup import escape
from rich.prompt import Prompt

from fai_linop.apps.checklist import parse_numbers


def pick_numbers(console: Any, stream: Any, label: str, ids: Sequence[str], chosen: list[str]) -> list[str]:
    """Ask until understood: numbers / ranges, 'all', 'none'; Enter keeps ``chosen``. The caller prints the list."""
    while True:
        text = Prompt.ask(f"{label} (numbers such as 1 3-5, 'all', 'none'; Enter keeps the selection)",
                          default="", show_default=False, console=console, stream=stream).strip().lower()
        if not text:
            return chosen
        if text == "all":
            return list(ids)
        if text == "none":
            return []
        numbers = parse_numbers(text, len(ids))
        if numbers:
            return [ids[n - 1] for n in numbers]
        console.print(f"Not understood: '{escape(text)}' (numbers 1-{len(ids)}, 'all' or 'none')", style="yellow")
