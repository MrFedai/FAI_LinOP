"""Third-party / optional repository isolation (SYS-041, SYS-045, rule 4).

AUR, PPA, COPR, RPM Fusion, BlackArch, multilib, Debian contrib / non-free and Flathub are **never** enabled on
their own. A package that needs one gets it only through ``gate()``: the repository's Actions are separate plan
lines (``kind="repo"``) and are kept only when the repository id is in the explicitly approved set; otherwise
the package is reported as "needs <repo>, not approved" and skipped. Flathub is approved by the D22 fallback
setting (summary label "Flatpak", no extra prompt) — every other source needs the user's explicit "yes".

BlackArch is Arch only and ONE-WAY (D16): ``strap.sh`` changes pacman.conf, keys and mirrors in ways rollback does
not promise to undo. Every file a repository Action changes is backed up first (``PathAction``).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from fai_linop.core.module import Action
from fai_linop.core.runner import CommandRunner
from fai_linop.package.aur import bootstrap_actions
from fai_linop.package.base import PathAction, unified_diff
from fai_linop.package.pacman import BLACKARCH_KEY, PACMAN_CONF, blackarch_enabled

APT_SOURCES = Path("/etc/apt")
FLATHUB_URL = "https://dl.flathub.org/repo/flathub.flatpakrepo"
BLACKARCH_STRAP = "https://blackarch.org/strap.sh"
RPMFUSION_URL = "https://mirrors.rpmfusion.org/{kind}/fedora/rpmfusion-{kind}-release-{version}.noarch.rpm"


@dataclass(frozen=True)
class Repo:
    id: str  # aur | multilib | blackarch | flathub | rpmfusion-free | rpmfusion-nonfree | debian-contrib |
    #           debian-non-free | ppa:owner/name | copr:owner/project
    title: str
    distros: tuple[str, ...]
    one_way: bool = False
    note: str = ""


KNOWN: dict[str, Repo] = {
    "aur": Repo("aur", "Arch User Repository (AUR helper, PKGBUILD review)", ("arch",),
                note="community packages, built locally; not vetted by Arch"),
    "multilib": Repo("multilib", "Arch [multilib] repository (32-bit libraries)", ("arch",),
                     note="official Arch repository, disabled by default; pacman.conf is backed up"),
    "blackarch": Repo("blackarch", "BlackArch repository (strap.sh)", ("arch",), one_way=True,
                      note="ONE-WAY (D16): rollback does not undo strap.sh"),
    "flathub": Repo("flathub", "Flathub remote (Flatpak)", ("arch", "debian", "ubuntu", "fedora"),
                    note="D22 fallback for packages missing from the distro repositories"),
    "rpmfusion-free": Repo("rpmfusion-free", "RPM Fusion free", ("fedora",)),
    "rpmfusion-nonfree": Repo("rpmfusion-nonfree", "RPM Fusion nonfree", ("fedora",)),
    "debian-contrib": Repo("debian-contrib", "Debian 'contrib' component", ("debian",)),
    "debian-non-free": Repo("debian-non-free", "Debian 'non-free' component", ("debian",)),
}


def repo_for(repo_id: str) -> Repo:
    """Known repository or a PPA / COPR built from its id; anything else is an error (never guessed)."""
    if repo_id in KNOWN:
        return KNOWN[repo_id]
    if re.fullmatch(r"ppa:[a-z0-9][a-z0-9.+-]*/[a-z0-9][a-z0-9.+-]*", repo_id):
        return Repo(repo_id, f"Ubuntu PPA {repo_id[4:]}", ("ubuntu",), note="third-party Launchpad archive")
    if re.fullmatch(r"copr:[A-Za-z0-9_.@-]+/[A-Za-z0-9_.+-]+", repo_id):
        return Repo(repo_id, f"Fedora COPR {repo_id[5:]}", ("fedora",), note="third-party Fedora build service")
    raise ValueError(f"unknown repository '{repo_id}'")


# ---------------------------------------------------------------- state


def multilib_enabled(conf_text: str) -> bool:
    return re.search(r"^\[multilib\]\s*$", conf_text, re.MULTILINE) is not None


def enable_multilib(conf_text: str) -> str:
    """Uncomment ``#[multilib]`` and its ``#Include`` line (v2.5: sed '/^\\[multilib\\]/,/Include/s/^#//')."""
    if multilib_enabled(conf_text):
        return conf_text
    lines = conf_text.splitlines(keepends=True)
    out: list[str] = []
    inside = False
    for line in lines:
        stripped = line.strip()
        if re.fullmatch(r"#\s*\[multilib\]", stripped):
            inside = True
            out.append(re.sub(r"^(\s*)#\s*", r"\1", line))
            continue
        if inside and re.match(r"#\s*Include\s*=", stripped):
            out.append(re.sub(r"^(\s*)#\s*", r"\1", line))
            inside = False
            continue
        if inside and stripped.startswith("["):
            inside = False
        out.append(line)
    text = "".join(out)
    if not multilib_enabled(text):  # no commented section at all: append the standard one
        sep = "" if text.endswith("\n") or not text else "\n"
        text += f"{sep}\n[multilib]\nInclude = /etc/pacman.d/mirrorlist\n"
    return text


