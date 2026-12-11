"""apt provider: one provider for the Debian family (SYS-036, D4).

Debian 13 and Ubuntu 24.04 / 26.04 share every command; the only differences are the mapping column
(``debian`` / ``ubuntu``) and PPA support, which live in a small subclass (``UbuntuAptProvider``).
apt runs with ``DEBIAN_FRONTEND=noninteractive`` passed through ``env`` (sudo resets the environment).

Removal is ``apt-get remove`` (configuration files stay; no purge). Cache cleaning is ``apt-get autoclean``
(only package files that can no longer be downloaded).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from fai_linop.package.base import Impact, PackageInfo, PackageProvider, SearchHit, parse_key_values, parse_size, split_blocks

NONINTERACTIVE = ("env", "DEBIAN_FRONTEND=noninteractive")
DPKG_FORMAT = "${Package}\\t${Status}\\t${Version}\\n"


def parse_policy(text: str) -> dict[str, tuple[str, str]]:
    """``apt-cache policy a b`` → ``{name: (installed, candidate)}`` with ``"(none)"`` kept as ``""``."""
    out: dict[str, tuple[str, str]] = {}
    current = ""
    installed = candidate = ""
    for line in text.splitlines():
        if line and not line[:1].isspace() and line.rstrip().endswith(":"):
            if current:
                out[current] = (installed, candidate)
            current, installed, candidate = line.rstrip()[:-1], "", ""
            continue
        stripped = line.strip()
        if stripped.startswith("Installed:"):
            value = stripped.split(":", 1)[1].strip()
            installed = "" if value == "(none)" else value
        elif stripped.startswith("Candidate:"):
            value = stripped.split(":", 1)[1].strip()
            candidate = "" if value == "(none)" else value
    if current:
        out[current] = (installed, candidate)
    return out


def parse_dpkg_query(text: str) -> dict[str, str]:
    """``dpkg-query -W -f '${Package}\\t${Status}\\t${Version}\\n'`` → ``{name: version}`` of installed packages.

    ``deinstall ok config-files`` (removed, configs left) does not count as installed.
    """
    out: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[1].split()[-1:] == ["installed"]:
            out[parts[0]] = parts[2]
    return out


def parse_show(text: str, *, installed: set[str] | None = None) -> list[PackageInfo]:
    """``apt-cache show --no-all-versions`` records. ``Size`` is bytes, ``Installed-Size`` KiB."""
    out: list[PackageInfo] = []
    installed = installed or set()
    for block in split_blocks(text):
        kv = parse_key_values(block)
        if "Package" not in kv:
            continue
        isize = kv.get("Installed-Size", "")
        summary = re.search(r"^Description(?:-[a-z]+)?:\s*(.*)$", block, re.MULTILINE)
        out.append(PackageInfo(
            name=kv["Package"],
            version=kv.get("Version", ""),
            description=summary.group(1).strip() if summary else "",
            repository=kv.get("Section", ""),
            installed=kv["Package"] in installed,
            download_size=int(kv["Size"]) if kv.get("Size", "").isdigit() else None,
            installed_size=int(isize) * 1024 if isize.isdigit() else None,
            depends=tuple(d.strip().split()[0] for d in kv.get("Depends", "").split(",") if d.strip()),
        ))
    return out


def parse_search(text: str) -> list[SearchHit]:
    """``apt-cache search --names-only``: ``name - description``."""
    hits = []
    for line in text.splitlines():
        name, sep, desc = line.partition(" - ")
        if sep and name.strip():
            hits.append(SearchHit(name.strip(), description=desc.strip()))
    return hits


_FREED_RE = re.compile(r"(?:After this operation, (.+?) disk space will be freed|Freed space:\s*(.+))")


def parse_simulation(text: str) -> tuple[tuple[str, ...], int | None]:
    """``apt-get -s remove`` / ``apt-get -s autoremove``: ``Remv name [ver]`` lines + freed space."""
    removed = tuple(m.group(1) for m in re.finditer(r"^Remv (\S+)", text, re.MULTILINE))
    freed = None
    m = _FREED_RE.search(text)
    if m:
        freed = parse_size((m.group(1) or m.group(2)).strip().rstrip("."))
    return removed, freed


class AptProvider(PackageProvider):
    name = "apt"
    source = "repo"
    families = ("debian",)
    binary = "apt-get"
    column = "debian"  # mapping-table column (data/packages.toml)
    supports_ppa = False

    # --------------------------------------------------- command builders
    def refresh_argv(self) -> tuple[str, ...]:
        return ("apt-get", "update")

    def install_argv(self, names: Sequence[str]) -> tuple[str, ...]:
        return (*NONINTERACTIVE, "apt-get", "install", "-y", "--no-remove", *names)  # conflict = apt error, never a silent removal

    def remove_argv(self, names: Sequence[str]) -> tuple[str, ...]:
        return (*NONINTERACTIVE, "apt-get", "remove", "-y", *names)  # never --autoremove: only the shown names

    def upgrade_argv(self) -> tuple[str, ...]:
        return (*NONINTERACTIVE, "apt-get", "upgrade", "--with-new-pkgs", "-y")  # new dependencies, no removal

    def clean_cache_argv(self, keep: int = 2) -> tuple[str, ...]:
        return ("apt-get", "autoclean")

    # ------------------------------------------------------------ queries
    def installed(self, names: Sequence[str]) -> set[str]:
        if not names:
            return set()
        res = self._query(["dpkg-query", "-W", "-f", DPKG_FORMAT, *names])
        return set(parse_dpkg_query(res.stdout)) & set(names)

    def available(self, names: Sequence[str]) -> set[str]:
        if not names:
            return set()
        policy = parse_policy(self._query(["apt-cache", "policy", *names]).stdout)
        return {n for n, (_, candidate) in policy.items() if candidate} & set(names)

    def search(self, term: str) -> list[SearchHit]:
        return parse_search(self._query(["apt-cache", "search", "--names-only", term]).stdout)

    def info(self, name: str) -> PackageInfo | None:
        res = self._query(["apt-cache", "show", "--no-all-versions", name])
        found = parse_show(res.stdout, installed=self.installed([name]))
        return found[0] if found else None

    def sizes(self, names: Sequence[str]) -> dict[str, tuple[int | None, int | None]]:
        if not names:
            return {}
        res = self._query(["apt-cache", "show", "--no-all-versions", *names])
        return {i.name: (i.download_size, i.installed_size) for i in parse_show(res.stdout)}

    def dependency_impact(self, names: Sequence[str]) -> Impact:
        requested = tuple(names)
        res = self._query(["apt-get", "-s", "remove", *names])  # same command as the removal itself
        if not res.ok:
            last = res.stderr.strip().splitlines()[-1] if res.stderr.strip() else f"apt-get exit code {res.returncode}"
            return Impact(requested, ok=False, message=last)
        removed, freed = parse_simulation(res.stdout)
        return Impact(requested, removed, freed)

    def orphans(self) -> list[str]:
        removed, _ = parse_simulation(self._query(["apt-get", "-s", "autoremove"]).stdout)
        return list(removed)


class UbuntuAptProvider(AptProvider):
    """Ubuntu: same commands, ``ubuntu`` mapping column, PPAs allowed (repos.py, opt-in)."""

    name = "apt"
    column = "ubuntu"
    supports_ppa = True

    @classmethod
    def supports(cls, facts) -> bool:  # type: ignore[override]
        return facts.get("family") == "debian" and facts.get("distro_id") == "ubuntu"
