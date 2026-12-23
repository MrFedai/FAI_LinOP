"""Package mapping table (SYS-039, SYS-040): logical id → per-distro install method (data/packages.toml).

Every package names all four target distros explicitly — ``arch``, ``debian``, ``ubuntu``, ``fedora`` — with one
method each:

    "name"                                   = { repo = "name" }   (official repositories)
    { repo = "steam", requires = "multilib" }  official, but needs a third-party / optional repo enabled first
    { aur = "name" }                          Arch User Repository (Arch only; helper + PKGBUILD review)
    { flatpak = "app.id" }                    Flathub (D22)
    { ppa = "owner/name", name = "pkg" }      Ubuntu PPA (opt-in, repos.py)
    { copr = "owner/project", name = "pkg" }  Fedora COPR (opt-in, repos.py)
    { unavailable = "reason" }                not offered on that distro; the reason is shown

Optional per entry: ``since = "24.10"`` (the method applies from that release on; older releases use ``older``,
another method table, or are unavailable), ``note``. Per package: ``groups``, ``description``, ``flatpak`` (Flathub
id used when the native name is missing at runtime — D22), ``alternatives``, ``optional``, ``v25`` (ArCoN name),
``recommended`` (debloat: ticked when nothing is saved, K-4).

An id that is not in the table is reported as unknown — never guessed (SYS-040).
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PACKAGES_TOML = Path(__file__).resolve().parent.parent / "data" / "packages.toml"

DISTROS = ("arch", "debian", "ubuntu", "fedora")
METHODS = ("repo", "aur", "flatpak", "ppa", "copr", "unavailable")
FAMILY_OF = {"arch": "arch", "debian": "debian", "ubuntu": "debian", "fedora": "fedora"}
# methods / required repos that only make sense on some distros
METHOD_DISTROS = {"aur": ("arch",), "ppa": ("ubuntu",), "copr": ("fedora",)}
REQUIRES = {
    "multilib": ("arch",),
    "rpmfusion-free": ("fedora",),
    "rpmfusion-nonfree": ("fedora",),
    "debian-contrib": ("debian",),
    "debian-non-free": ("debian",),
}
GROUPS = (
    # D28 application groups
    "base", "essentials", "media", "cyber", "remote", "privacy", "power",
    # module-owned sets
    "recovery", "optimization", "tooling", "gaming", "gpu", "security", "hardened", "terminal", "shell",
    "hyprland", "gnome", "debloat", "blackarch", "system",
)
D28_REMOVED = ("x11vnc", "stacer", "stirling-pdf", "pinokio", "flameshot", "switcheroo")


def column_for(family: str, distro_id: str | None = None) -> str:
    """Mapping column for a distro family (from M2): Ubuntu (and what M2 reports as Ubuntu-like) uses ``ubuntu``."""
    if family == "debian":
        return "ubuntu" if distro_id == "ubuntu" else "debian"
    if family in ("arch", "fedora"):
        return family
    raise ValueError(f"unsupported family '{family}' (expected arch, debian or fedora)")


def _version_key(version: str) -> tuple[int, ...]:
    parts = []
    for piece in version.split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


@dataclass(frozen=True)
class Resolution:
    """How one logical id is installed on one distro."""

    id: str
    distro: str
    method: str  # repo | aur | flatpak | ppa | copr | unavailable | unknown
    name: str = ""  # package name or Flathub id
    repo: str = ""  # third-party / optional repository that must be enabled first ("" = none)
    fallback: str = ""  # Flathub id if the native name turns out to be missing (D22)
    reason: str = ""
    note: str = ""

    @property
    def installable(self) -> bool:
        return self.method in ("repo", "aur", "flatpak", "ppa", "copr")

    @property
    def label(self) -> str:
        """Summary tag: "Flatpak" for Flathub installs (D22), else the source."""
        return {"repo": "", "aur": "AUR", "flatpak": "Flatpak", "ppa": f"PPA {self.repo[4:]}",
                "copr": f"COPR {self.repo[5:]}"}.get(self.method, self.method)


@dataclass(frozen=True)
class Package:
    id: str
    data: Mapping[str, Any]

    @property
    def groups(self) -> tuple[str, ...]:
        return tuple(self.data.get("groups", ()))

    @property
    def description(self) -> str:
        return str(self.data.get("description", ""))

    @property
    def flatpak(self) -> str:
        return str(self.data.get("flatpak", ""))

    @property
    def optional(self) -> bool:
        return bool(self.data.get("optional", False))

    @property
    def recommended(self) -> bool:
        return bool(self.data.get("recommended", False))

    @property
    def alternatives(self) -> tuple[str, ...]:
        return tuple(self.data.get("alternatives", ()))

    @property
    def v25(self) -> str:
        return str(self.data.get("v25", self.id))

    def entry(self, distro: str) -> Any:
        return self.data.get(distro)


@dataclass
class Catalog:
    packages: dict[str, Package] = field(default_factory=dict)
    meta: Mapping[str, Any] = field(default_factory=dict)
    _native_names: dict[str, frozenset[str]] = field(default_factory=dict, init=False, repr=False, compare=False)

    @classmethod
    def load(cls, path: Path = PACKAGES_TOML) -> Catalog:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
        pkgs = {pid: Package(pid, body) for pid, body in data.get("pkg", {}).items()}
        return cls(pkgs, data.get("meta", {}))

    def __contains__(self, pid: object) -> bool:
        return pid in self.packages

    def __len__(self) -> int:
        return len(self.packages)

    def group(self, name: str, *, include_optional: bool = True) -> list[str]:
        return [p.id for p in self.packages.values()
                if name in p.groups and (include_optional or not p.optional)]

    def native_names_of(self, group: str) -> frozenset[str]:
        """Every distribution package name the group's ids map to, on any distribution (worked out once)."""
        if group not in self._native_names:
            names = {self.resolve(pid, column).name for pid in self.group(group) for column in DISTROS}
            self._native_names[group] = frozenset(names - {""})
        return self._native_names[group]

    def by_v25(self, name: str) -> Package | None:
        """Look up a package by its ArCoN v2.5 name (``libreoffice-fresh``, ``localsend-bin`` …) or id."""
        if name in self.packages:
            return self.packages[name]
        return next((p for p in self.packages.values() if p.v25 == name), None)

    # ------------------------------------------------------------ resolve
    def resolve(self, pid: str, distro: str, version: str | None = None) -> Resolution:
        if distro not in DISTROS:
            raise ValueError(f"unknown distro column '{distro}'")
        pkg = self.packages.get(pid)
        if pkg is None:
            return Resolution(pid, distro, "unknown", reason="not in data/packages.toml (reported, never guessed)")
        return _resolve_entry(pkg, distro, pkg.entry(distro), version)

    def resolve_all(self, ids: Iterable[str], distro: str, version: str | None = None) -> list[Resolution]:
        return [self.resolve(pid, distro, version) for pid in dict.fromkeys(ids)]

    # ----------------------------------------------------------- validate
    def problems(self) -> list[str]:
        """Every malformed or missing mapping; an empty list = the table is complete (gate: M3)."""
        out: list[str] = []
        for pid, pkg in self.packages.items():
            if not pkg.description:
                out.append(f"{pid}: missing description")
            for group in pkg.groups:
                if group not in GROUPS:
                    out.append(f"{pid}: unknown group '{group}'")
            for alt in pkg.alternatives:
                if alt not in self.packages:
                    out.append(f"{pid}: alternative '{alt}' is not in the table")
            for distro in DISTROS:
                entry = pkg.entry(distro)
                if entry is None:
                    out.append(f"{pid}: no mapping for {distro} (write the name or an explicit unavailable)")
                    continue
                out += [f"{pid}.{distro}: {p}" for p in _entry_problems(entry, distro)]
        for removed in D28_REMOVED:
            if removed in self.packages or any(p.v25 == removed for p in self.packages.values()):
                out.append(f"{removed}: removed by D28 but still in the table")
        return out


