"""pacman provider + Arch-only maintenance actions (SYS-001, SYS-034, SYS-042, SYS-043).

Install / remove are batch calls (v2.5 called pacman once per package). Arch does not support partial
upgrades, so "refresh" is a full sync + upgrade (``-Syu``), never a bare ``-Sy`` before installs.

Cache cleaning uses ``paccache -rk<keep>`` (pacman-contrib). ``pacman -Scc`` is never used (rule 2).
The keyring repair never deletes ``/etc/pacman.d/gnupg`` (v2.5 wiped it on every run — rule 2, ``fix``):
it runs only on request, initialises / populates / refreshes the keyring in place, and the BlackArch section
of pacman.conf is disabled for the repair and restored from the verified backup afterwards.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from fai_linop.core.module import Action, Question
from fai_linop.core.runner import CommandRunner, failure_reason
from fai_linop.package.base import (
    Impact,
    PackageInfo,
    PackageProvider,
    PathAction,
    SearchHit,
    Step,
    counter_percent,
    none_list,
    parse_key_values,
    parse_size,
    register_progress,
    split_blocks,
    unified_diff,
)

PACMAN_CONF = Path("/etc/pacman.conf")
MIRRORLIST = Path("/etc/pacman.d/mirrorlist")
DB_LOCK = Path("/var/lib/pacman/db.lck")
PACMAN_GNUPG = "/etc/pacman.d/gnupg"
# BlackArch signing key (noptrix), as v2.5 lsign-ed it (setup.sh:368, 991)
BLACKARCH_KEY = "4345771566D76030457303332944B067D796237B"

_NOT_FOUND_RE = re.compile(r"(?:package '([^']+)' was not found|target not found: (\S+))")

# Progress (v4.3.2 K-4). Without a terminal pacman draws no bars; it prints one line when each item of a pass
# starts: ``( 3/12) installing zsh`` (passes: checking keys / integrity, loading files, conflicts, disk space,
# then installing / upgrading / removing) and `` zsh-5.9-1-x86_64 downloading...`` per download.
_COUNTER_RE = re.compile(r"^\(\s*(\d+)/(\d+)\)\s+(.*)$")
_DOWNLOAD_RE = re.compile(r"^\s*(\S+)\s+downloading\.\.\.\s*$")
_VERBS = {"installing": "Installing", "upgrading": "Upgrading", "reinstalling": "Reinstalling",
          "downgrading": "Downgrading", "removing": "Removing"}


def parse_progress(line: str) -> Step | None:
    """One pacman output line -> a progress Step (counter percent of the pass), or None."""
    found = _COUNTER_RE.match(line.strip())
    if found is not None:
        number, total, text = int(found.group(1)), int(found.group(2)), found.group(3).strip()
        verb, _, rest = text.partition(" ")
        phase = _VERBS.get(verb, "Checking")
        return Step(phase, counter_percent(number, total), rest if verb in _VERBS else text)
    download = _DOWNLOAD_RE.match(line)
    if download is not None:
        return Step("Downloading", None, download.group(1))
    return None


register_progress("pacman", parse_progress)


def parse_info(text: str, *, installed: bool) -> list[PackageInfo]:
    """``pacman -Qi`` / ``pacman -Si`` (and ``yay -Si --aur``) records."""
    out: list[PackageInfo] = []
    for block in split_blocks(text):
        kv = parse_key_values(block)
        if "Name" not in kv:
            continue
        out.append(PackageInfo(
            name=kv["Name"],
            version=kv.get("Version", ""),
            description=kv.get("Description", ""),
            repository=kv.get("Repository", "local" if installed else ""),
            installed=installed,
            download_size=parse_size(kv["Download Size"]) if "Download Size" in kv else None,
            installed_size=parse_size(kv["Installed Size"]) if "Installed Size" in kv else None,
            depends=none_list(kv.get("Depends On", "")),
        ))
    return out


def parse_search(text: str) -> list[SearchHit]:
    """``pacman -Ss`` / ``yay -Ss --aur``: ``repo/name ver [installed]`` then an indented description."""
    hits: list[SearchHit] = []
    head: re.Match[str] | None = None
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line[:1].isspace():
            head = re.match(r"^(\S+)/(\S+)\s+(\S+)(.*)$", line)
            if head:
                hits.append(SearchHit(head.group(2), head.group(3), "", head.group(1),
                                      "[installed" in head.group(4) or "(Installed" in head.group(4)))
            continue
        if head and hits and not hits[-1].description:
            last = hits[-1]
            hits[-1] = SearchHit(last.name, last.version, line.strip(), last.repository, last.installed)
    return hits


def parse_query(text: str) -> dict[str, str]:
    """``pacman -Q a b`` → ``{name: version}`` (missing names are on stderr)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            out[parts[0]] = parts[1]
    return out


