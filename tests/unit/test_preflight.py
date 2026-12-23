"""Startup guards (D15 root refusal, D31 Linux only) and preflight checks (SYS-002/003/004/032)."""

from __future__ import annotations

import os
from collections import namedtuple

import pytest

from fai_linop.core import preflight as pf
from fai_linop.core.errors import PreflightFailed, RootRefused, UnsupportedSystem
from fai_linop.core.log import RunLog
from fai_linop.core.runner import FakeRunner
from fai_linop.detect.distro import classify, parse_os_release
from sysroot import OS_RELEASE

Usage = namedtuple("Usage", "total used free")


@pytest.mark.parametrize("system", ["Windows", "Darwin", "FreeBSD", ""])
def test_non_linux_is_refused(system):
    with pytest.raises(UnsupportedSystem, match="Linux only"):
        pf.ensure_linux(system)


def test_non_linux_detected_from_platform(monkeypatch):
    monkeypatch.setattr(pf.platform, "system", lambda: "Darwin")
    with pytest.raises(UnsupportedSystem):
        pf.ensure_linux()
    monkeypatch.setattr(pf.platform, "system", lambda: "Linux")
    pf.ensure_linux()


def test_root_is_refused(monkeypatch):
    with pytest.raises(RootRefused, match="normal user"):
        pf.refuse_root(0)
    pf.refuse_root(1000)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    with pytest.raises(RootRefused):
        pf.refuse_root()


def test_disk_check_threshold():
    gb = 1024**3
    assert pf.check_disk(usage=lambda p: Usage(100 * gb, 0, 25 * gb)).ok
    low = pf.check_disk(usage=lambda p: Usage(100 * gb, 0, 3 * gb))
    assert not low.ok and "need 10 GB" in low.detail and low.fatal


def test_network_check_tries_hosts_in_order():
    seen = []

    def probe(host, port):
        seen.append(host)
        return host == "deb.debian.org"

    hosts = (("archlinux.org", 443), ("deb.debian.org", 443), ("cloudflare.com", 443))
    assert pf.check_network(probe, hosts=hosts).ok and seen == ["archlinux.org", "deb.debian.org"]
    down = pf.check_network(lambda h, p: False, required=False)
    assert not down.ok and not down.fatal


@pytest.mark.parametrize(("release", "own"), [
    ("arch", "archlinux.org"), ("debian-13", "deb.debian.org"), ("ubuntu-26.04", "archive.ubuntu.com"),
    ("fedora", "mirrors.fedoraproject.org"), ("linuxmint", "archive.ubuntu.com"),
    ("endeavouros", "archlinux.org"), ("unknown-opensuse", None),
])
def test_network_check_asks_the_distributions_own_server(release, own):
    """V20: the distribution's own server first, one general fallback, never another distribution's server."""
    distro = classify(parse_os_release((OS_RELEASE / release).read_text(encoding="utf-8")))
    hosts = pf.network_hosts(distro.package_id, distro.family)
    tried = []
    assert not pf.check_network(lambda h, p: tried.append(h), hosts=hosts).ok
    assert tried == ([own] if own else []) + ["cloudflare.com"]
    tried.clear()
    up = pf.check_network(lambda h, p: tried.append(h) or h == "cloudflare.com", hosts=hosts)  # own server down
    assert up.ok and "reached cloudflare.com" in up.detail
    if own:
        tried.clear()
        assert pf.check_network(lambda h, p: tried.append(h) or True, hosts=hosts).ok and tried == [own]


def test_sudo_check_cached_interactive_missing_and_denied():
    cached = FakeRunner(programs={"sudo": "/usr/bin/sudo"})
    assert pf.check_sudo(cached).ok and cached.calls[0].argv == ("sudo", "-n", "true")

    interactive = FakeRunner(programs={"sudo": "/usr/bin/sudo"}).on(["sudo", "-n", "true"], returncode=1)
    assert pf.check_sudo(interactive).ok and interactive.calls[-1].argv == ("sudo", "-v")

    assert not pf.check_sudo(FakeRunner()).ok  # sudo not installed

    denied = FakeRunner(programs={"sudo": "/usr/bin/sudo"}).on(["sudo"], prefix=True, returncode=1)
    assert not pf.check_sudo(denied).ok
    assert all(not c.mutating for c in denied.calls)  # probes, never changes


def test_speed_test_warns_when_slow_and_is_never_fatal():
    ticks = iter([0.0, 10.0])
    slow = pf.speed_test(fetch=lambda url: 1024 * 1024, clock=lambda: next(ticks))  # 102 KiB/s
    assert not slow.ok and not slow.fatal and "slow connection" in slow.detail
    ticks = iter([0.0, 1.0])
    fast = pf.speed_test(fetch=lambda url: 4 * 1024 * 1024, clock=lambda: next(ticks))
    assert fast.ok and "KiB/s" in fast.detail

    def broken(url):
        raise OSError("unreachable")

    assert not pf.speed_test(fetch=broken).fatal


def test_speed_download_sends_linop_user_agent():
    """v4.2.0 #2: Cloudflare answers the default Python-urllib agent with 403."""
    import io

    seen = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout):
        seen["ua"] = request.get_header("User-agent")
        return Resp(b"x" * 1000)

    assert pf._download("https://example.invalid/f", opener=opener) == 1000
    assert seen["ua"].startswith("linop/") and "Python-urllib" not in seen["ua"]


def test_speed_test_http_error_is_unavailable_not_failed():
    import urllib.error

    def refused(url):
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)

    res = pf.speed_test(fetch=refused)
    assert not res.ok and not res.fatal
    assert res.detail == "speed test unavailable (HTTP 403)"


def _preflight(console, **over):
    checks = dict(
        disk=lambda: pf.CheckResult("disk", True, "ok"),
        network=lambda required: pf.CheckResult("network", True, "ok", fatal=required),
        sudo=lambda r: pf.CheckResult("sudo", True, "ok"),
        speed=lambda: pf.CheckResult("speed", False, "slow", fatal=False),
    )
    checks.update(over)
    return pf.Preflight(FakeRunner(), RunLog(console), **checks)


def test_preflight_runs_once_and_warnings_do_not_stop(console):
    p = _preflight(console)
    first = p.run(needs_network=True)
    assert [r.name for r in first] == ["disk", "network", "sudo", "speed"]
    assert p.run(needs_network=True) is first


def test_preflight_network_only_fatal_when_needed(console):
    down = lambda required: pf.CheckResult("network", False, "down", fatal=required)  # noqa: E731
    assert len(_preflight(console, network=down).run(needs_network=False)) == 3
    with pytest.raises(PreflightFailed, match="network"):
        _preflight(console, network=down).run(needs_network=True)
