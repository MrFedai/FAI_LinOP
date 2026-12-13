"""Flatpak provider + Flathub fallback (SYS-038, D22).

Apps are installed system-wide from the ``flathub`` remote (one sudo per command, D15). A package that the
mapping table marks ``flatpak`` — or whose native name is missing from the distro repositories while the
table has a Flathub id — is installed from Flathub and labelled "Flatpak" in the summary (no extra prompt, D22).
Adding the Flathub remote itself is a separate, visible plan line (repos.py).
Cache cleaning removes unused runtimes only (``flatpak uninstall --unused``).
Sizes are one batch query (``remote-ls`` / ``list``), never one call per app. A network failure is not "not found":
it sets ``unreachable`` and the plan says so (``UNREACHABLE_NOTE``).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING

from fai_linop.package.base import (
    Impact,
    PackageInfo,
    PackageProvider,
    SearchHit,
    Step,
    counter_percent,
    parse_key_values,
    parse_size,
    register_progress,
    tool_speed,
)

if TYPE_CHECKING:
    from fai_linop.core.runner import Result

# Progress (v4.3.2 K-4), candidate format: flatpak's transaction lines ``Installing 2/5… 45%  1.2 MB/s`` (without a
# terminal it may print only ``Installing 2/5…`` per step: then the step counter and the elapsed time).
_OP_RE = re.compile(r"^(Installing|Updating|Uninstalling)\s+(\d+)/(\d+)")
_PERCENT_RE = re.compile(r"(\d{1,3})%")


def parse_progress(line: str) -> Step | None:
    """One flatpak output line -> a progress Step, or None. A percent on the line wins over the step counter."""
    found = _OP_RE.match(line.strip())
    if found is None:
        return None
    number, total = int(found.group(2)), int(found.group(3))
    percent = _PERCENT_RE.search(line[found.end():])
    where = f"{number}/{total}"
    if percent is not None:
        return Step(found.group(1), float(percent.group(1)), where, tool_speed(line))
    return Step(found.group(1), counter_percent(number, total), where)


register_progress("flatpak", parse_progress)

REMOTE = "flathub"
UNREACHABLE_NOTE = "Flathub not reachable — Flatpak apps not checked"
_NETWORK_ERROR = re.compile(r"Could not resolve|Unable to load summary|Could not connect", re.IGNORECASE)


def network_failure(res: Result) -> bool:
    return res.timed_out or (not res.ok and _NETWORK_ERROR.search(res.stderr) is not None)


def parse_remote_info(text: str, *, installed: bool = False) -> PackageInfo | None:
    """``flatpak remote-info flathub <id>`` / ``flatpak info <id>``: right-aligned ``Key: value`` lines."""
    kv = parse_key_values(text, indented_keys=True)
    app_id = kv.get("ID")
    if not app_id:
        return None
    title = next((line.strip() for line in text.splitlines() if line.strip() and ":" not in line), "")
    return PackageInfo(
        name=app_id,
        version=kv.get("Version", ""),
        description=title,
        repository=kv.get("Origin", REMOTE),
        installed=installed,
        download_size=parse_size(kv["Download"]) if "Download" in kv else None,
        installed_size=parse_size(kv["Installed"]) if "Installed" in kv else None,
    )


def parse_columns(text: str) -> list[list[str]]:
    """Tab-separated ``--columns=`` output; "No matches found" and blank lines are skipped."""
    rows = []
    for line in text.splitlines():
        if line.strip() and not line.startswith("No matches"):
            rows.append([c.strip() for c in line.split("\t")])
    return rows


class FlatpakProvider(PackageProvider):
    name = "flatpak"
    source = "flatpak"
    families = ("arch", "debian", "fedora")
    binary = "flatpak"

    def __init__(self, runner, remote: str = REMOTE) -> None:
        super().__init__(runner)
        self.remote = remote
        self.unreachable = False  # the last remote query failed because Flathub could not be reached

    # --------------------------------------------------- command builders
    def refresh_argv(self) -> tuple[str, ...]:
        return ("flatpak", "update", "--appstream", "-y", "--noninteractive")

    def install_argv(self, names: Sequence[str]) -> tuple[str, ...]:
        return ("flatpak", "install", "-y", "--noninteractive", self.remote, *names)

    def remove_argv(self, names: Sequence[str]) -> tuple[str, ...]:
        return ("flatpak", "uninstall", "-y", "--noninteractive", *names)

    def upgrade_argv(self) -> tuple[str, ...]:
        return ("flatpak", "update", "-y", "--noninteractive")

    def clean_cache_argv(self, keep: int = 2) -> tuple[str, ...]:
        if not self.present():
            return ()
        return ("flatpak", "uninstall", "--unused", "-y", "--noninteractive")

    # ------------------------------------------------------------ queries
    def remotes(self) -> set[str]:
        if not self.present():
            return set()
        res = self._query(["flatpak", "remotes", "--columns=name"])
        return {row[0] for row in parse_columns(res.stdout) if row}

    def installed(self, names: Sequence[str]) -> set[str]:
        if not names or not self.present():
            return set()
        res = self._query(["flatpak", "list", "--app", "--columns=application"])
        return {row[0] for row in parse_columns(res.stdout) if row} & set(names)

    def available(self, names: Sequence[str]) -> set[str]:
        """Names the remote offers: ONE ``remote-ls`` and an intersection. When it cannot be reached ``unreachable``
        is set: a name missing from the result is then unchecked, not unavailable."""
        self.unreachable = False
        if not names or not self.present():
            return set()
        res = self._query(["flatpak", "remote-ls", "--app", "--columns=application", self.remote])
        if network_failure(res):
            self.unreachable = True
        if not res.ok or res.timed_out:
            return set()
        return {row[0] for row in parse_columns(res.stdout) if row} & set(names)

    def sizes(self, names: Sequence[str]) -> dict[str, tuple[int | None, int | None]]:
        """One ``remote-ls`` for all names."""
        self.unreachable = False
        if not names or not self.present():
            return {}
        res = self._query(["flatpak", "remote-ls", "--columns=application,download-size,installed-size", self.remote])
        if network_failure(res):
            self.unreachable = True
        if not res.ok or res.timed_out:
            return {}
        wanted = set(names)
        return {row[0]: (parse_size(row[1]), parse_size(row[2]))
                for row in parse_columns(res.stdout) if len(row) > 2 and row[0] in wanted}

    def search(self, term: str) -> list[SearchHit]:
        if not self.present():
            return []
        res = self._query(["flatpak", "search", "--columns=application,name,description", term])
        return [SearchHit(r[0], description=r[2] if len(r) > 2 else (r[1] if len(r) > 1 else ""), repository=self.remote)
                for r in parse_columns(res.stdout) if r]

    def info(self, name: str) -> PackageInfo | None:
        if not self.present():
            return None
        local = self._query(["flatpak", "info", name])
        if local.ok:
            info = parse_remote_info(local.stdout, installed=True)
            if info:
                return info
        res = self._query(["flatpak", "remote-info", self.remote, name])
        return parse_remote_info(res.stdout) if res.ok else None

    def dependency_impact(self, names: Sequence[str]) -> Impact:
        """Removing an app removes only the app; shared runtimes go with ``clean_cache`` (unused)."""
        requested = tuple(names)
        sizes: dict[str, int | None] = {}
        if requested and self.present():
            res = self._query(["flatpak", "list", "--app", "--columns=application,size"])  # local, one call
            sizes = {row[0]: parse_size(row[1]) for row in parse_columns(res.stdout) if len(row) > 1}
        known = [sizes.get(n) for n in requested]
        freed = sum(s for s in known if s) if all(known) else None
        return Impact(requested, requested, freed)

    def orphans(self) -> list[str]:
        return []  # unused runtimes are handled by clean_cache (flatpak uninstall --unused)
