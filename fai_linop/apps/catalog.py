"""Application catalog (APP-016), selection (the preset, single apps, APP-018 queue) and the custom list (APP-014).

``data/apps.toml`` names the applications (id, name, category, description, optional, services) and refers to the
logical package ids of ``data/packages.toml``, which stays the ONE source of per-distro names and install methods
(repo / AUR / Flatpak / PPA / COPR / unavailable with a reason). An app id is its first package id, so the
profile's ``packages.extra`` (logical ids) can hold single apps without a second naming scheme.

One preset (owner 2026-12-11): ``recommended`` = the apps marked ``recommended = true`` in ``data/apps.toml`` (★);
``base`` stays always installed (D28). The six former D28 presets (essentials, media, cyber, remote, privacy, power)
remain package groups in ``data/packages.toml`` (factory reset targets, the BlackArch overlap), not presets.

The selection is saved in the profile as the preset + single apps (D30): ``packages.groups`` keeps ``base`` and
``recommended`` when every recommended app is selected, ``packages.extra`` the remaining apps and any loose logical
ids. Deselecting one recommended app therefore turns the preset into single apps — nothing is forced. Former
preset names in an older profile are read, kept in the file and ignored (``Selection.legacy``).
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fai_linop.core.profile import APP_GROUPS, LEGACY_APP_GROUPS
from fai_linop.package.drivers import graphics_driver
from fai_linop.package.mapping import DISTROS, Catalog, Resolution

APPS_TOML = Path(__file__).resolve().parent.parent / "data" / "apps.toml"
BASE = "base"  # D28: always installed
RECOMMENDED = "recommended"  # the one preset (owner 2026-12-11)
PRESETS = APP_GROUPS  # profile order: base, recommended
PACKAGE_GROUPS = LEGACY_APP_GROUPS  # the former D28 presets: package groups of data/packages.toml
APP_KEYS = {"name", "category", "packages", "description", "recommended", "services", "default"}
_UNIT = re.compile(r"^[A-Za-z0-9@_.:-]+\.service$")
_TOKEN = re.compile(r"^[A-Za-z0-9@._+-]+$")


@dataclass(frozen=True)
class App:
    id: str
    name: str
    category: str
    packages: tuple[str, ...]
    description: str = ""
    recommended: bool = False  # ★, in the recommended preset
    services: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()  # base / D28 package groups it belongs to (from its packages' groups)
    default: bool = False  # ticked while the profile has no saved selection (data field, never an app name)

    @property
    def locked(self) -> bool:
        """Base apps are always installed (D28): shown, never deselected."""
        return BASE in self.groups

    @property
    def optional(self) -> bool:
        """In no preset: picked only one by one."""
        return not self.recommended and not self.locked


@dataclass
class AppCatalog:
    categories: dict[str, str]
    apps: dict[str, App]
    packages: Catalog
    raw: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path = APPS_TOML, packages: Catalog | None = None) -> AppCatalog:
        packages = packages or Catalog.load()
        with path.open("rb") as fh:
            data = tomllib.load(fh)
        categories = {str(k): str(v) for k, v in data.get("category", {}).items()}
        apps: dict[str, App] = {}
        for app_id, body in data.get("app", {}).items():
            pkgs = tuple(str(p) for p in body.get("packages", ()))
            groups = {g for pid in pkgs if pid in packages for g in packages.packages[pid].groups}
            first = packages.packages.get(pkgs[0]) if pkgs else None
            apps[app_id] = App(
                id=app_id,
                name=str(body.get("name", "")),
                category=str(body.get("category", "")),
                packages=pkgs,
                description=str(body.get("description") or (first.description if first else "")),
                recommended=bool(body.get("recommended", False)),
                services=tuple(str(s) for s in body.get("services", ())),
                groups=tuple(g for g in (BASE, *PACKAGE_GROUPS) if g in groups),
                default=bool(body.get("default", False)),
            )
        return cls(categories, apps, packages, data.get("app", {}))

    # ------------------------------------------------------------ queries
    def in_category(self, category: str) -> list[App]:
        return [a for a in self.apps.values() if a.category == category]

    def preset(self, group: str) -> list[str]:
        """App ids of ``recommended`` (the ★ apps) or of a package group (base, cyber, …), in catalog order."""
        if group == RECOMMENDED:
            return [a.id for a in self.apps.values() if a.recommended]
        return [a.id for a in self.apps.values() if group in a.groups]

    def resolve(self, app: App, distro: str, version: str | None = None) -> list[Resolution]:
        return [self.packages.resolve(pid, distro, version) for pid in app.packages]

    # ----------------------------------------------------------- validate
    def problems(self) -> list[str]:
        """Every malformed entry; [] = valid. Every app must resolve on all four distros or be explicitly
        unavailable there with a reason (never a missing mapping)."""
        out: list[str] = []
        owner: dict[str, str] = {}
        for app_id, body in self.raw.items():
            extra = set(body) - APP_KEYS
            if extra:
                out.append(f"{app_id}: unknown keys {sorted(extra)}")
        for app in self.apps.values():
            where = app.id
            if not app.name:
                out.append(f"{where}: missing name")
            if app.category not in self.categories:
                out.append(f"{where}: unknown category '{app.category}'")
            if not app.packages:
                out.append(f"{where}: no packages")
                continue
            if app.packages[0] != app.id:
                out.append(f"{where}: the first package must be the app id (got '{app.packages[0]}')")
            for pid in app.packages:
                if pid not in self.packages:
                    out.append(f"{where}: package '{pid}' is not in data/packages.toml")
                elif pid in owner:
                    out.append(f"{where}: package '{pid}' already belongs to app '{owner[pid]}'")
                else:
                    owner[pid] = app.id
            if app.recommended and app.locked:
                out.append(f"{where}: a base app is always installed, it cannot be recommended too")
            for unit in app.services:
                if not _UNIT.match(unit):
                    out.append(f"{where}: invalid service unit '{unit}'")
            if not app.description:
                out.append(f"{where}: no description (here or in data/packages.toml)")
            for pid in app.packages:
                if pid not in self.packages:
                    continue
                for distro in DISTROS:
                    r = self.packages.resolve(pid, distro)
                    if r.method == "unknown":
                        out.append(f"{where}: {pid} has no usable mapping on {distro} ({r.reason})")
                    elif r.method == "unavailable" and not r.reason:
                        out.append(f"{where}: {pid} is unavailable on {distro} without a reason")
        for group in (BASE, *PACKAGE_GROUPS):
            for pid in self.packages.group(group):
                if pid not in owner:
                    out.append(f"group {group}: package '{pid}' belongs to no app")
        for key in self.categories:
            if not self.in_category(key):
                out.append(f"category {key}: no apps")
        return out


def dedupe(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))


# ===================================================================== selection
@dataclass
class Selection:
    """Selected app ids + loose logical ids from ``packages.extra`` that are not apps."""

    apps: set[str] = field(default_factory=set)
    loose: list[str] = field(default_factory=list)
    legacy: list[str] = field(default_factory=list)  # former preset names in the profile: kept, ignored

    @classmethod
    def from_profile(cls, catalog: AppCatalog, groups: Sequence[str], extra: Sequence[str]) -> Selection:
        apps = set(catalog.preset(BASE))
        if RECOMMENDED in groups:
            apps.update(catalog.preset(RECOMMENDED))
        loose: list[str] = []
        for pid in dedupe(extra):
            if pid in catalog.apps:
                apps.add(pid)
            else:
                loose.append(pid)
        return cls(apps, loose, dedupe(g for g in groups if g in PACKAGE_GROUPS))

    def is_selected(self, app_id: str) -> bool:
        return app_id in self.apps

    def toggle(self, app: App) -> str:
        """Select / deselect one app; returns what happened (one line)."""
        if app.locked:
            self.apps.add(app.id)
            return f"{app.name} is part of base and always installed"
        if app.id in self.apps:
            self.apps.discard(app.id)
            return f"{app.name}: deselected"
        self.apps.add(app.id)
        return f"{app.name}: selected"

    def select(self, app: App, on: bool) -> None:
        if on or app.locked:
            self.apps.add(app.id)
        else:
            self.apps.discard(app.id)

    def state_of(self, ids: Iterable[str]) -> str:
        """"all" | "some" | "none" — how much of these apps is selected (the three-state box)."""
        ids = list(ids)
        picked = sum(1 for i in ids if i in self.apps)
        return "all" if ids and picked == len(ids) else "some" if picked else "none"

    def preset_state(self, catalog: AppCatalog, group: str = RECOMMENDED) -> str:
        """"all" | "some" | "none" — how much of the preset is selected."""
        return self.state_of(catalog.preset(group))

    def set_preset(self, catalog: AppCatalog, on: bool, group: str = RECOMMENDED) -> None:
        self.set_apps([catalog.apps[i] for i in catalog.preset(group)], on)

    def set_apps(self, apps: Iterable[App], on: bool) -> None:
        """Select / deselect these apps; base apps stay selected (D28)."""
        for app in apps:
            self.select(app, on)

    def toggle_apps(self, apps: Sequence[App]) -> bool:
        """The three-state box: all selected → deselect (base stays); otherwise select all. Returns the new state."""
        on = self.state_of(a.id for a in apps) != "all"
        self.set_apps(apps, on)
        return on

    def to_profile(self, catalog: AppCatalog) -> tuple[list[str], list[str]]:
        """(``packages.groups``, ``packages.extra``): base, recommended when fully selected, the former preset names
        the profile already had (never deleted) + the remaining single apps."""
        groups = [g for g in PRESETS if g == BASE or self.preset_state(catalog, g) == "all"]
        covered = {i for g in groups for i in catalog.preset(g)}
        singles = [a for a in catalog.apps if a in self.apps and a not in covered]
        return [*groups, *self.legacy], dedupe([*singles, *self.loose])

    def queue(self, catalog: AppCatalog) -> list[str]:
        """APP-018: the logical package ids to install, duplicates removed and sorted (v2.5 ``sort -u``)."""
        ids = [pid for a in catalog.apps.values() if a.id in self.apps for pid in a.packages]
        return sorted(set(ids) | set(self.loose))


# ===================================================================== custom list (APP-014, F08 / F20 pacs.txt)
@dataclass
class CustomList:
    path: Path | None = None
    ids: list[str] = field(default_factory=list)  # logical ids of data/packages.toml
    names: list[str] = field(default_factory=list)  # not in the table: only the exact repository name, never AUR
    drivers: list[str] = field(default_factory=list)  # graphics drivers: reported, never installed (D38, V28)
    notes: list[str] = field(default_factory=list)


def parse_custom_list(text: str, catalog: Catalog, *, source: str = "custom list") -> CustomList:
    """One logical id per line; ``#`` starts a comment (v2.5: ``sed 's/#.*//' | xargs``); blank lines are skipped.

    A logical id (or its ArCoN v2.5 name, e.g. ``localsend-bin``) goes through the mapping table. Anything else is
    kept as a literal name that the planner installs only when the distribution's repositories offer exactly that
    name — otherwise it is reported (SYS-040: never guessed, never sent to the AUR). A graphics driver is set apart:
    never installed, reported (V28).
    """
    out = CustomList()
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        tokens = line.split()
        if len(tokens) > 1:
            out.notes.append(f"{source} line {number}: one id per line, got '{line}' — skipped")
            continue
        token = tokens[0]
        if not _TOKEN.match(token):
            out.notes.append(f"{source} line {number}: '{token}' is not a package id — skipped")
            continue
        pkg = catalog.by_v25(token)
        if graphics_driver(token, catalog):
            out.drivers.append(token)
        elif pkg is not None:
            if pkg.id != token:
                out.notes.append(f"{source}: {token} is the v2.5 name of {pkg.id}")
            out.ids.append(pkg.id)
        else:
            out.names.append(token)
    out.ids, out.names, out.drivers = dedupe(out.ids), dedupe(out.names), dedupe(out.drivers)
    if out.names:
        out.notes.append(f"{source}: {', '.join(out.names)} not in data/packages.toml — installed only by that "
                         "exact name from the distribution repositories, otherwise reported")
    return out


def read_custom_list(setting: str, catalog: Catalog, *, base_dir: Path) -> CustomList:
    """``packages.custom_file`` ('' = none). A relative path is relative to the profile's folder."""
    if not setting:
        return CustomList()
    path = Path(setting).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    if not path.is_file():
        return CustomList(path, notes=[f"custom list {path} not found — skipped"])
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return CustomList(path, notes=[f"custom list {path} cannot be read ({exc}) — skipped"])
    out = parse_custom_list(text, catalog, source=f"custom list {path.name}")
    out.path = path
    if not out.ids and not out.names and not out.drivers:
        out.notes.append(f"custom list {path} is empty or holds only comments")
    return out