def not_found(stderr: str) -> set[str]:
    return {a or b for a, b in _NOT_FOUND_RE.findall(stderr)}


class PacmanProvider(PackageProvider):
    name = "pacman"
    source = "repo"
    families = ("arch",)
    binary = "pacman"

    # --------------------------------------------------- command builders
    def refresh_argv(self) -> tuple[str, ...]:
        return ("pacman", "-Syu", "--noconfirm")  # no partial upgrades on Arch

    def install_argv(self, names: Sequence[str]) -> tuple[str, ...]:
        return ("pacman", "-S", "--needed", "--noconfirm", *names)

    def remove_argv(self, names: Sequence[str]) -> tuple[str, ...]:
        # -Rs: also unneeded dependencies; no -n, so modified config files are kept as .pacsave
        return ("pacman", "-Rs", "--noconfirm", *names)

    def upgrade_argv(self) -> tuple[str, ...]:
        return ("pacman", "-Syu", "--noconfirm")

    def clean_cache_argv(self, keep: int = 2) -> tuple[str, ...]:
        if self.runner.which("paccache") is None:
            return ()  # pacman-contrib missing: reported by the caller, never replaced by -Scc
        return ("paccache", f"-rk{max(int(keep), 1)}")

    # ------------------------------------------------------------ queries
    def installed(self, names: Sequence[str]) -> set[str]:
        if not names:
            return set()
        res = self._query(["pacman", "-Q", *names])
        return set(parse_query(res.stdout)) & set(names)

    def available(self, names: Sequence[str]) -> set[str]:
        if not names:
            return set()
        res = self._query(["pacman", "-Si", *names])
        return {i.name for i in parse_info(res.stdout, installed=False)} & set(names)

    def search(self, term: str) -> list[SearchHit]:
        return parse_search(self._query(["pacman", "-Ss", term]).stdout)

    def info(self, name: str) -> PackageInfo | None:
        res = self._query(["pacman", "-Qi", name])
        if res.ok:
            found = parse_info(res.stdout, installed=True)
            local = found[0] if found else None
            sync = self._sync_info([name]).get(name)
            if local and sync:  # local record lacks the download size
                return PackageInfo(local.name, local.version, local.description, sync.repository, True,
                                   sync.download_size, local.installed_size, local.depends)
            return local
        return self._sync_info([name]).get(name)

    def sizes(self, names: Sequence[str]) -> dict[str, tuple[int | None, int | None]]:
        return {n: (i.download_size, i.installed_size) for n, i in self._sync_info(names).items()}

    def dependency_impact(self, names: Sequence[str]) -> Impact:
        requested = tuple(names)
        res = self._query(["pacman", "-Rsp", "--print-format", "%n", *names])
        if not res.ok:
            return Impact(requested, ok=False, message=res.stderr.strip().splitlines()[-1] if res.stderr.strip()
                          else f"pacman: {failure_reason(res)}")
        removed = tuple(line.strip() for line in res.stdout.splitlines() if line.strip())
        freed = None
        if removed:
            local = parse_info(self._query(["pacman", "-Qi", *removed]).stdout, installed=True)
            sizes = [i.installed_size for i in local]
            freed = sum(s for s in sizes if s is not None) if sizes and None not in sizes else None
        return Impact(requested, removed, freed)

    def orphans(self) -> list[str]:
        res = self._query(["pacman", "-Qdtq"])  # rc 1 when there are none
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]

    def _sync_info(self, names: Sequence[str]) -> dict[str, PackageInfo]:
        if not names:
            return {}
        res = self._query(["pacman", "-Si", *names])
        return {i.name: i for i in parse_info(res.stdout, installed=False)}


# ------------------------------------------------------------ SYS-001 lock


@dataclass(frozen=True)
class LockState:
    exists: bool
    pacman_running: bool

    @property
    def stale(self) -> bool:
        return self.exists and not self.pacman_running

    @property
    def busy(self) -> bool:
        return self.exists and self.pacman_running


def lock_state(runner: CommandRunner, lock: Path = DB_LOCK) -> LockState:
    """Read-only: is ``db.lck`` there, and is a pacman process alive?"""
    if not lock.exists():
        return LockState(False, False)
    res = runner.run(["pgrep", "-x", "pacman"], mutating=False)
    if res.ok:
        return LockState(True, True)
    # pgrep exits 1 only for "no match"; 127 / >= 2 mean we could not tell: treat as running, never delete
    return LockState(True, res.returncode != 1)


