"""dnf provider for Fedora (SYS-037; v2.5 refused Fedora).

The parsers accept both dnf5 (Fedora 41+) and dnf4 output. Group ids (``@development-tools``) are handled:
installed groups are read from ``dnf group list --installed``. ``dnf remove`` already drops unused dependencies
(``clean_requirements_on_remove``); ``dnf remove --assumeno`` previews it (needs root on dnf4, changes nothing).
Cache cleaning is ``dnf clean packages`` (downloaded packages only, metadata kept).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from fai_linop.core.runner import failure_reason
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
    split_blocks,
    tool_speed,
)

RPM_FORMAT = "%{NAME}\\t%{VERSION}-%{RELEASE}\\n"
_SECTION_RE = re.compile(r"^(installed|available)\s+packages\s*$", re.IGNORECASE)

# Progress (v4.3.2 K-4), candidate formats of both versions:
# dnf4 download ``(3/12): zsh-5.9-1.fc40.x86_64.rpm   1.2 MB/s | 300 kB  00:00`` (printed when the file is done),
# dnf4 transaction ``  Installing       : zsh-5.9-1.fc40.x86_64     3/12`` (printed when the item starts),
# dnf5 ``[ 3/12] Installing zsh-0:5.9-1.fc41.x86_64  100% | 12.3 MiB/s | 300.0 KiB | 00m00s`` (downloads have no verb).
_DNF4_DOWNLOAD_RE = re.compile(r"^\((\d+)/(\d+)\):\s+(\S+)")
_DNF4_STEP_RE = re.compile(r"^\s*(Installing|Upgrading|Reinstalling|Downgrading|Erasing|Removing|Cleanup|Verifying|"
                           r"Obsoleting|Preparing|Running scriptlet)\s*:\s*(.*?)\s+(\d+)/(\d+)\s*$")
_DNF5_RE = re.compile(r"^\[\s*(\d+)/(\d+)\]\s+(.*)$")
_DNF5_VERBS = {"Installing": "Installing", "Upgrading": "Upgrading", "Reinstalling": "Reinstalling",
               "Downgrading": "Downgrading", "Removing": "Removing", "Verify": "Verifying", "Prepare": "Preparing",
               "Running": "Running scriptlets"}
_DNF4_PHASES = {"Erasing": "Removing", "Cleanup": "Cleaning up", "Running scriptlet": "Running scriptlets"}


def parse_progress(line: str) -> Step | None:
    """One dnf output line -> a progress Step (counter percent), or None."""
    found = _DNF4_DOWNLOAD_RE.match(line.strip())
    if found is not None:
        return Step("Downloading", counter_percent(int(found.group(1)), int(found.group(2)), finished=True),
                    found.group(3), tool_speed(line))
    found = _DNF4_STEP_RE.match(line)
    if found is not None:
        verb = found.group(1)
        return Step(_DNF4_PHASES.get(verb, verb), counter_percent(int(found.group(3)), int(found.group(4))),
                    found.group(2).strip())
    found = _DNF5_RE.match(line.strip())
    if found is None:
        return None
    number, total, rest = int(found.group(1)), int(found.group(2)), found.group(3)
    head = rest.split("|", 1)[0].strip()
    head = re.sub(r"\s+\d{1,3}%$", "", head)
    verb, _, item = head.partition(" ")
    finished = "100%" in rest
    if verb in _DNF5_VERBS:
        return Step(_DNF5_VERBS[verb], counter_percent(number, total, finished=finished), item.strip())
    return Step("Downloading", counter_percent(number, total, finished=finished), head, tool_speed(rest))


register_progress("dnf", parse_progress)


def parse_rpm_query(text: str) -> dict[str, str]:
    """``rpm -q --qf '%{NAME}\\t%{VERSION}-%{RELEASE}\\n' a b`` → ``{name: version}``.

    Missing names print ``package x is not installed`` (on stdout) and are ignored.
    """
    out: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) == 2 and parts[0] and " " not in parts[0]:
            out[parts[0]] = parts[1]
    return out


def parse_info(text: str) -> list[PackageInfo]:
    """``dnf info`` (dnf5 and dnf4). dnf4's ``Size`` is the installed size under "Installed Packages" and the
    download size under "Available Packages"; dnf5 prints ``Download size`` / ``Installed size``."""
    out: list[PackageInfo] = []
    section = ""
    for block in _sectioned_blocks(text):
        header, body = block
        section = header or section
        kv = parse_key_values(body)
        if "Name" not in kv:
            continue
        installed = section == "installed"
        dsize = parse_size(kv["Download size"]) if "Download size" in kv else None
        isize = parse_size(kv["Installed size"]) if "Installed size" in kv else None
        if "Size" in kv:  # dnf4
            if installed:
                isize = parse_size(kv["Size"])
            else:
                dsize = parse_size(kv["Size"])
        version = kv.get("Version", "")
        if kv.get("Release"):
            version = f"{version}-{kv['Release']}"
        out.append(PackageInfo(
            name=kv["Name"],
            version=version,
            description=kv.get("Summary", ""),
            repository=kv.get("Repository", kv.get("From repository", kv.get("From repo", ""))),
            installed=installed,
            download_size=dsize,
            installed_size=isize,
        ))
    return out


def _sectioned_blocks(text: str) -> list[tuple[str, str]]:
    """Split ``dnf info`` into (section header or "", record) pairs."""
    result: list[tuple[str, str]] = []
    pending_header = ""
    for block in split_blocks(text):
        lines = block.splitlines()
        body: list[str] = []
        for line in lines:
            m = _SECTION_RE.match(line.strip())
            if m:
                if body:
                    result.append((pending_header, "\n".join(body)))
                    pending_header, body = "", []
                pending_header = m.group(1).lower()
                continue
            body.append(line)
        if body:
            result.append((pending_header, "\n".join(body)))
            pending_header = ""
    return result


_SEARCH_RE = re.compile(r"^\s*(\S+)\.([A-Za-z0-9_]+)\s*:\s*(.*)$")


def parse_search(text: str) -> list[SearchHit]:
    """``dnf search``: dnf4 ``name.arch : summary``, dnf5 `` name.arch: summary``; headers are skipped."""
    hits: list[SearchHit] = []
    seen: set[str] = set()
    for line in text.splitlines():
        m = _SEARCH_RE.match(line)
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            hits.append(SearchHit(m.group(1), description=m.group(3).strip()))
    return hits


_FREED_RE = re.compile(r"(?:Freed space:\s*(.+)|After this operation,\s*(.+?)\s+will be freed)")
_REMOVE_HEADER_RE = re.compile(r"^Removing( unused dependencies| dependent packages)?:\s*$")


def parse_assumeno(text: str) -> tuple[tuple[str, ...], int | None]:
    """``dnf remove --assumeno``: package rows under ``Removing…:`` headers until the transaction summary."""
    removed: list[str] = []
    inside = False
    for line in text.splitlines():
        stripped = line.strip()
        if _REMOVE_HEADER_RE.match(stripped):
            inside = True
            continue
        if not stripped or stripped.startswith(("Transaction Summary", "=")):
            if stripped.startswith("Transaction Summary"):
                inside = False
            continue
        if inside:
            if stripped.endswith(":") and not line[:1].isspace():
                inside = False  # another section (e.g. "Downgrading:")
                continue
            cols = stripped.split()
            if len(cols) >= 4:
                removed.append(cols[0])
    freed = None
    m = _FREED_RE.search(text)
    if m:
        freed = parse_size((m.group(1) or m.group(2)).strip())
    return tuple(dict.fromkeys(removed)), freed


class DnfProvider(PackageProvider):
    name = "dnf"
    source = "repo"
    families = ("fedora",)
    binary = "dnf"
    column = "fedora"

    # --------------------------------------------------- command builders
    def refresh_argv(self) -> tuple[str, ...]:
        return ("dnf", "makecache")

    def install_argv(self, names: Sequence[str]) -> tuple[str, ...]:
        return ("dnf", "install", "-y", *names)

    def remove_argv(self, names: Sequence[str]) -> tuple[str, ...]:
        return ("dnf", "remove", "-y", *names)

    def upgrade_argv(self) -> tuple[str, ...]:
        return ("dnf", "upgrade", "-y")

    def clean_cache_argv(self, keep: int = 2) -> tuple[str, ...]:
        return ("dnf", "clean", "packages")

    # ------------------------------------------------------------ queries
    def installed(self, names: Sequence[str]) -> set[str]:
        groups = [n for n in names if n.startswith("@")]
        plain = [n for n in names if not n.startswith("@")]
        found: set[str] = set()
        if plain:
            found |= set(parse_rpm_query(self._query(["rpm", "-q", "--qf", RPM_FORMAT, *plain]).stdout))
        if groups:
            listing = self._query(["dnf", "group", "list", "--installed"]).stdout
            found |= {g for g in groups if re.search(rf"(?<![\w-]){re.escape(g[1:])}(?![\w-])", listing)}
        return found & set(names)

    def available(self, names: Sequence[str]) -> set[str]:
        groups = [n for n in names if n.startswith("@")]
        plain = [n for n in names if not n.startswith("@")]
        found: set[str] = set()
        self.query_failure = ""
        if plain:
            res = self._query(["dnf", "repoquery", "-q", "--qf", "%{name}\\n", *plain])
            if not res.ok or res.timed_out:  # no network / mirror error / lock: unchecked, not "not in the repos"
                self.query_failure = failure_reason(res)
                return set()
            found |= {line.strip() for line in res.stdout.splitlines() if line.strip()}
        for group in groups:
            if self._query(["dnf", "group", "info", group[1:]]).ok:
                found.add(group)
        return found & set(names)

    def search(self, term: str) -> list[SearchHit]:
        return parse_search(self._query(["dnf", "search", "-q", term]).stdout)

    def info(self, name: str) -> PackageInfo | None:
        found = parse_info(self._query(["dnf", "info", "-q", name]).stdout)
        if not found:
            return None
        installed = next((i for i in found if i.installed), None)
        available = next((i for i in found if not i.installed), None)
        if installed and available:
            return PackageInfo(installed.name, installed.version, installed.description, available.repository, True,
                               available.download_size, installed.installed_size or available.installed_size)
        return installed or available

    def dependency_impact(self, names: Sequence[str]) -> Impact:
        requested = tuple(names)
        res = self._query(["dnf", "remove", "--assumeno", *names], sudo=True)  # rc 1: "Operation aborted"
        removed, freed = parse_assumeno(res.stdout)
        if not removed:
            last = (res.stderr or res.stdout).strip().splitlines()
            return Impact(requested, ok=False, message=last[-1] if last else f"dnf exit code {res.returncode}")
        return Impact(requested, removed, freed)

    def orphans(self) -> list[str]:
        res = self._query(["dnf", "repoquery", "-q", "--unneeded", "--qf", "%{name}\\n"])
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]
