"""Read-only optimisation reports (OPT-010): boot / service review, network diagnostics, storage health, memory.

Each report is one plan line; at apply it runs its queries (``mutating=False``, also in a dry run), prints ONE
row (v4.3.2 K-2: the 2–3 numbers that matter; owner 2026-12-13: label + value, ``Boot      33.8s · 0 failed``,
worded to fit 60 columns — ``RunLog.row``) and writes the full output to the log file; after the last report of
a plan (the reviews of ``debloat/review.py`` included) ONE row names the log file. ``-v`` prints the long summary
and the output. A failed query is part of the summary, never a module failure, and nothing is changed: no service is
disabled, no cache dropped, no "RAM cleaner" (brief phase 9).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from fai_linop.core.module import Context
from fai_linop.core.runner import failure_reason
from fai_linop.dotfiles.diff import home_path
from fai_linop.optimize.base import sys_path
from fai_linop.optimize.catalog import Item
from fai_linop.security.base import Outcome, Step

# (long summary: journal + -v, output lines: log file + -v, short value: the row on the default screen)
Report = Callable[[Context], tuple[str, list[str], str]]
DNS_PROBE = "example.org"


def nonempty(text: str) -> list[str]:
    return [line.rstrip() for line in text.splitlines() if line.strip()]


@dataclass
class ReportGroup:
    """The report steps of one plan: the last one to run names the log file, once (v4.3.2 K-2)."""

    total: int = 0
    done: int = 0

    def finished(self, ctx: Context) -> None:
        """One report has printed its row; after the last one the log file row — a path to copy, never cut."""
        self.done += 1
        if self.done == self.total:
            path = getattr(ctx.log, "path", None)
            where = home_path(path) if path else "in the log file"
            ctx.log.row("log", where, f"Full report output: {where}", cut=False, quiet=True)


def seconds(took: str) -> str:
    """A systemd time with one decimal: ``33.765s`` -> ``33.8s``, ``1min 2.345s`` -> ``1min 2.3s``."""
    return re.sub(r"\d+\.\d+(?=s\b)", lambda m: f"{float(m.group()):.1f}".removesuffix(".0"), took)


def gib(mib: int) -> str:
    """MiB as GiB with one decimal: 24814 -> ``24.2``, 16383 -> ``16``."""
    return f"{mib / 1024:.1f}".removesuffix(".0")


def report_step(step_id: str, item: Item, report: Report, group: ReportGroup | None = None) -> Step:
    group = group if group is not None else ReportGroup()
    group.total += 1

    def run(ctx: Context, step: Step) -> Outcome:
        summary, output, short = report(ctx)
        ctx.log.record("info", f"{step_id} report", output=output[:2000])
        ctx.log.row(item.id.capitalize(), short, f"{item.title}: {summary}")  # Boot · Network · Disk · Memory
        if ctx.verbose:
            for line in output:
                ctx.log.info(f"  {line}")
        group.finished(ctx)
        return Outcome(True, summary, {"findings": summary})

    return Step(step_id, f"{item.title} (read-only)", kind="report", reversible=True, mutating=False, run=run,
                details=item.explain())


# ------------------------------------------------------------------ boot / services
def boot_report(ctx: Context) -> tuple[str, list[str], str]:
    run = ctx.runner.run
    time = run(["systemd-analyze", "time", "--no-pager"], mutating=False)
    if not time.ok:
        text = f"systemd-analyze is not available here ({failure_reason(time)})"
        return text, [], "systemd-analyze not available"
    blame = nonempty(run(["systemd-analyze", "blame", "--no-pager"], mutating=False).stdout)
    failed = nonempty(run(["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"], mutating=False).stdout)
    first = nonempty(time.stdout)[:1]
    total = re.search(r"=\s*(.+)$", first[0]) if first else None
    took = total.group(1).strip() if total else "time unknown"
    slowest = ", ".join(" ".join(line.split()[::-1]) for line in blame[:3])
    summary = f"boot {took}; {len(failed)} failed unit(s)" + (f"; slowest: {slowest}" if slowest else "")
    output = first + ["slowest units:"] + blame[:15] + ["failed units:"] + (failed or ["none"])
    return summary, output, f"{seconds(took)} · {len(failed)} failed"


# ------------------------------------------------------------------ network
def network_report(ctx: Context) -> tuple[str, list[str], str]:
    run = ctx.runner.run
    addr = run(["ip", "-brief", "address"], mutating=False)
    if not addr.ok:
        text = f"ip (iproute2) failed ({failure_reason(addr)})"
        return text, [], text
    links = nonempty(addr.stdout)
    up = [line for line in links if len(line.split()) > 1 and line.split()[1] == "UP" and not line.startswith("lo")]
    route = nonempty(run(["ip", "route", "show", "default"], mutating=False).stdout)
    dns = run(["getent", "hosts", DNS_PROBE], mutating=False)
    dns_ok = dns.ok and dns.stdout.strip()
    summary = (f"{len(up)} interface(s) up, default route: {'yes' if route else 'NO'}, "
               f"DNS: {'ok' if dns_ok else 'FAILED'}")
    short = f"{len(up)} up · route {'ok' if route else 'NO'} · DNS {'ok' if dns_ok else 'FAILED'}"
    return summary, links + ["default route:"] + (route or ["none"]) + [f"DNS {DNS_PROBE}: {dns.stdout.strip() or 'no answer'}"], short


# ------------------------------------------------------------------ storage
def disk_report(ctx: Context) -> tuple[str, list[str], str]:
    run = ctx.runner.run
    listing = run(["lsblk", "-dn", "-o", "NAME,TYPE"], mutating=False)
    disks = [line.split()[0] for line in nonempty(listing.stdout) if len(line.split()) > 1 and line.split()[1] == "disk"
             and not line.split()[0].startswith(("zram", "loop"))]
    results: list[str] = []
    health: list[str] = []
    for disk in disks:
        res = run(["smartctl", "-H", f"/dev/{disk}"], sudo=True, mutating=False)
        m = re.search(r"(?:overall-health self-assessment test result|SMART Health Status):\s*(\S+)", res.stdout)
        health.append(m.group(1) if m else "no answer")
        results.append(f"{disk}: {m.group(1) if m else 'no SMART health answer (exit code ' + str(res.returncode) + ')'}")
    usage = nonempty(run(["df", "-h", "--output=pcent,avail", "/"], mutating=False).stdout)[1:]
    fields = usage[0].split() if usage else []
    root = f"; root file system {fields[0]} used, {fields[1]} free" if len(fields) > 1 else ""
    summary = ("; ".join(results) or "no disks found by lsblk") + root
    if len(disks) == 1:
        disks_text = f"{disks[0]} {health[0]}"
    elif disks:
        passed = sum(h in ("PASSED", "OK") for h in health)
        disks_text = f"{passed}/{len(disks)} disks healthy"
    else:
        disks_text = "no disks found"
    short = disks_text + (f" · / {fields[0]} used" if len(fields) > 1 else "")
    return summary, results + usage, short


# ------------------------------------------------------------------ memory
def meminfo(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in text.splitlines():
        m = re.match(r"^(\w+):\s+(\d+)\s*kB", line)
        if m:
            out[m.group(1)] = int(m.group(2)) // 1024  # MiB
    return out


def memory_report(ctx: Context) -> tuple[str, list[str], str]:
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
        short = (f"{gib(info.get('MemAvailable', 0))} / {gib(info.get('MemTotal', 0))} GiB free · "
                 f"swap {gib(used_swap)} / {gib(info.get('SwapTotal', 0))} GiB")
    else:
        summary = short = "/proc/meminfo not readable"
    return summary + (f"; largest: {biggest}" if biggest else ""), swaps + top, short