def lock_question() -> Question:
    """Asked only when the lock is stale (fix: v2.5 removed it silently)."""
    return Question("remove_stale_lock", "Remove the stale pacman lock?", default=True,
                    detail="an old pacman lock file blocks updates")


def lock_actions(state: LockState, lock: Path = DB_LOCK) -> list[Action]:
    """Remove a stale lock (empty file, nothing to back up). A busy lock is never touched."""
    if not state.stale:
        return []
    return [Action("pacman.unlock", f"Remove the stale pacman lock {lock}", kind="command", reversible=False,
                   argv=("rm", "-f", str(lock)), sudo=True,
                   details=["no pacman process is running; the lock was left by a dead pacman"])]


# ------------------------------------------------------- SYS-042 keyring

_BLACKARCH_SECTION = re.compile(r"^\[blackarch\]\s*$", re.MULTILINE)


def blackarch_enabled(conf_text: str) -> bool:
    return _BLACKARCH_SECTION.search(conf_text) is not None


def disable_blackarch(conf_text: str) -> str:
    """Comment out the ``[blackarch]`` header and its lines until the next section (temporary, for the repair)."""
    out: list[str] = []
    inside = False
    for line in conf_text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            inside = stripped == "[blackarch]"
        if inside and stripped and not stripped.startswith("#"):
            out.append("#" + line)
        else:
            out.append(line)
    return "".join(out)


def keyring_repair_actions(conf_text: str, conf: Path = PACMAN_CONF) -> list[Action]:
    """Repair a broken keyring on request (never on every run, never ``rm -rf`` of the keyring).
    ``[blackarch]`` is restored even when a step in between fails (``always``)."""
    actions: list[Action] = []
    blackarch = blackarch_enabled(conf_text)
    if blackarch:
        disabled = disable_blackarch(conf_text)
        actions.append(PathAction("keyring.blackarch-off", "Disable [blackarch] in pacman.conf during the repair",
                                  kind="file", path=str(conf), content=disabled,
                                  diff=unified_diff(conf_text, disabled, str(conf))))
    actions += [
        Action("keyring.stop-agent", "Stop the pacman keyring gpg-agent", argv=("gpgconf", "--homedir", PACMAN_GNUPG,
               "--kill", "all"), sudo=True, reversible=False),
        Action("keyring.init", "Initialise the pacman keyring (keeps existing keys)", argv=("pacman-key", "--init"),
               sudo=True, reversible=False),
        Action("keyring.populate", "Populate the Arch Linux keys", argv=("pacman-key", "--populate", "archlinux"),
               sudo=True, reversible=False),
        Action("keyring.update", "Refresh archlinux-keyring", kind="package", needs_network=True, reversible=False,
               argv=("pacman", "-Sy", "--needed", "--noconfirm", "archlinux-keyring"), sudo=True),
        Action("keyring.upgrade", "Finish with a full upgrade (no partial upgrade)", kind="package",
               needs_network=True, reversible=False, argv=("pacman", "-Su", "--noconfirm"), sudo=True),
    ]
    if blackarch:
        actions += [
            PathAction("keyring.blackarch-on", "Restore [blackarch] in pacman.conf", kind="file", path=str(conf),
                       content=conf_text, diff=unified_diff(disable_blackarch(conf_text), conf_text, str(conf)),
                       always=True),
            Action("keyring.blackarch-key", "Locally sign the BlackArch key", reversible=False,
                   argv=("pacman-key", "--lsign-key", BLACKARCH_KEY), sudo=True),
        ]
    return actions


# --------------------------------------------------------- SYS-043 mirrors


def mirror_actions(mirrorlist: Path = MIRRORLIST, *, latest: int = 20) -> list[Action]:
    """Rank the latest HTTPS mirrors with reflector and save them; the old mirrorlist is backed up first."""
    return [
        PathAction("mirrors.backup", f"Back up {mirrorlist}", kind="backup", path=str(mirrorlist)),
        Action("mirrors.rank", f"Rank the {latest} latest HTTPS mirrors by speed (reflector)", kind="command",
               needs_network=True, reversible=True,
               argv=("reflector", "--protocol", "https", "--latest", str(latest), "--sort", "rate",
                     "--download-timeout", "5", "--save", str(mirrorlist)), sudo=True,
               details=["restorable from the backup of the previous mirrorlist"]),
    ]


def top_mirrors(mirrorlist_text: str, count: int = 10) -> list[str]:
    """The first ``count`` ``Server = …`` URLs (shown after ranking, like v2.5's top-10 table)."""
    urls = [m.group(1) for m in re.finditer(r"^\s*Server\s*=\s*(\S+)", mirrorlist_text, re.MULTILINE)]
    return urls[:count]
