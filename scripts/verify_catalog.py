#!/usr/bin/env python3
"""Verify the package mapping table (fai_linop/data/packages.toml) against the real package manager.

    uv run python scripts/verify_catalog.py                 # this machine's distro, prints progress + summary
    uv run python scripts/verify_catalog.py --report out.md # also write a Markdown section

Read-only: it only asks whether each mapped name exists (pacman -Si, apt-cache policy, dnf repoquery, AUR RPC,
flatpak remote-ls). The package names of data/drivers.toml are asked too (rows "drivers:<rule id>"). Run as root in a fresh container it refreshes the package database first (apt-get update,
pacman -Sy into the container, dnf makecache) so the answers are current; as a normal user it never changes anything.
Meant for the CI distro containers (M11): exit code 1 when any mapped name is MISSING.
Every command goes through FAI_LinOP's CommandRunner.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fai_linop.core.runner import CommandRunner, RealRunner  # noqa: E402
from fai_linop.package import select_provider  # noqa: E402
from fai_linop.package.drivers import DriverTable  # noqa: E402
from fai_linop.package.flatpak import FlatpakProvider  # noqa: E402
from fai_linop.package.mapping import DISTROS, FAMILY_OF, Catalog  # noqa: E402
from fai_linop.package.repos import RepoState  # noqa: E402

OK, MISSING, UNAVAILABLE, NOT_CHECKED = "ok", "MISSING", "unavailable (table)", "not checked"
AUR_RPC = "https://aur.archlinux.org/rpc/v5/info?"

AurLookup = Callable[[list[str]], set[str]]


@dataclass
class Row:
    id: str
    method: str
    name: str
    result: str
    detail: str = ""


def aur_rpc(names: list[str]) -> set[str]:
    """Names the AUR knows (official RPC, 50 per request)."""
    found: set[str] = set()
    for i in range(0, len(names), 50):
        query = "&".join("arg[]=" + urllib.parse.quote(n) for n in names[i:i + 50])
        with urllib.request.urlopen(AUR_RPC + query, timeout=30) as resp:  # noqa: S310 - fixed https URL
            found |= {p["Name"] for p in json.load(resp)["results"]}
    return found


def os_release(path: Path = Path("/etc/os-release")) -> tuple[str, str]:
    """(column, version) for this machine; the script's own minimal reading (detection proper is M2)."""
    data: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep:
                data[key] = value.strip().strip('"')
    ids = [data.get("ID", "")] + data.get("ID_LIKE", "").split()
    for candidate in ids:
        if candidate in DISTROS:
            return candidate, data.get("VERSION_ID", "")
        if candidate in ("rhel", "centos"):
            return "fedora", data.get("VERSION_ID", "")
    return "", data.get("VERSION_ID", "")


def verify(
    catalog: Catalog,
    distro: str,
    runner: CommandRunner,
    *,
    version: str | None = None,
    aur_lookup: AurLookup | None = aur_rpc,
    progress: Callable[[str], None] = print,
) -> list[Row]:
    """One Row per package for ``distro``'s column. Nothing is installed or changed."""
    family = FAMILY_OF[distro]
    provider = select_provider(family, runner, distro)
    flatpak = FlatpakProvider(runner)
    repos = RepoState(runner)
    resolutions = catalog.resolve_all(catalog.packages, distro, version)
    rows: dict[str, Row] = {}
    native = {r.id: r for r in resolutions if r.method in ("repo", "ppa", "copr")}
    checkable = {pid: r for pid, r in native.items() if not r.repo or repos.enabled(r.repo)}
    progress(f"checking {len(checkable)} repository names with {provider.name} …")
    offered = provider.available([r.name for r in checkable.values()]) if checkable else set()
    for pid, r in native.items():
        if pid not in checkable:
            rows[pid] = Row(pid, r.method, r.name, NOT_CHECKED, f"needs {r.repo} (not enabled here)")
        else:
            rows[pid] = Row(pid, r.method, r.name, OK if r.name in offered else MISSING)
    aur = {r.id: r for r in resolutions if r.method == "aur"}
    if aur:
        if aur_lookup is None:
            rows |= {pid: Row(pid, "aur", r.name, NOT_CHECKED, "AUR lookup disabled") for pid, r in aur.items()}
        else:
            progress(f"checking {len(aur)} AUR names …")
            try:
                known = aur_lookup([r.name for r in aur.values()])
            except OSError as exc:
                rows |= {pid: Row(pid, "aur", r.name, NOT_CHECKED, f"AUR unreachable: {exc}") for pid, r in aur.items()}
            else:
                rows |= {pid: Row(pid, "aur", r.name, OK if r.name in known else MISSING) for pid, r in aur.items()}
    flat = {r.id: r for r in resolutions if r.method == "flatpak"}
    can_flatpak = flatpak.present() and "flathub" in flatpak.remotes()
    if can_flatpak and flat:
        progress(f"flatpak: {len(flat)} names, one remote-ls")
    offered_flat = flatpak.available([r.name for r in flat.values()]) if can_flatpak and flat else set()
    for pid, r in flat.items():
        if not can_flatpak:
            rows[pid] = Row(pid, "flatpak", r.name, NOT_CHECKED, "flatpak / flathub not set up here")
            continue
        rows[pid] = Row(pid, "flatpak", r.name, OK if r.name in offered_flat else MISSING)
    for r in resolutions:
        if r.id not in rows:
            rows[r.id] = Row(r.id, r.method, r.name, UNAVAILABLE, r.reason)
    return [rows[pid] for pid in catalog.packages]


