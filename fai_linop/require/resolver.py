"""Configuration dependency resolver (D35, CFG-007…CFG-011, DSK-002, ARCHITECTURE §7).

Every dotfile declares what it needs in ``data/requirements.toml``. Per requirement and distro the resolver picks
the first path that works, in this order:

    native   -> a package from data/packages.toml (official repo, AUR, PPA / COPR) or the base system / desktop
    flatpak  -> Flathub, only where the requirement allows it (D22: apps, never fonts / themes)
    fallback -> fonts: the profile's [fonts] order through FAI_LinOP's fontconfig file (D34e — written by M5);
                others: the documented substitute behaviour
    unsupported -> reported with the reason

Nothing is downloaded from outside the package managers (owner 2026-11-29). A package id missing from
data/packages.toml is reported on every distro (never guessed). Resolution is pure data; ``SystemProbe`` adds the
read-only "already present" check through the CommandRunner (fc-list, PATH lookups, theme / extension folders).
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fai_linop.core.log import Note
from fai_linop.core.profile import Profile
from fai_linop.core.runner import CommandRunner
from fai_linop.package.mapping import DISTROS, Catalog, Resolution, column_for

REQUIREMENTS_TOML = Path(__file__).resolve().parent.parent / "data" / "requirements.toml"

KINDS = ("font", "gtk-theme", "icon-theme", "extension", "app", "path")
DESKTOPS = ("gnome", "hyprland", "none")
FONT_CHAINS = ("sans", "monospace")
PATHS = ("native", "flatpak", "fallback", "unsupported")
FIELDS = {"id", "dotfile", "ref", "desktop", "kind", "name", "package", "command", "provided_by", "flatpak", "only",
          "elsewhere", "fallback", "note"}


@dataclass(frozen=True)
class Requirement:
    id: str
    dotfile: str
    ref: str
    desktop: str
    kind: str
    name: str
    package: str = ""
    command: str = ""
    provided_by: str = ""
    flatpak: bool = False
    only: tuple[str, ...] = ()
    elsewhere: str = ""
    fallback: str = ""
    note: str = ""

    @property
    def label(self) -> str:
        return f"{self.kind} {self.name}"

    @property
    def dotfile_name(self) -> str:
        return self.dotfile.removeprefix("configs/")


@dataclass(frozen=True)
class Resolved:
    """How one requirement is satisfied on one distro. ``line`` is the summary line (D30, D35: never silent)."""

    requirement: Requirement
    distro: str
    path: str  # native | flatpak | fallback | unsupported
    detail: str  # e.g. "package adwaita-fonts", "Flatpak com.google.Chrome", "fontconfig: JetBrains Mono → …"
    package: Resolution | None = None  # the package-table resolution behind native / flatpak
    missing_mapping: str = ""  # the reason when the package id is not in data/packages.toml
    reasons: tuple[str, ...] = ()  # why earlier paths did not apply
    present: bool | None = None  # SystemProbe: already on this machine (None = not probed)

    @property
    def line(self) -> str:
        req = self.requirement
        status = {"native": "native", "flatpak": "Flatpak", "fallback": "fallback", "unsupported": "unsupported"}
        head = f"{req.dotfile_name} · {req.label}: "
        if self.present:
            head += "already present"
            return head + (f" ({self.detail})" if self.path in ("native", "flatpak") else "")
        text = f"{head}{status[self.path]} — {self.detail}"
        extra = [*self.reasons]
        if req.note and self.path != "native":
            extra.append(req.note)
        return text + (f" [{'; '.join(extra)}]" if extra else "")

    @property
    def short(self) -> str:
        """The default console form of ``line`` (v4.1.1 406): one meaningful sentence, the reason in a few words,
        no source head, no codes. ``note`` carries both: ``line`` for -v / the log file, this for the console."""
        req = self.requirement
        name = f"{req.kind} {req.name.split('@')[0]}"  # clipboard-indicator@tudmotu.com -> clipboard-indicator
        if self.present:
            return f"{name}: already present"
        if self.path == "native":
            return f"{name}: {self.detail.split(' (')[0]}"
        if self.path == "flatpak":
            return f"{name}: {self.detail}"
        if self.path == "fallback":
            if req.kind == "font":  # "fontconfig monospace: JetBrains Mono → DejaVu Sans Mono (…)"
                first = self.detail.split(" (")[0].partition(": ")[2].split(" → ")[0]
                return f"{name}: not packaged here, fallback {first}"
            return f"{name}: fallback {self.detail.split(':')[0].split(' (')[0]}"
        if req.kind == "extension":
            return f"{name}: no package here — get it from extensions.gnome.org"
        return f"{name}: no package on this distribution"

    @property
    def note(self) -> Note:
        """The plan note of this row: the full ``line`` with its ``short`` console form."""
        return Note(self.line, self.short)


@dataclass
class RequirementTable:
    requirements: list[Requirement] = field(default_factory=list)
    unmapped: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path = REQUIREMENTS_TOML) -> RequirementTable:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
        reqs = [_requirement(body) for body in data.get("requirement", [])]
        return cls(reqs, dict(data.get("meta", {}).get("unmapped", {})))

    def __iter__(self):
        return iter(self.requirements)

    def __len__(self) -> int:
        return len(self.requirements)

    def get(self, rid: str) -> Requirement:
        return next(r for r in self.requirements if r.id == rid)

    def for_dotfiles(self, dotfiles: Iterable[str]) -> list[Requirement]:
        wanted = set(dotfiles)
        return [r for r in self.requirements if r.dotfile in wanted]

    def problems(self, catalog: Catalog) -> list[str]:
        """Malformed rows; an empty list = the table is consistent (gate test)."""
        out: list[str] = []
        seen: set[str] = set()
        raw_ids = [r.id for r in self.requirements]
        for req in self.requirements:
            where = req.id or "<no id>"
            if req.id in seen:
                out.append(f"{where}: duplicate id")
            seen.add(req.id)
            if req.kind not in KINDS:
                out.append(f"{where}: kind '{req.kind}' (expected one of {', '.join(KINDS)})")
            if req.desktop not in DESKTOPS:
                out.append(f"{where}: desktop '{req.desktop}' (expected one of {', '.join(DESKTOPS)})")
            if not (req.dotfile.startswith("configs/") or req.dotfile.startswith("generated:")):
                out.append(f"{where}: dotfile must be configs/… or generated:…")
            if req.package and req.package not in catalog and req.package not in self.unmapped:
                out.append(f"{where}: package '{req.package}' is neither in data/packages.toml nor in [meta.unmapped]")
            if req.package and req.provided_by:
                out.append(f"{where}: package and provided_by exclude each other")
            if req.kind == "font" and req.fallback not in FONT_CHAINS:
                out.append(f"{where}: a font falls back to a [fonts] chain ({', '.join(FONT_CHAINS)})")
            if req.flatpak and req.kind != "app":
                out.append(f"{where}: Flatpak only makes sense for apps (D22)")
            if req.kind == "app" and not req.command:
                out.append(f"{where}: an app needs the command that proves it is present")
            for distro in req.only:
                if distro not in DISTROS:
                    out.append(f"{where}: only: unknown distro '{distro}'")
            if req.only and not req.elsewhere:
                out.append(f"{where}: 'only' needs the 'elsewhere' reason")
        for pid in self.unmapped:
            if pid in catalog:
                out.append(f"[meta.unmapped] {pid}: is in data/packages.toml now — remove it from unmapped")
        if len(raw_ids) != len(set(raw_ids)):
            out.append("ids are not unique")
        return out


def _requirement(body: Mapping[str, Any]) -> Requirement:
    extra = set(body) - FIELDS
    if extra:
        raise ValueError(f"requirement {body.get('id', '?')}: unknown keys {sorted(extra)}")
    values = dict(body)
    values["only"] = tuple(values.get("only", ()))
    return Requirement(**values)


class Resolver:
    """Resolves requirements for one distro column (``arch`` / ``debian`` / ``ubuntu`` / ``fedora``)."""

    def __init__(
        self,
        distro: str,
        *,
        catalog: Catalog | None = None,
        table: RequirementTable | None = None,
        fonts: Mapping[str, Sequence[str]] | None = None,
        version: str | None = None,
        flatpak_fallback: bool = True,
        probe: Callable[[Requirement], bool] | None = None,
    ) -> None:
        if distro not in DISTROS:
            raise ValueError(f"unknown distro column '{distro}' (expected one of {', '.join(DISTROS)})")
        self.distro = distro
        self.catalog = catalog or Catalog.load()
        self.table = table or RequirementTable.load()
        self.fonts = {k: list(v) for k, v in (fonts or {}).items()}
        self.version = version
        self.flatpak_fallback = flatpak_fallback
        self.probe = probe

    @classmethod
    def for_family(cls, family: str, distro_id: str | None = None, **kw: Any) -> Resolver:
        """M2 family (+ id) -> mapping column (M3 ``column_for``)."""
        return cls(column_for(family, distro_id), **kw)

    def resolve_all(self, requirements: Iterable[Requirement] | None = None) -> list[Resolved]:
        reqs = self.table.requirements if requirements is None else list(requirements)
        return [self.resolve(r) for r in reqs]

    def resolve(self, req: Requirement) -> Resolved:
        resolved = self._resolve(req)
        if self.probe is None:
            return resolved
        try:
            present = bool(self.probe(req))
        except OSError:
            present = False
        return Resolved(resolved.requirement, resolved.distro, resolved.path, resolved.detail, resolved.package,
                        resolved.missing_mapping, resolved.reasons, present)

    # ---------------------------------------------------------------- order
    def _resolve(self, req: Requirement) -> Resolved:
        reasons: list[str] = []
        if req.only and self.distro not in req.only:
            return Resolved(req, self.distro, "unsupported", req.elsewhere)
        if req.provided_by:
            return Resolved(req, self.distro, "native", f"provided by {req.provided_by}")
        missing = ""
        pkg: Resolution | None = None
        if req.package:
            if req.package not in self.catalog:
                missing = self.table.unmapped.get(req.package, "")
                missing = f"no mapping: '{req.package}' is not in data/packages.toml ({missing or 'reported, never guessed'})"
                reasons.append(missing)
            else:
                pkg = self.catalog.resolve(req.package, self.distro, self.version)
                native = self._native(pkg)
                if native:
                    return Resolved(req, self.distro, "native", native, pkg)
                flatpak_id = pkg.name if pkg.method == "flatpak" else pkg.fallback
                if flatpak_id and req.flatpak and self.flatpak_fallback:
                    return Resolved(req, self.distro, "flatpak", f"Flatpak {flatpak_id}", pkg)
                reasons.append(self._why_not(pkg, req))
        fallback = self._fallback(req)
        if fallback:
            return Resolved(req, self.distro, "fallback", fallback, pkg, missing, tuple(reasons))
        detail = "; ".join(reasons) or "nothing installs or replaces it"
        return Resolved(req, self.distro, "unsupported", detail, pkg, missing)

    @staticmethod
    def _native(pkg: Resolution) -> str:
        if pkg.method == "repo":
            return f"package {pkg.name}" + (f" (needs the {pkg.repo} repository, asked separately)" if pkg.repo else "")
        if pkg.method == "aur":
            return f"AUR {pkg.name} (PKGBUILD review)"
        if pkg.method in ("ppa", "copr"):
            return f"{pkg.label}: {pkg.name} (third-party repository, asked separately)"
        return ""

    def _why_not(self, pkg: Resolution, req: Requirement) -> str:
        if pkg.method == "flatpak" and not req.flatpak:
            return f"{pkg.id}: Flatpak only, not used for this {req.kind}"
        if pkg.method == "flatpak" or (pkg.fallback and req.flatpak and not self.flatpak_fallback):
            return f"{pkg.id}: Flatpak fallback is off in the profile (packages.flatpak_fallback)"
        return f"{pkg.id}: {pkg.reason or 'not packaged'}"

    def _fallback(self, req: Requirement) -> str:
        if req.kind == "font":
            chain = [f for f in self.fonts.get(req.fallback, []) if f != req.name]
            if not chain:
                return ""
            return (f"fontconfig {req.fallback}: {' → '.join(chain)} "
                    "(requested font first when installed; D34e file written by the font manager, M5)")
        return req.fallback


def dotfiles_for_profile(profile: Profile) -> list[str]:
    """The dotfiles (requirements.toml ``dotfile`` values) the profile's choices bring along."""
    desktop = profile.setting("desktop", "primary")
    emulator = profile.setting("terminal", "emulator")
    out: list[str] = []
    if desktop == "gnome" or profile.module_enabled("desktop.gnome"):
        out.append("configs/gno.conf")
    if emulator == "terminator" or profile.module_enabled("terminal.terminator"):
        out.append("configs/terminator/config")
    if desktop == "hyprland" or profile.module_enabled("desktop.hyprland"):
        out += ["configs/hypr/hyprland.conf", "configs/hypr/hyprlock.conf", "configs/hypr/hypridle.conf"]
    if emulator == "kitty" or profile.module_enabled("terminal.kitty"):
        out.append("generated:kitty.conf")
    if profile.setting("shell", "name") == "zsh" and profile.setting("shell", "ohmyzsh"):
        out.append("generated:zsh theme (agnoster / powerlevel10k)")
    return out


