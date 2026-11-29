"""Flatpak provider + Flathub fallback (SYS-038, D22).

Apps are installed system-wide from the ``flathub`` remote (one sudo per command, D15). A package that the
mapping table marks ``flatpak`` — or whose native name is missing from the distro repositories while the
table has a Flathub id — is installed from Flathub and labelled "Flatpak" in the summary (no extra prompt, D22).
Adding the Flathub remote itself is a separate, visible plan line (repos.py).
Cache cleaning removes unused runtimes only (``flatpak uninstall --unused``).
"""

from __future__ import annotations

from collections.abc import Sequence

from fai_linop.package.base import Impact, PackageInfo, PackageProvider, SearchHit, parse_key_values, parse_size

REMOTE = "flathub"
REMOTE_URL = "https://dl.flathub.org/repo/flathub.flatpakrepo"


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
        if not self.present():
            return set()
        return {n for n in names if self._query(["flatpak", "remote-info", self.remote, n]).ok}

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
        sizes = [self.info(n) for n in names]
        freed = sum(i.installed_size or 0 for i in sizes if i) if all(i and i.installed_size for i in sizes) else None
        return Impact(requested, requested, freed)

    def orphans(self) -> list[str]:
        return []  # unused runtimes are handled by clean_cache (flatpak uninstall --unused)