def verify_drivers(
    table: DriverTable,
    distro: str,
    runner: CommandRunner,
    *,
    progress: Callable[[str], None] = print,
) -> list[Row]:
    """One Row per rule of ``data/drivers.toml`` with a package in ``distro``'s column (v4.1.2 #11)."""
    wanted = {r.id: r.packages[distro] for r in table.rules if distro in r.packages}
    if not wanted:
        return []
    provider = select_provider(FAMILY_OF[distro], runner, distro)
    progress(f"checking {len(set(wanted.values()))} driver package names (drivers.toml) with {provider.name} …")
    offered = provider.available(sorted(set(wanted.values())))
    return [Row(f"drivers:{rid}", "repo", name, OK if name in offered else MISSING) for rid, name in wanted.items()]


def summary(rows: Iterable[Row]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.result] = counts.get(row.result, 0) + 1
    return counts


def markdown(rows: list[Row], distro: str, version: str | None) -> str:
    counts = summary(rows)
    head = f"## {distro} {version or ''} — verified {date.today().isoformat()}".rstrip()
    lines = [head, "", ", ".join(f"{v} {k}" for k, v in sorted(counts.items())), "",
             "| Package | Method | Name | Result | Detail |", "|---|---|---|---|---|"]
    lines += [f"| {r.id} | {r.method} | {r.name} | {r.result} | {r.detail} |" for r in rows]
    return "\n".join(lines) + "\n"


def refresh_if_root(distro: str, runner: CommandRunner, euid: int | None = None) -> str:
    """In a root container the package database is often empty: refresh it (container only, never sudo)."""
    euid = os.geteuid() if euid is None else euid
    if euid != 0:
        return "not root: the package database is used as it is (nothing refreshed)"
    argv = {"arch": ["pacman", "-Sy"], "fedora": ["dnf", "makecache"]}.get(FAMILY_OF[distro], ["apt-get", "update"])
    runner.run(argv, timeout=900)
    return "refreshed: " + " ".join(argv)


def main(argv: list[str] | None = None, runner: CommandRunner | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--distro", choices=DISTROS, help="mapping column (default: from /etc/os-release)")
    parser.add_argument("--version", help="distro release, for 'since' entries (default: from /etc/os-release)")
    parser.add_argument("--report", type=Path, help="also write the Markdown section to this file")
    parser.add_argument("--json", action="store_true", help="print rows as JSON instead of the table")
    args = parser.parse_args(argv)
    detected, detected_version = os_release()
    distro = args.distro or detected
    if distro not in DISTROS:
        print(f"unsupported or unknown distro '{distro or '?'}': pass --distro {{{','.join(DISTROS)}}}", file=sys.stderr)
        return 2
    version = args.version or detected_version or None
    runner = runner or RealRunner()
    started = time.monotonic()
    print(f"verify_catalog: {distro} {version or ''} — {refresh_if_root(distro, runner)}")
    rows = verify(Catalog.load(), distro, runner, version=version)
    rows += verify_drivers(DriverTable.load(), distro, runner)
    if args.json:
        print(json.dumps([asdict(r) for r in rows], indent=2))
    else:
        for r in rows:
            if r.result != OK:
                print(f"  {r.result:<20} {r.id} ({r.method} {r.name}) {r.detail}")
    counts = summary(rows)
    print(f"done in {time.monotonic() - started:.0f}s: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())))
    if args.report:
        args.report.write_text(markdown(rows, distro, version), encoding="utf-8")
        print(f"report written: {args.report}")
    return 1 if counts.get(MISSING) else 0


if __name__ == "__main__":
    raise SystemExit(main())
