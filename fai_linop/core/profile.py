"""FAI_LinOP's own profile (D9, D21, SYS-023): read with ``tomllib``, rewritten with ``tomlkit``.

``tomlkit`` keeps comments, ordering and formatting when the staged flow saves answers into a hand-edited
profile. Only FAI_LinOP's settings live here; dotfiles stay in their native formats (D8).
``SCHEMA`` (M4, CFG-006) is the closed list of sections and keys; ``data/profile.template.toml`` documents every
one of them. ``validate()`` reports unknown keys, wrong types and invalid values with the key path and what
was expected; every key is optional (missing = schema default, see ``setting()``).
"""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomlkit
from tomlkit.items import Table
from tomlkit.toml_document import TOMLDocument

from fai_linop.core.errors import ProfileError
from fai_linop.core.state import private_dir

MODULES = "modules"


class Profile:
    def __init__(self, path: Path, text: str = "") -> None:
        self.path = path
        try:
            self.data: dict[str, Any] = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ProfileError(f"{path}: invalid TOML: {exc}") from None
        self._doc: TOMLDocument = tomlkit.parse(text)
        self.dirty = False
        # K-3: the theme decides Oh-My-Zsh. An older profile's ohmyzsh = false reads as theme none, a hand-written
        # theme none as ohmyzsh = false; read view only, the file keeps both keys as they are.
        if self.get("shell", "ohmyzsh") is False:
            self.data["shell"]["zsh_theme"] = ZSH_NO_OMZ
        elif self.get("shell", "zsh_theme") == ZSH_NO_OMZ:
            self.data["shell"]["ohmyzsh"] = False

    # --------------------------------------------------------------- load
    @classmethod
    def load(cls, path: Path) -> Profile:
        """Load ``path``; a missing file is an empty profile (created on the first save)."""
        try:
            text = path.read_text(encoding="utf-8") if path.exists() else ""
        except UnicodeDecodeError as exc:
            raise ProfileError(f"{path}: not UTF-8 text ({exc.reason}); fix or remove the file") from exc
        return cls(path, text)

    @property
    def exists(self) -> bool:
        return self.path.exists()

    # ------------------------------------------------------------- access
    def section(self, name: str) -> dict[str, Any]:
        value = self.data.get(name, {})
        return value if isinstance(value, dict) else {}

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.section(section).get(key, default)

    def module_enabled(self, module_id: str, default: bool = False) -> bool:
        return bool(self.get(MODULES, module_id, default))

    def set(self, section: str, key: str, value: Any) -> None:
        """Set ``[section] key = value`` in both views; comments elsewhere stay untouched."""
        if self.get(section, key, _MISSING) == value:
            return
        table = self._doc.get(section)
        if table is None:
            table = tomlkit.table()
            self._doc.add(section, table)
        elif not isinstance(table, (Table, dict)):
            raise ProfileError(f"{self.path}: '{section}' is not a table")
        table[key] = value
        self.data.setdefault(section, {})[key] = value
        self.dirty = True
        if section == "shell" and key == "zsh_theme":
            # Oh-My-Zsh follows the theme (K-3); both keys are written so an older reader still sees ohmyzsh
            self.set("shell", "ohmyzsh", value != ZSH_NO_OMZ)
        elif section == "shell" and key == "ohmyzsh" and value is False:
            self.data["shell"]["zsh_theme"] = ZSH_NO_OMZ  # read view only, as at load

    def update(self, section: str, values: dict[str, Any]) -> None:
        for key, value in values.items():
            self.set(section, key, value)

    # --------------------------------------------------------------- save
    def dumps(self) -> str:
        return tomlkit.dumps(self._doc)

    def save(self, *, dry_run: bool = False) -> bool:
        """Write atomically when something changed; never in dry run. Returns True when written."""
        if dry_run or not self.dirty:
            return False
        private_dir(self.path.parent, narrow=False)  # a folder the user chose keeps its mode (Paths.secure)
        tmp = self.path.with_name(f".{self.path.name}.tmp")
        tmp.write_text(self.dumps(), encoding="utf-8")
        if self.path.exists():
            os.chmod(tmp, self.path.stat().st_mode & 0o777)
        os.replace(tmp, self.path)
        self.dirty = False
        return True

    def setting(self, section: str, key: str) -> Any:
        """``[section] key`` or, when the profile leaves it out, the schema default (M4, CFG-006)."""
        value = self.get(section, key, _MISSING)
        if value is not _MISSING:
            return value
        spec = SCHEMA.get(section, {}).get(key)
        if spec is None:
            raise KeyError(f"{section}.{key} is not a profile setting")
        return spec.default_value()

    # ----------------------------------------------------------- validate
    def validate(
        self,
        *,
        known_modules: Iterable[str] = (),
        known_packages: Collection[str] | None = None,
    ) -> list[str]:
        """Every schema problem as ``"<path>: <what is wrong> (expected …)"``; an empty list = valid.

        ``known_modules`` adds the ids of the registered modules to ``PLANNED_MODULES`` (the staged flow saves
        ``[modules] <id>`` for every registered module). ``known_packages`` (logical ids of data/packages.toml)
        enables the package-id checks; ``core`` does not import ``package`` (dependency direction).
        """
        return validate_profile(self.data, known_modules=known_modules, known_packages=known_packages)


