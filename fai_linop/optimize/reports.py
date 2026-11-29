"""Read-only optimisation reports (OPT-010): boot / service review, network diagnostics, storage health, memory.

Each report is one plan line; at apply it runs its queries (``mutating=False``, also in a dry run), prints ONE
summary line and writes the full output to the log file. A failed query is part of the summary, never a module
failure, and nothing is changed: no service is disabled, no cache dropped, no "RAM cleaner" (brief phase 9).
"""

from __future__ import annotations

import re
from collections.abc import Callable

from fai_linop.core.module import Context
from fai_linop.optimize.base import sys_path
from fai_linop.optimize.catalog import Item
from fai_linop.security.base import Outcome, Step

Report = Callable[[Context], tuple[str, list[str]]]
DNS_PROBE = "example.org"


def nonempty(text: str) -> list[str]:
    return [line.rstrip() for line in text.splitlines() if line.strip()]


def report_step(step_id: str, item: Item, report: Report) -> Step:
    def run(ctx: Context, step: Step) -> Outcome:
        summary, output = report(ctx)
        ctx.log.record("info", f"{step_id} report", output=output[:2000])
        ctx.log.info(f"{item.title}: {summary} (full output in the log)")
        if ctx.verbose:
            for line in output:
                ctx.log.info(f"  {line}")
        return Outcome(True, summary, {"findings": summary})

    return Step(step_id, f"{item.title} (read-only)", kind="report", reversible=True, mutating=False, run=run,
                details=item.explain())


# ------------------------------------------------------------------ boot / services
def boot_report(ctx: Context) -> tuple[str, list[str]]:
    run = ctx.runner.run
    time = run(["systemd-analyze", "time", "--no-pager"], mutating=False)
    if not time.ok:
        return f"systemd-analyze is not available here (exit code {time.returncode})", []
    blame = nonempty(run(["systemd-analyze", "blame", "--no-pager"], mutating=False).stdout)
    failed = nonempty(run(["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"], mutating=False).stdout)
    first = nonempty(time.stdout)[:1]
    total = re.search(r"=\s*(.+)$", first[0]) if first else None
    slowest = ", ".join(" ".join(line.split()[::-1]) for line in blame[:3])
    summary = (f"boot {total.group(1).strip() if total else 'time unknown'}; {len(failed)} failed unit(s)"
               + (f"; slowest: {slowest}" if slowest else ""))
    output = first + ["slowest units:"] + blame[:15] + ["failed units:"] + (failed or ["none"])
    return summary, output


# ------------------------------------------------------------------ network
def network_report(ctx: Context) -> tuple[str, list[str]]:
    run = ctx.runner.run
    addr = run(["ip", "-brief", "address"], mutating=False)
    if not addr.ok:
        return f"ip (iproute2) failed (exit code {addr.returncode})", []
    links = nonempty(addr.stdout)
    up = [line for line in links if len(line.split()) > 1 and line.split()[1] == "UP" and not line.startswith("lo")]
    route = nonempty(run(["ip", "route", "show", "default"], mutating=False).stdout)
    dns = run(["getent", "hosts", DNS_PROBE], mutating=False)
    summary = (f"{len(up)} interface(s) up, default route: {'yes' if route else 'NO'}, "
               f"DNS: {'ok' if dns.ok and dns.stdout.strip() else 'FAILED'}")
    return summary, links + ["default route:"] + (route or ["none"]) + [f"DNS {DNS_PROBE}: {dns.stdout.strip() or 'no answer'}"]


# ------------------------------------------------------------------ storage
def disk_report(ctx: Context) -> tuple[str, list[str]]:
    run = ctx.runner.run
    listing = run(["lsblk", "-dn", "-o", "NAME,TYPE"], mutating=False)
    disks = [line.split()[0] for line in nonempty(listing.stdout) if len(line.split()) > 1 and line.split()[1] == "disk"
             and not line.split()[0].startswith(("zram", "loop"))]
    results: list[str] = []
    for disk in disks:
        res = run(["smartctl", "-H", f"/dev/{disk}"], sudo=True, mutating=False)
        m = re.search(r"(?:overall-health self-assessment test result|SMART Health Status):\s*(\S+)", res.stdout)
        results.append(f"{disk}: {m.group(1) if m else 'no SMART health answer (exit code ' + str(res.returncode) + ')'}")
    usage = nonempty(run(["df", "-h", "--output=pcent,avail", "/"], mutating=False).stdout)[1:]
    root = f"; root file system {usage[0].split()[0]} used, {usage[0].split()[1]} free" if usage and len(usage[0].split()) > 1 else ""
    summary = ("; ".join(results) or "no disks found by lsblk") + root
    return summary, results + usage


# ------------------------------------------------------------------ memory
def meminfo(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in text.splitlines():
        m = re.match(r"^(\w+):\s+(\d+)\s*kB", line)
        if m:
            out[m.group(1)] = int(m.group(2)) // 1024  # MiB
    return out


def memory_report(ctx: Context) -> tuple[str, list[str]]:
    path = sys_path(ctx, "/proc/meminfo")
    info = meminfo(path.read_text(encoding="utf-8")) if path.is_file() else {}
    swaps = nonempty(ctx.runner.run(["swapon", "--show", "--noheadings"], mutating=False).stdout)
    top = nonempty(ctx.runner.run(["ps", "-eo", "comm,rss", "--sort=-rss", "--no-headers"], mutating=False).stdout)[:5]
    biggest = ", ".join(f"{p.split()[0]} {int(p.split()[1]) // 1024} MiB" for p in top
                        if len(p.split()) == 2 and p.split()[1].isdigit())
    if info:
        used_swap = info.get("SwapTotal", 0) - info.get("SwapFree", 0)
        summary = (f"RAM {info.get('MemTotal', 0)} MiB, available {info.get('MemAvailable', 0)} MiB; swap "
                   f"{used_swap}/{info.get('SwapTotal', 0)} MiB used ({len(swaps)} device(s), "
                   f"ZRAM {'yes' if any('zram' in s for s in swaps) else 'no'})")
    else:
        summary = "/proc/meminfo not readable"
    return summary + (f"; largest: {biggest}" if biggest else ""), swaps + top
