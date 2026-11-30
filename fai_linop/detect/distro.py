"""Distribution detection (SYS-006, SYS-007) and package-manager presence.

``/etc/os-release`` (fallback ``/usr/lib/os-release``) is PARSED as data, never sourced (v2.5 sourced it).
The family comes from ``ID`` and the ``ID_LIKE`` chain, never from the pretty name: EndeavourOS
(``ID_LIKE=arch``), Mint (``ID_LIKE="ubuntu debian"``) or Pop!_OS land in their family without a list of
names. Support tiers (D4, D31, D34j):

- supported:    Arch (rolling), Debian 13, Ubuntu 24.04 / 26.04, current Fedora
- experimental: a derivative found through ``ID_LIKE``, or a supported distribution at another version
- unknown:      no family can be derived (unknown Linux) -> compatibility report, never a crash

Non-Linux systems never get here: ``core.preflight.ensure_linux`` stops them first ("Linux only", D31).
``family`` is the string the package layer (M3) selects its provider with: "arch" | "debian" | "fedora".
"""

from __future__ import annotations

import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fai_linop.core.runner import CommandRunner
from fai_linop.detect import ROOT, read_text, under

Family = Literal["arch", "debian", "fedora"]
Tier = Literal["supported", "experimental", "unknown"]

OS_RELEASE_PATHS = ("/etc/os-release", "/usr/lib/os-release")

# UBUNTU_CODENAME -> Ubuntu release, for derivatives (their VERSION_ID is their own number)
UBUNTU_RELEASES: Mapping[str, str] = {"jammy": "22.04", "noble": "24.04", "oracular": "24.10", "plucky": "25.04",
                                      "questing": "25.10", "resolute": "26.04"}
# ID / ID_LIKE token -> family. Ubuntu shares the Debian-family provider (D4).
FAMILY_OF: Mapping[str, Family] = {"arch": "arch", "debian": "debian", "ubuntu": "debian", "fedora": "fedora"}

# Supported releases (D34j). None = any version (rolling); a tuple = exact VERSION_ID values;
# an int = minimum major version (Fedora: the current releases).
FEDORA_MIN = 43
SUPPORTED: Mapping[str, tuple[str, ...] | int | None] = {
    "arch": None,
    "debian": ("13",),
    "ubuntu": ("24.04", "26.04"),
    "fedora": FEDORA_MIN,
}

# Native package manager per family: (display name, executable checked on PATH).
PACKAGE_MANAGERS: Mapping[Family, tuple[str, str]] = {
    "arch": ("pacman", "pacman"),
    "debian": ("apt", "apt-get"),
    "fedora": ("dnf", "dnf"),
}


@dataclass(frozen=True)
class Distribution:
    id: str = ""
    id_like: tuple[str, ...] = ()
    name: str = ""  # NAME
    pretty_name: str = ""  # PRETTY_NAME
    version_id: str = ""  # VERSION_ID ("" on Arch and on Debian testing / sid)
    family: Family | None = None
    tier: Tier = "unknown"
    reason: str = ""  # why this tier, one line
    source: str = ""  # the os-release file that was read ("" when none was readable)
    ubuntu_codename: str = ""  # UBUNTU_CODENAME (Ubuntu and its derivatives: Mint, Pop!_OS, Zorin …)

    @property
    def display_name(self) -> str:
        return self.name or self.pretty_name or self.id or "unknown Linux"

    @property
    def package_id(self) -> str:
        """Distro id for package mapping: an Ubuntu derivative (ID_LIKE ubuntu) uses Ubuntu's packages and driver
        tools (ubuntu-drivers), not Debian's (owner 2026-11-30)."""
        if self.id != "ubuntu" and self.family == "debian" and "ubuntu" in self.id_like:
            return "ubuntu"
        return self.id

    @property
    def package_version(self) -> str:
        """Version for mapping rules (``since = "24.10"``): a derivative's own number (Mint 22) means nothing there,
        its Ubuntu base (UBUNTU_CODENAME) does."""
        if self.package_id == "ubuntu" and self.id != "ubuntu":
            return UBUNTU_RELEASES.get(self.ubuntu_codename, "")
        return self.version_id

    @property
    def version(self) -> str:
        if self.version_id:
            return self.version_id
        return "rolling" if self.id == "arch" or "arch" in self.id_like else ""


@dataclass(frozen=True)
class PackageManager:
    family: Family | None
    expected: str  # display name of the family's manager ("" when the family is unknown)
    present: tuple[str, ...]  # managers found on PATH (display names)

    @property
    def name(self) -> str:
        """The manager FAI_LinOP would use, or "" when none fits."""
        return self.expected if self.consistent else ""

    @property
    def consistent(self) -> bool:
        """The family's own manager is installed (an apt-only system that claims ID_LIKE=arch is not)."""
        return bool(self.expected) and self.expected in self.present


def parse_os_release(text: str) -> dict[str, str]:
    """KEY=value lines, shell-quoted values unquoted. Malformed lines are skipped, never fatal."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key or not key.replace("_", "").isalnum() or not key.isascii():
            continue
        try:
            parts = shlex.split(value, posix=True)
        except ValueError:  # unbalanced quotes
            continue
        values[key] = " ".join(parts)
    return values


def _version_supported(os_id: str, version_id: str) -> bool:
    rule = SUPPORTED[os_id]
    if rule is None:
        return True
    if isinstance(rule, int):
        major = version_id.split(".")[0]
        return major.isdigit() and int(major) >= rule
    return version_id in rule


def classify(values: Mapping[str, str], source: str = "") -> Distribution:
    os_id = values.get("ID", "").strip().lower()
    like = tuple(t for t in values.get("ID_LIKE", "").lower().split() if t)
    common = dict(id=os_id, id_like=like, name=values.get("NAME", ""), pretty_name=values.get("PRETTY_NAME", ""),
                  version_id=values.get("VERSION_ID", ""), source=source,
                  ubuntu_codename=values.get("UBUNTU_CODENAME", "").strip().lower())
    if os_id in SUPPORTED:
        version = common["version_id"]
        if _version_supported(os_id, version):
            return Distribution(**common, family=FAMILY_OF[os_id], tier="supported",
                                reason="supported distribution")
        shown = version or "testing / unstable (no VERSION_ID)"
        return Distribution(**common, family=FAMILY_OF[os_id], tier="experimental",
                            reason=f"version {shown} is not a supported release ({_supported_text(os_id)})")
    for token in like:
        if token in FAMILY_OF:
            return Distribution(**common, family=FAMILY_OF[token], tier="experimental",
                                reason=f"derivative of {token} (ID_LIKE)")
    if not values:
        return Distribution(**common, reason="os-release is empty or unreadable", tier="unknown")
    return Distribution(**common, tier="unknown",
                        reason="unknown distribution: no Arch, Debian or Fedora family in ID / ID_LIKE")


def _supported_text(os_id: str) -> str:
    rule = SUPPORTED[os_id]
    if isinstance(rule, int):
        return f"{rule} or newer"
    return " / ".join(rule or ("rolling",))


def detect_distribution(root: Path = ROOT) -> Distribution:
    for path in OS_RELEASE_PATHS:
        text = read_text(under(root, path))
        if text is not None:
            return classify(parse_os_release(text), source=path)
    return Distribution(reason="no /etc/os-release or /usr/lib/os-release (or not readable)")


def detect_package_manager(runner: CommandRunner, family: Family | None) -> PackageManager:
    present = tuple(name for name, exe in PACKAGE_MANAGERS.values() if runner.which(exe))
    expected = PACKAGE_MANAGERS[family][0] if family else ""
    return PackageManager(family, expected, present)