_MISSING = object()

# D38 g: third-party sources the user allowed once ([apps.install] approved_repos); Flathub's yes is shared by
# every module (PackageManager reads it through ``approved_repos``).
APPROVED_SECTION = "apps.install"
APPROVED_KEY = "approved_repos"
DECLINED_FACT = "declined_repos"  # ctx.facts: a set shared by the screens and the flow; this run only, never saved (V16)


def approved_repos(profile: Profile) -> list[str]:
    value = profile.get(APPROVED_SECTION, APPROVED_KEY, [])
    return [str(v) for v in value] if isinstance(value, list) else []


# =================================================================== schema (M4, CFG-006, D9)
#
# Separation (brief phase 4): the profile holds PERSONAL PREFERENCES only. Distribution-specific names live in
# data/packages.toml (M3), desktop-specific application in desktop/* adapters (M6a/M6b), hardware facts come from
# detect/* (M2). The only hardware-related values here are the owner's monitor LAYOUT keyed by EDID identity
# (vendor / product / serial, D13) — never a connector name, never a mode (the mode is detected, D13).
# data/profile.template.toml documents every key below; tests/unit/test_profile_schema.py keeps both in sync.

# Application groups a profile can select: "base" is always installed, "recommended" = the starred apps
# (owner 2026-12-11: one preset instead of the six D28 presets).
APP_GROUPS = ("base", "recommended")
# The six former D28 presets: an older profile naming them loads without error or warning, the names stay in the
# file and are ignored (owner 2026-12-11, the D38 e pattern). In data/packages.toml they remain package groups.
LEGACY_APP_GROUPS = ("essentials", "media", "cyber", "remote", "privacy", "power")

# Module ids a profile may name (ARCHITECTURE §2 tree). A module's code arrives with its milestone; the ids of
# registered modules are always accepted too (``known_modules``), so a typo is reported, a real module never.
# Deferred modules (D38 e: desktop.hyprland, display.monitors, security.firewall / hardening / ssh / hardened /
# scan, gaming.setup / drivers) stay listed: an older profile with their keys loads without error, the keys are
# read and ignored, and a rewrite keeps them (never deleted).
PLANNED_MODULES = (
    "system.base",
    "hardware.drivers",
    "apps.install",
    "desktop.gnome", "desktop.hyprland", "desktop.kde", "desktop.xfce",
    "display.monitors",
    "terminal.terminator", "terminal.kitty", "terminal.alacritty", "terminal.gnome_terminal",
    "terminal.zsh", "terminal.fish", "terminal.bash", "terminal.starship",
    "fonts.manager",
    "security.tools", "security.scan", "security.firewall", "security.hardening", "security.ssh",
    "security.hardened", "security.blackarch",
    "gaming.setup", "gaming.drivers",
    "optimize.steps", "optimize.cleanup", "optimize.snapshot",
    "debloat.review", "debloat.gnome",
)

# M5 choices (terminal/*.py ask with these same tuples)
KITTY_THEMES = ("none", "dracula", "nord", "gruvbox_dark", "tokyo_night", "cyberpunk")
ALACRITTY_THEMES = ("none", "dracula", "nord", "gruvbox_dark", "tokyo_night", "omni")
# One question (K-3, v4.4.0): every theme but none comes with Oh-My-Zsh; none = plain Zsh, no Oh-My-Zsh.
ZSH_NO_OMZ = "none"
ZSH_THEMES = ("agnoster", "robbyrussell", "bira", "powerlevel10k", ZSH_NO_OMZ)
ZSH_PLUGINS = ("git", "zsh-autosuggestions", "zsh-syntax-highlighting")  # v2.5 set (TRM-013)
STARSHIP_PRESETS = ("none", "pastel", "tokyo-night", "pure-preset", "gruvbox-rainbow")