def _resolve_entry(pkg: Package, distro: str, entry: Any, version: str | None) -> Resolution:
    if isinstance(entry, str):
        entry = {"repo": entry}
    if not isinstance(entry, Mapping):
        return Resolution(pkg.id, distro, "unknown", reason=f"no mapping for {distro} (reported, never guessed)")
    since = entry.get("since")
    if since and version and _version_key(version) < _version_key(str(since)):
        older = entry.get("older")
        if older:
            return _resolve_entry(pkg, distro, older, version)
        return Resolution(pkg.id, distro, "unavailable", fallback=pkg.flatpak,
                          reason=f"packaged from {distro} {since} on (this is {version})", note=entry.get("note", ""))
    note = str(entry.get("note", ""))
    method = next((m for m in METHODS if m in entry), "")
    if method == "unavailable":
        return Resolution(pkg.id, distro, "unavailable", fallback=pkg.flatpak, reason=str(entry["unavailable"]),
                          note=note)
    if method == "repo":
        return Resolution(pkg.id, distro, "repo", str(entry["repo"]), repo=str(entry.get("requires", "")),
                          fallback=pkg.flatpak, note=note)
    if method == "aur":
        return Resolution(pkg.id, distro, "aur", str(entry["aur"]), repo="aur", fallback=pkg.flatpak, note=note)
    if method == "flatpak":
        return Resolution(pkg.id, distro, "flatpak", str(entry["flatpak"]), repo="flathub", note=note)
    if method == "ppa":
        return Resolution(pkg.id, distro, "ppa", str(entry.get("name", pkg.id)), repo=f"ppa:{entry['ppa']}",
                          fallback=pkg.flatpak, note=note)
    if method == "copr":
        return Resolution(pkg.id, distro, "copr", str(entry.get("name", pkg.id)), repo=f"copr:{entry['copr']}",
                          fallback=pkg.flatpak, note=note)
    return Resolution(pkg.id, distro, "unknown", reason=f"malformed mapping for {distro}")


