"""Startup guards and preflight checks (SYS-002, SYS-003, SYS-004, SYS-021, SYS-032, SYS-033).

Startup guards run on every invocation: Linux only (D31) and refuse root (D15).
Preflight (disk, network, sudo, informational speed test) runs ONCE, right before the first module that
really changes something (D30); the flow calls ``Preflight.run``. Live-system detection lives in
``detect/virt.py`` (SYS-005). Probes are injectable so unit tests never touch the network or sudo.
"""

from __future__ import annotations

import os
import platform
import shutil
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from http.client import HTTPException
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from fai_linop import __version__
from fai_linop.core.errors import PreflightFailed, RootRefused, UnsupportedSystem
from fai_linop.core.log import RunLog
from fai_linop.core.runner import CommandRunner

MIN_FREE_GB = 10
SLOW_KIB_S = 500
SUDO_TIMEOUT = 120.0  # seconds the user has to type the sudo password
Host = tuple[str, int]
FALLBACK_HOST: Host = ("cloudflare.com", 443)
# The distribution's own server first, then the fallback (V20): distribution id or family -> host.
DISTRO_HOSTS: dict[str, Host] = {
    "arch": ("archlinux.org", 443),
    "debian": ("deb.debian.org", 443),
    "ubuntu": ("archive.ubuntu.com", 80),  # apt reads it over http
    "fedora": ("mirrors.fedoraproject.org", 443),
}
SPEED_URL = "https://speed.cloudflare.com/__down?bytes=2000000"


# ----------------------------------------------------------------- guards
def ensure_linux(system: str | None = None) -> None:
    system = platform.system() if system is None else system
    if system != "Linux":
        raise UnsupportedSystem(f"FAI_LinOP is Linux only (this system: {system or 'unknown'}).")


def refuse_root(euid: int | None = None) -> None:
    euid = os.geteuid() if euid is None else euid
    if euid == 0:
        raise RootRefused(
            "Do not run FAI_LinOP as root or with sudo: it breaks $HOME / $USER. "
            "Run it as your normal user; single commands ask for sudo when needed (D15)."
        )


# ----------------------------------------------------------------- checks
@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str
    fatal: bool = True  # a failed fatal check stops the run; others are warnings


def check_disk(path: Path = Path("/"), min_gb: int = MIN_FREE_GB, usage=shutil.disk_usage) -> CheckResult:
    free_gb = usage(path).free / 1024**3
    ok = free_gb >= min_gb
    return CheckResult("disk", ok, f"{free_gb:.1f} GB free on {path} (need {min_gb} GB)")