# Example shown in brackets next to each option of a numbered choice (ui ConsoleUI.ask, v2.5 "agnoster (Powerline)")
ZSH_THEME_HINTS = {
    "agnoster": "Powerline:  user@host ▶ ~/dir ▶ main ▶",
    "robbyrussell": "simple:  ➜  dir git:(main)",
    "bira": "two lines:  ╭─user@host ~/dir ‹main›  ╰─$",
    "powerlevel10k": "ready config, Nerd font for icons",
    ZSH_NO_OMZ: "plain Zsh, no Oh-My-Zsh",
}
_TERMINAL_THEME_HINTS = {
    "none": "the terminal's own default colours",
    "dracula": "dark, purple / pink accents",
    "nord": "cool blue-grey",
    "gruvbox_dark": "warm retro brown / orange",
    "tokyo_night": "dark navy with neon blue",
    "cyberpunk": "black with neon pink / cyan",
    "omni": "dark purple with pink",
}
KITTY_THEME_HINTS = {k: v for k, v in _TERMINAL_THEME_HINTS.items() if k in KITTY_THEMES}
ALACRITTY_THEME_HINTS = {k: v for k, v in _TERMINAL_THEME_HINTS.items() if k in ALACRITTY_THEMES}
STARSHIP_PRESET_HINTS = {
    "none": "Starship's own default prompt",
    "pastel": "pastel Powerline blocks:  user  ~/dir  main",
    "tokyo-night": "dark navy Powerline blocks",
    "pure-preset": "minimal:  ~/dir main  ❯",
    "gruvbox-rainbow": "warm, colourful Powerline blocks",
}
THEME_MODE_HINTS = {
    "dark": "dark windows, e.g. adw-gtk3-dark",
    "light": "light windows, e.g. adw-gtk3",
    "keep": "leave the colour mode as it is",
}
TIE_BREAK_HINTS = {
    "resolution": "e.g. 3840x2160 at 60 Hz",
    "refresh": "e.g. 2560x1440 at 144 Hz",
}

GNOME_PICTURE_OPTIONS = ("none", "wallpaper", "centered", "scaled", "stretched", "zoom", "spanned")
DEFAULT_WALLPAPER_REPO = "https://github.com/MrFedai/wallp"  # D25 (owner decision 2026-11-27)
_PNP = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class Field:
    """One profile key: its type, allowed values and default (the template documents the same default)."""

    kind: str  # bool | str | int | number | list | table-array
    default: Any = None
    choices: tuple[Any, ...] = ()  # allowed values (for "list": allowed items)
    required: bool = False  # only inside table-array entries; top-level keys are all optional
    package_id: bool = False  # value(s) must be logical ids of data/packages.toml
    entry: Mapping[str, Field] | None = None  # table-array: the fields of one entry
    doc: str = ""

    def default_value(self) -> Any:
        return list(self.default) if isinstance(self.default, (list, tuple)) else self.default


def _choice(choices: tuple[str, ...], default: str, doc: str = "") -> Field:
    return Field("str", default, choices, doc=doc)


MONITOR_ENTRY: dict[str, Field] = {
    "vendor": Field("str", required=True, doc="EDID manufacturer PNP id, e.g. 'SAM' (D13 identity)"),
    "product": Field("int", required=True, doc="EDID product code, e.g. 0x0BCA (D13 identity)"),
    "serial": Field("str", "", doc="EDID serial ('' when the monitor reports none) (D13 identity)"),
    "name": Field("str", "", doc="label shown in reports only"),
    "x": Field("int", 0, doc="position in the layout (logical pixels)"),
    "y": Field("int", 0),
    "scale": Field("number", 1.0),
    "primary": Field("bool", False),
    "transform": Field("int", 0, tuple(range(8)), doc="0 normal, 1 90°, 2 180°, 3 270°, 4-7 flipped"),
    "enabled": Field("bool", True),
}

BINDING_ENTRY: dict[str, Field] = {
    "id": Field("str", required=True, doc="portable action id, e.g. 'launch-terminal'"),
    "keys": Field("str", required=True, doc="portable key chord, e.g. 'Alt+Return'"),
    "command": Field("str", "", doc="command for launcher bindings"),
    "description": Field("str", ""),
}

