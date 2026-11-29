"""FAI_LinOP's own fontconfig file (D34e, TRM-022, ARCHITECTURE §8).

``~/.config/fontconfig/conf.d/50-linop-fallback.conf`` holds one ``<alias binding="same">`` per font a dotfile asks
for. ``<accept>`` inserts the profile's preference order right AFTER the requested family, so the requested font
wins whenever it is installed and the chain takes over only when it is missing. No dotfile is changed and no new
D18 substitution exists: the dotfiles keep naming their own fonts (D8).

The content depends only on the requested families and the profile order, never on what is installed at the moment,
so a second run renders the same bytes (idempotent) and installing a font later needs no rewrite.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from xml.sax.saxutils import escape

TARGET = ".config/fontconfig/conf.d/50-linop-fallback.conf"  # relative to $HOME
NAME = "50-linop-fallback.conf"

HEADER = (
    '<?xml version="1.0"?>\n'
    '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
    "<!-- Written by FAI_LinOP (fonts.manager, D34e). Do not edit: `linop` rewrites this file.\n"
    "     A requested font wins when installed; otherwise the profile's [fonts] order applies.\n"
    "     Remove it with `linop rollback` or by deleting this file. -->\n"
)


def chain_without(requested: str, chain: Sequence[str]) -> list[str]:
    """The fallback order for ``requested``: the profile chain minus the requested family, no duplicates."""
    seen: set[str] = {requested.casefold()}
    out: list[str] = []
    for family in chain:
        key = family.casefold()
        if family.strip() and key not in seen:
            seen.add(key)
            out.append(family)
    return out


def render(aliases: Mapping[str, Sequence[str]]) -> bytes:
    """``{requested family: fallback chain}`` -> the file bytes (sorted by family: stable output)."""
    lines = [HEADER, "<fontconfig>\n"]
    for requested in sorted(aliases, key=str.casefold):
        chain = chain_without(requested, aliases[requested])
        if not chain:
            continue
        lines.append('  <alias binding="same">\n')
        lines.append(f"    <family>{escape(requested)}</family>\n")
        lines.append("    <accept>")
        lines.append("".join(f"<family>{escape(f)}</family>" for f in chain))
        lines.append("</accept>\n")
        lines.append("  </alias>\n")
    lines.append("</fontconfig>\n")
    return "".join(lines).encode("utf-8")