def _entry_problems(entry: Any, distro: str) -> list[str]:
    if isinstance(entry, str):
        return [] if entry.strip() else ["empty name (use { unavailable = \"reason\" })"]
    if not isinstance(entry, Mapping):
        return [f"must be a name or a table, got {type(entry).__name__}"]
    out: list[str] = []
    methods = [m for m in METHODS if m in entry]
    if len(methods) != 1:
        return [f"needs exactly one method of {', '.join(METHODS)}, got {methods or 'none'}"]
    method = methods[0]
    if not str(entry[method]).strip():
        out.append(f"{method} needs a value")
    allowed = METHOD_DISTROS.get(method)
    if allowed and distro not in allowed:
        out.append(f"method '{method}' is only valid on {', '.join(allowed)}")
    if method in ("ppa", "copr") and not str(entry.get("name", "")).strip():
        out.append(f"{method} needs the package 'name'")
    requires = entry.get("requires")
    if requires is not None:
        if method != "repo":
            out.append("'requires' is only valid with repo")
        elif requires not in REQUIRES:
            out.append(f"unknown required repository '{requires}'")
        elif distro not in REQUIRES[requires]:
            out.append(f"repository '{requires}' does not exist on {distro}")
    known = set(METHODS) | {"requires", "name", "since", "older", "note"}
    extra = set(entry) - known
    if extra:
        out.append(f"unknown keys {sorted(extra)}")
    if "older" in entry:
        if "since" not in entry:
            out.append("'older' needs 'since'")
        out += [f"older: {p}" for p in _entry_problems(entry["older"], distro)]
    return out