SCHEMA: dict[str, dict[str, Field]] = {
    "profile": {
        "name": Field("str", ""),
        "description": Field("str", ""),
    },
    "packages": {
        "groups": Field("list", ["base"], APP_GROUPS + LEGACY_APP_GROUPS,
                        doc="base is always installed; recommended = the starred apps; older names are ignored"),
        "extra": Field("list", [], package_id=True, doc="more logical ids from data/packages.toml"),
        "custom_file": Field("str", "", doc="optional text file with one logical id per line"),
        "flatpak_fallback": Field("bool", True, doc="D22: a package missing from the distro repos -> Flathub"),
        "aur_helper": _choice(("yay", "paru"), "yay"),
    },
    "apps": {
        "browser": Field("str", "", package_id=True),
        "file_manager": Field("str", "", package_id=True),
        "editor": Field("str", "", package_id=True),
    },
    "terminal": {
        "emulator": _choice(("terminator", "kitty", "alacritty", "gnome-terminal", "none"), "terminator"),
        # M5 (TRM-008 / TRM-009): themes come only from a pinned commit (data/requirements.toml [source])
        "kitty_theme": _choice(KITTY_THEMES, "none"),
        "alacritty_theme": _choice(ALACRITTY_THEMES, "none"),
    },
    "shell": {
        "name": _choice(("zsh", "fish", "bash"), "bash"),
        "set_default": Field("bool", True, doc="make it the login shell (chsh)"),
        "ohmyzsh": Field("bool", True, doc="follows zsh_theme (none = false); pinned git clone, never curl | sh"),
        "zsh_theme": _choice(ZSH_THEMES, "agnoster", "none = plain Zsh without Oh-My-Zsh (K-3)"),
        "zsh_plugins": Field("list", list(ZSH_PLUGINS), doc="Oh-My-Zsh plugins; one whose command is missing is skipped"),
        "starship": Field("bool", False, doc="start Starship from ~/.bashrc / config.fish"),
        "starship_preset": _choice(STARSHIP_PRESETS, "none"),
        "starship_copr": Field("bool", False, doc="Fedora only: allow the third-party COPR atim/starship"),
    },
    "theme": {
        "mode": _choice(("dark", "light"), "dark", "dark mode; GNOME / Hyprland keep their native files (D8)"),
    },
    "fonts": {
        "sans": Field("list", ["Noto Sans", "DejaVu Sans"], doc="fallback order when a requested sans font is missing"),
        "monospace": Field("list", ["JetBrains Mono", "Noto Sans Mono", "DejaVu Sans Mono"],
                           doc="fallback order when a requested monospace font is missing (D34e)"),
    },
    "desktop": {
        "primary": _choice(("gnome", "hyprland", "kde", "xfce", "none"), "gnome"),
    },
    "display": {
        "tie_break": _choice(("resolution", "refresh"), "resolution",
                             "D13: when max resolution and max refresh cannot coexist"),
        "monitors": Field("table-array", [], entry=MONITOR_ENTRY, doc="layout by EDID identity (D13)"),
    },
    "shortcuts": {
        "apply": Field("bool", True),
        "binding": Field("table-array", [], entry=BINDING_ENTRY, doc="portable model (D34f)"),
    },
    "wallpaper": {
        "mode": _choice(("none", "file"), "none", "none = solid black (D18 default)"),
        "file": Field("str", "", doc="image path when mode = 'file'"),
        "options": _choice(GNOME_PICTURE_OPTIONS, "zoom", "GNOME picture-options when mode = 'file'"),
        "repo": Field("str", DEFAULT_WALLPAPER_REPO, doc="optional private repo (D25)"),
    },
    "security": {
        "items": Field("list", [], ("tools", "scans", "sysctl", "firewall", "ssh", "opensnitch", "usbguard",
                                    "firejail"), doc="D23: everything opt-in"),
    },
    "gaming": {
        "items": Field("list", [], ("steam", "lutris", "heroic", "wine", "gamemode", "mangohud")),
    },
    "cleanup": {
        "orphans": Field("bool", True, doc="read and ignored (D38 f): orphans are not removed"),
        "cache": _choice(("trim", "keep"), "trim", "trim keeps the last versions (never pacman -Scc)"),
    },
}

# Keys an old profile may still hold: accepted, never used, never deleted, and not in the template.
IGNORED_KEYS = frozenset({("cleanup", "orphans")})

_KIND_TEXT = {"bool": "true or false", "str": "a string", "int": "an integer", "number": "a number",
              "list": "a list of strings", "table-array": "an array of tables ([[...]])"}


def _type_name(value: Any) -> str:
    return {bool: "boolean", str: "string", int: "integer", float: "float", list: "list",
            dict: "table"}.get(type(value), type(value).__name__)