def _tcp_probe(host: str, port: int, timeout: float = 5.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def network_hosts(distro: str = "", family: str | None = None) -> tuple[Host, ...]:
    """The hosts to try, in order: an unknown distribution has only the fallback."""
    own = DISTRO_HOSTS.get(distro) or DISTRO_HOSTS.get(family or "")
    return (own, FALLBACK_HOST) if own else (FALLBACK_HOST,)


def check_network(
    probe: Callable[[str, int], bool] = _tcp_probe, required: bool = True, hosts: tuple[Host, ...] = (FALLBACK_HOST,)
) -> CheckResult:
    for host, port in hosts:
        if probe(host, port):
            return CheckResult("network", True, f"reached {host}:{port}", fatal=required)
    return CheckResult("network", False, "no network: none of the probe hosts answered", fatal=required)


def check_sudo(runner: CommandRunner) -> CheckResult:
    if runner.which("sudo") is None:
        return CheckResult("sudo", False, "sudo is not installed")
    if runner.run(["sudo", "-n", "true"], mutating=False, timeout=15).ok:
        return CheckResult("sudo", True, "sudo available (cached credentials)")
    # interactive: sudo itself asks for the password on the terminal; FAI_LinOP never sees or stores it
    res = runner.run(["sudo", "-v"], mutating=False, timeout=SUDO_TIMEOUT)
    if res.ok:
        return CheckResult("sudo", True, "sudo available")
    if res.timed_out:  # v4.1.1 204: say why, not a generic "failed"
        return CheckResult("sudo", False, f"sudo: no password entered within {round(SUDO_TIMEOUT)} s")
    return CheckResult("sudo", False, "sudo authentication failed or not permitted for this user")


def _download(
    url: str, timeout: float = 15.0, total_limit: float = 60.0, opener: Callable = urllib.request.urlopen
) -> int:
    """Bytes downloaded; ``timeout`` is per read, ``total_limit`` bounds the whole download (v4.1.2 104).

    Sends ``User-Agent: linop/<version>`` (no personal data): Cloudflare answers the default
    ``Python-urllib/3.x`` agent with HTTP 403 (v4.2.0 #2).
    """
    deadline = time.monotonic() + total_limit
    request = urllib.request.Request(url, headers={"User-Agent": f"linop/{__version__}"})
    with opener(request, timeout=timeout) as resp:  # noqa: S310 - fixed https URL
        total = 0
        for chunk in iter(lambda: resp.read(65536), b""):
            total += len(chunk)
            if time.monotonic() > deadline:
                break
        return total


def speed_test(
    fetch: Callable[[str], int] = _download, clock: Callable[[], float] = time.monotonic
) -> CheckResult:
    """Informational download speed (never fatal); warns below 500 KiB/s."""
    start = clock()
    try:
        size = fetch(SPEED_URL)
    except urllib.error.HTTPError as exc:  # the server refused: not this machine's network speed
        return CheckResult("speed", False, f"speed test unavailable (HTTP {exc.code})", fatal=False)
    except (OSError, HTTPException) as exc:  # IncompleteRead is not an OSError
        return CheckResult("speed", False, f"speed test failed: {exc}", fatal=False)
    elapsed = max(clock() - start, 1e-6)
    kib_s = size / 1024 / elapsed
    if kib_s < SLOW_KIB_S:
        return CheckResult("speed", False, f"slow connection: {kib_s:.0f} KiB/s (< {SLOW_KIB_S})", fatal=False)
    return CheckResult("speed", True, f"{kib_s:.0f} KiB/s", fatal=False)


class Preflight:
    """Runs the checks once per run; the flow decides when (first mutating module)."""

    def __init__(
        self,
        runner: CommandRunner,
        log: RunLog,
        *,
        disk: Callable[[], CheckResult] = check_disk,
        network: Callable[..., CheckResult] | None = None,
        sudo: Callable[[CommandRunner], CheckResult] = check_sudo,
        speed: Callable[[], CheckResult] | None = speed_test,
        hosts: tuple[Host, ...] = (FALLBACK_HOST,),  # network_hosts(): what the default network check tries
    ) -> None:
        self.runner = runner
        self.log = log
        self._disk, self._sudo, self._speed = disk, sudo, speed
        self._network = network or partial(check_network, hosts=hosts)
        self.done = False
        self.results: list[CheckResult] = []

    def run(self, *, needs_network: bool) -> list[CheckResult]:
        if self.done:
            return self.results
        results = [self._disk(), self._network(required=needs_network), self._sudo(self.runner)]
        if needs_network and results[1].ok and self._speed is not None:
            results.append(self._speed())
        self.results, self.done = results, True
        # ONE line "✓ preflight" (owner 2026-12-13, v4.3.2 K-3): a passed check (the speed included) only with -v
        # and in the log file; a warning or an error is always shown
        for r in results:
            if r.ok:
                self.log.debug(f"preflight {r.name}: {r.detail}")
            elif r.fatal:
                self.log.error(f"preflight {r.name}: {r.detail}")
            else:
                self.log.warning(f"preflight {r.name}: {r.detail}")
        failed = [r for r in results if not r.ok and r.fatal]
        if failed:
            raise PreflightFailed("preflight failed: " + "; ".join(f"{r.name}: {r.detail}" for r in failed))
        self.log.success("preflight")
        return results