def summary(resolved: Iterable[Resolved]) -> dict[str, int]:
    """Count per path (and "present"): the one-line total of a report."""
    counts = {p: 0 for p in PATHS}
    counts["present"] = 0
    for r in resolved:
        counts["present" if r.present else r.path] += 1
    return counts


# ===================================================================== read-only presence probe
class SystemProbe:
    """"Already present?" for each kind, read-only: fc-list (``mutating=False``), PATH lookups, folders."""

    def __init__(self, runner: CommandRunner, *, home: Path, root: Path = Path("/")) -> None:
        self.runner = runner
        self.home = home
        self.root = root
        self._families: set[str] | None = None

    def __call__(self, req: Requirement) -> bool:
        if req.kind == "font":
            return req.name.casefold() in self.font_families()
        if req.kind == "app":
            return self.runner.which(req.command) is not None
        if req.kind == "path":
            return self._expand(req.name).exists()
        if req.kind == "gtk-theme":
            return any(p.is_dir() for p in self._dirs("themes", req.name))
        if req.kind == "icon-theme":
            return any(p.is_dir() for p in self._dirs("icons", req.name))
        if req.kind == "extension":
            return any(p.is_dir() for p in self._dirs("gnome-shell/extensions", req.name))
        return False

    def font_families(self) -> set[str]:
        if self._families is None:
            families: set[str] = set()
            if self.runner.which("fc-list"):
                res = self.runner.run(["fc-list", ":", "family"], mutating=False)
                if res.ok:
                    for line in res.stdout.splitlines():
                        families.update(f.strip().casefold() for f in line.split(",") if f.strip())
            self._families = families
        return self._families

    def _expand(self, name: str) -> Path:
        if name.startswith("~/"):
            return self.home / name[2:]
        if name.startswith("/"):
            return self.root / name.lstrip("/")
        return self.home / name  # relative paths in hyprlock.conf are relative to the user's home

    def _dirs(self, sub: str, name: str) -> list[Path]:
        data_home = self.home / ".local" / "share"
        out = [self.root / "usr" / "share" / sub / name, data_home / sub / name]
        if sub in ("themes", "icons"):
            out.append(self.home / f".{sub}" / name)
        return out


def home_of(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("HOME") or Path.home())