def _check_value(path: str, spec: Field, value: Any, known_packages: Collection[str] | None) -> list[str]:
    kind = spec.kind
    ok = {
        "bool": isinstance(value, bool),
        "str": isinstance(value, str),
        "int": isinstance(value, int) and not isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "list": isinstance(value, list) and all(isinstance(v, str) for v in value),
        "table-array": isinstance(value, list) and all(isinstance(v, dict) for v in value),
    }[kind]
    if not ok:
        return [f"{path}: expected {_KIND_TEXT[kind]}, got {_type_name(value)} {value!r}"]
    problems: list[str] = []
    if kind == "table-array":
        assert spec.entry is not None
        for i, entry in enumerate(value):
            problems += _check_table(f"{path}[{i}]", spec.entry, entry, known_packages)
        return problems
    items = value if kind == "list" else [value]
    for i, item in enumerate(items):
        where = f"{path}[{i}]" if kind == "list" else path
        if spec.choices and item not in spec.choices:
            allowed = ", ".join(repr(c) for c in spec.choices)
            problems.append(f"{where}: invalid value {item!r} (expected one of {allowed})")
        if spec.package_id and known_packages is not None and item and item not in known_packages:
            problems.append(f"{where}: unknown package id {item!r} (expected a logical id of data/packages.toml)")
    return problems


def _check_table(path: str, fields: Mapping[str, Field], table: Mapping[str, Any],
                 known_packages: Collection[str] | None) -> list[str]:
    problems: list[str] = []
    for key, value in table.items():
        spec = fields.get(key)
        if spec is None:
            problems.append(f"{path}.{key}: unknown key (expected one of: {', '.join(fields)})")
            continue
        problems += _check_value(f"{path}.{key}", spec, value, known_packages)
    for key, spec in fields.items():
        if spec.required and key not in table:
            problems.append(f"{path}.{key}: missing required key ({_KIND_TEXT[spec.kind]})")
    return problems


def _semantic_checks(data: Mapping[str, Any]) -> list[str]:
    """Rules that span several keys."""
    problems: list[str] = []
    monitors = data.get("display", {}).get("monitors", [])
    if isinstance(monitors, list):
        seen: set[tuple[Any, ...]] = set()
        primaries = 0
        for i, mon in enumerate(m for m in monitors if isinstance(m, dict)):
            vendor = mon.get("vendor")
            if isinstance(vendor, str) and not _PNP.match(vendor):
                problems.append(f"display.monitors[{i}].vendor: invalid value {vendor!r} "
                                "(expected a 3-letter EDID PNP id such as 'SAM')")
            ident = (mon.get("vendor"), mon.get("product"), mon.get("serial", ""))
            if ident in seen:
                problems.append(f"display.monitors[{i}]: the same monitor identity is listed twice")
            seen.add(ident)
            scale = mon.get("scale", 1.0)
            if isinstance(scale, (int, float)) and not isinstance(scale, bool) and not 0.25 <= scale <= 4:
                problems.append(f"display.monitors[{i}].scale: invalid value {scale!r} (expected 0.25 … 4)")
            primaries += bool(mon.get("primary", False))
        if primaries > 1:
            problems.append("display.monitors: more than one primary monitor (expected at most one)")
    wallpaper = data.get("wallpaper", {})
    if isinstance(wallpaper, dict) and wallpaper.get("mode") == "file" and not wallpaper.get("file"):
        problems.append("wallpaper.file: missing (expected an image path when wallpaper.mode = 'file')")
    groups = data.get("packages", {}).get("groups")
    if isinstance(groups, list) and len(set(groups)) != len(groups):
        problems.append("packages.groups: a group is listed twice")
    return problems


def validate_profile(
    data: Mapping[str, Any],
    *,
    known_modules: Iterable[str] = (),
    known_packages: Collection[str] | None = None,
) -> list[str]:
    modules = set(PLANNED_MODULES) | set(known_modules)
    problems: list[str] = []
    for key, value in data.items():
        if not isinstance(value, dict):
            problems.append(f"top-level key '{key}' must be a table")
            continue
        if key == MODULES:
            for module_id, enabled in value.items():
                if not isinstance(enabled, bool):
                    problems.append(f"[modules] {module_id} must be true or false")
                if module_id not in modules:
                    problems.append(f"modules.{module_id}: unknown module id "
                                    "(expected a module id listed in data/profile.template.toml)")
        elif key in SCHEMA:
            problems += _check_table(key, SCHEMA[key], value, known_packages)
        elif key not in modules:  # [<module id>] tables hold a module's saved answers (SYS-016)
            sections = ", ".join([MODULES, *SCHEMA])
            problems.append(f"{key}: unknown section (expected one of: {sections}, or a module id)")
    return problems + _semantic_checks(data)