def _apt_sources_text(root: Path) -> str:
    chunks: list[str] = []
    for path in [root / "sources.list", *sorted((root / "sources.list.d").glob("*"))]:
        if path.is_file():
            try:
                chunks.append(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
    return "\n".join(chunks)


@dataclass
class RepoState:
    """Read-only view of which repositories are already enabled (no command changes anything)."""

    runner: CommandRunner
    pacman_conf: Path = PACMAN_CONF
    apt_root: Path = APT_SOURCES
    _cache: dict[str, bool] = field(default_factory=dict)

    def enabled(self, repo_id: str) -> bool:
        if repo_id not in self._cache:
            self._cache[repo_id] = self._probe(repo_id)
        return self._cache[repo_id]

    def _probe(self, repo_id: str) -> bool:
        if repo_id == "multilib":
            return self.pacman_conf.is_file() and multilib_enabled(self.pacman_conf.read_text(encoding="utf-8"))
        if repo_id == "blackarch":
            return self.pacman_conf.is_file() and blackarch_enabled(self.pacman_conf.read_text(encoding="utf-8"))
        if repo_id == "aur":
            return any(self.runner.which(h) for h in ("yay", "paru"))
        if repo_id == "flathub":
            if self.runner.which("flatpak") is None:
                return False
            res = self.runner.run(["flatpak", "remotes", "--columns=name"], mutating=False)
            return "flathub" in res.stdout.split()
        if repo_id.startswith("ppa:"):
            owner, _, name = repo_id[4:].partition("/")
            text = _apt_sources_text(self.apt_root)
            return re.search(rf"ppa\.launchpad(?:content)?\.net/{re.escape(owner)}/{re.escape(name)}\b", text) is not None
        if repo_id.startswith("copr:"):
            res = self.runner.run(["dnf", "copr", "list"], mutating=False)
            return repo_id[5:] in res.stdout
        if repo_id.startswith("rpmfusion-"):
            return self.runner.run(["rpm", "-q", f"{repo_id}-release"], mutating=False).ok
        if repo_id.startswith("debian-"):
            component = repo_id.split("-", 1)[1]
            text = _apt_sources_text(self.apt_root)
            return re.search(rf"(?m)^(?:deb\s.*\s{component}(?:\s|$)|Components:.*\b{component}\b)", text) is not None
        raise ValueError(f"unknown repository '{repo_id}'")


# --------------------------------------------------------------- actions


def enable_actions(repo_id: str, *, distro: str, state_dir: Path, version: str | None = None,
                   pacman_conf: Path = PACMAN_CONF, aur_helper: str = "yay", aur_commit: str = "") -> list[Action]:
    """The Actions that enable one repository (each ``kind="repo"`` or a backed-up file edit)."""
    repo = repo_for(repo_id)
    if distro not in repo.distros:
        raise ValueError(f"{repo.title} is not available on {distro}")
    tag = f"[third-party: {repo.title}]"
    if repo_id == "aur":  # "enabling" the AUR = building the helper (F15)
        actions = bootstrap_actions(state_dir / "aur", aur_helper, aur_commit)
        for a in actions:
            a.description = f"{a.description} {tag}"
        return actions
    if repo_id == "multilib":
        current = pacman_conf.read_text(encoding="utf-8") if pacman_conf.is_file() else ""
        new = enable_multilib(current)
        return [
            PathAction("repo.multilib", f"Enable [multilib] in {pacman_conf} {tag}", kind="file", path=str(pacman_conf),
                       content=new, diff=unified_diff(current, new, str(pacman_conf)), reversible=True),
            Action("repo.multilib-sync", "Sync package databases after enabling multilib (full upgrade, no partial)",
                   kind="repo", needs_network=True, reversible=False, argv=("pacman", "-Syu", "--noconfirm"), sudo=True),
        ]
    if repo_id == "blackarch":
        strap = state_dir / "blackarch" / "strap.sh"
        return [
            PathAction("repo.blackarch-backup", f"Back up {pacman_conf} before BlackArch", kind="backup",
                       path=str(pacman_conf)),
            Action("repo.blackarch-dir", "Create the BlackArch download directory", reversible=False,
                   argv=("mkdir", "-p", str(strap.parent))),
            Action("repo.blackarch-download", f"Download strap.sh {tag}", kind="repo", needs_network=True,
                   reversible=False, one_way=True, argv=("curl", "-fsSL", "-o", str(strap), BLACKARCH_STRAP)),
            Action("repo.blackarch-strap", f"Run strap.sh (adds the BlackArch repository and keys) {tag}", kind="repo",
                   reversible=False, one_way=True, argv=("bash", str(strap)), sudo=True,
                   details=["ONE-WAY (D16): excluded from rollback promises"]),
            Action("repo.blackarch-key", "Locally sign the BlackArch key", kind="repo", reversible=False, one_way=True,
                   argv=("pacman-key", "--lsign-key", BLACKARCH_KEY), sudo=True),
        ]
    if repo_id == "flathub":
        return [Action("repo.flathub", f"Add the Flathub remote {tag}", kind="repo", needs_network=True,
                       reversible=False, argv=("flatpak", "remote-add", "--if-not-exists", "flathub", FLATHUB_URL),
                       sudo=True)]
    if repo_id.startswith("ppa:"):
        return [
            Action("repo.ppa", f"Add {repo.title} {tag}", kind="repo", needs_network=True, reversible=False,
                   argv=("add-apt-repository", "-y", repo_id), sudo=True,
                   details=["needs software-properties-common", "writes a file in /etc/apt/sources.list.d"]),
            Action("repo.ppa-refresh", "Refresh apt after adding the PPA", kind="repo", needs_network=True,
                   reversible=False, argv=("apt-get", "update"), sudo=True),
        ]
    if repo_id.startswith("copr:"):
        return [Action("repo.copr", f"Enable {repo.title} {tag}", kind="repo", needs_network=True, reversible=False,
                       argv=("dnf", "copr", "enable", "-y", repo_id[5:]), sudo=True,
                       details=["needs dnf-plugins-core"])]
    if repo_id.startswith("rpmfusion-"):
        if not version:
            raise ValueError("RPM Fusion needs the Fedora release number")
        kind = repo_id.split("-", 1)[1]
        return [Action(f"repo.{repo_id}", f"Enable {repo.title} {tag}", kind="repo", needs_network=True,
                       reversible=False, argv=("dnf", "install", "-y", RPMFUSION_URL.format(kind=kind, version=version)),
                       sudo=True)]
    # Debian components are a sources edit the owner makes deliberately; FAI_LinOP reports, it does not edit.
    raise ValueError(f"{repo.title}: enable it in /etc/apt/sources.list yourself (FAI_LinOP does not edit apt sources)")


@dataclass
class Gate:
    """Result of gating: Actions to add, repositories refused, and why."""

    actions: list[Action] = field(default_factory=list)
    approved: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


def gate(needed: Iterable[str], approved: Collection[str], state: RepoState, *, distro: str, state_dir: Path,
         version: str | None = None, aur_helper: str = "yay", aur_commit: str = "") -> Gate:
    """Repositories that ``needed`` packages require: already enabled → nothing; approved → enable Actions;
    not approved → refused (the packages that need them are skipped and reported)."""
    out = Gate()
    for repo_id in dict.fromkeys(needed):
        if not repo_id or state.enabled(repo_id):
            continue
        repo = repo_for(repo_id)
        if repo_id not in approved:
            out.refused.append(repo_id)
            out.messages.append(f"{repo.title} is needed but not approved — not added")
            continue
        try:
            out.actions += enable_actions(repo_id, distro=distro, state_dir=state_dir, version=version,
                                          pacman_conf=state.pacman_conf, aur_helper=aur_helper,
                                          aur_commit=aur_commit)
        except ValueError as exc:
            out.refused.append(repo_id)
            out.messages.append(str(exc))
            continue
        out.approved.append(repo_id)
    return out


def summary_lines(actions: Sequence[Action]) -> list[str]:
    """Third-party lines for the plan summary (separate from package lines, rule 4)."""
    lines = []
    for a in actions:
        if a.kind == "repo" or a.id.startswith("repo."):
            mark = " (ONE-WAY)" if a.one_way else ""
            lines.append(f"{a.description}{mark}")
    return lines
