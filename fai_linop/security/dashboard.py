"""Security dashboard (SEC-002) and the read-only security summary of ``linop check`` (SEC-020).

Dashboard: one rich table of the security tools by category — what each does (data/packages.toml description) and
whether it is installed here, or why it is not available (v2.5 printed a fixed table of six tools). Shown after the
tools module and with ``linop check -v``.

Summary: firewall, sysctl hardening, sshd, OpenSnitch, USBGuard and BlackArch as they are NOW. Read-only and without
sudo (``systemctl is-active``, ``sysctl -n``, files the user may read), so ``linop check`` never prompts.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich.markup import escape
from rich.table import Table

from fai_linop.apps.catalog import dedupe
from fai_linop.core.module import Context
from fai_linop.fonts.manager import package_manager
from fai_linop.package.pacman import blackarch_enabled
from fai_linop.security.base import family, first_active, is_active, sys_path
from fai_linop.security.firewall import SSH_UNITS, select_firewall
from fai_linop.security.hardening import SYSCTL_FILE, SYSCTL_KEYS
from fai_linop.security.ssh import DROPIN


@dataclass(frozen=True)
class ToolRow:
    category: str
    tool: str
    function: str
    status: str
    installed: bool = False


@dataclass(frozen=True)
class StateRow:
    item: str
    state: str
    good: bool | None = None  # True hardened / False not / None not applicable


def tool_rows(ctx: Context, categories: Mapping[str, Any]) -> list[ToolRow]:
    """Every tool of every category with its install state (read-only package queries)."""
    pm = package_manager(ctx)
    ids = dedupe(t for c in categories.values() for t in c.tools)
    res = {r.id: r for r in pm.resolve(ids)}
    native = [r.name for r in res.values() if r.method in ("repo", "aur", "ppa", "copr")]
    have = pm.native.installed(native) if native else set()
    flats = [r.name for r in res.values() if r.method == "flatpak"]
    have_flat = pm.flatpak.installed(flats) if flats and pm.flatpak.present() else set()
    rows = []
    for cat in categories.values():
        for tool in cat.tools:
            r = res[tool]
            pkg = pm.catalog.packages.get(tool)
            function = pkg.description if pkg is not None else ""
            if r.method in ("unavailable", "unknown"):
                rows.append(ToolRow(cat.name, tool, function, f"not available here ({r.reason})"))
            elif r.name in (have_flat if r.method == "flatpak" else have):
                rows.append(ToolRow(cat.name, tool, function, "installed", True))
            else:
                rows.append(ToolRow(cat.name, tool, function, "not installed"))
    return rows


def show_dashboard(ctx: Context, categories: Mapping[str, Any]) -> list[ToolRow]:
    rows = tool_rows(ctx, categories)
    table = Table(title="Security tools")
    for column in ("Category", "Tool", "Function", "Status"):
        table.add_column(column)
    for row in rows:
        style = "green" if row.installed else "dim"
        table.add_row(escape(row.category), escape(row.tool), escape(row.function), f"[{style}]{escape(row.status)}[/]")
    ctx.log.console.print(table)
    ctx.log.record("info", "security dashboard", rows=[r.__dict__ for r in rows])
    return rows


# ===================================================================== check summary (SEC-020)
def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def proc_values(ctx: Context) -> dict[str, str | None]:
    """Kernel values from /proc/sys (no command runs); None = not on this kernel / not readable."""
    out: dict[str, str | None] = {}
    for key, _ in SYSCTL_KEYS:
        text = _read(sys_path(ctx, "/proc/sys/" + key.replace(".", "/")))
        out[key] = " ".join(text.split()) if text is not None else None
    return out


def summary_rows(ctx: Context) -> list[StateRow]:
    runner = ctx.runner
    fam = family(ctx)
    rows: list[StateRow] = []

    fw = select_firewall(fam, runner)
    if fw is None:
        rows.append(StateRow("Firewall", "unknown distribution family: no provider"))
    else:
        text = fw.summary(runner, _read(sys_path(ctx, "/etc/ufw/ufw.conf")))
        rows.append(StateRow("Firewall", text, "enabled" in text or text.endswith(" active")))

    path = sys_path(ctx, SYSCTL_FILE)
    live = proc_values(ctx)
    known = [(k, v) for k, v in SYSCTL_KEYS if live.get(k) is not None]
    good = sum(1 for k, v in known if live[k] == v)
    present = "present" if path.is_file() else "absent"
    rows.append(StateRow("sysctl hardening", f"{SYSCTL_FILE} {present}; {good}/{len(known)} keys hardened",
                         path.is_file() and good == len(known)))

    if runner.which("sshd") is None and not sys_path(ctx, "/usr/sbin/sshd").exists():
        rows.append(StateRow("SSH server", "not installed"))
    else:
        unit = first_active(runner, SSH_UNITS)
        dropin = sys_path(ctx, DROPIN)
        text = _read(dropin)
        if not dropin.is_file():
            conf = "no FAI_LinOP drop-in"
        elif text is None:
            conf = "drop-in present (not readable without sudo)"
        else:
            settings = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
            conf = "drop-in: " + (", ".join(settings) or "empty")
        rows.append(StateRow("SSH server", f"{unit or 'sshd'} {'active' if unit else 'inactive'}; {conf}",
                             dropin.is_file()))

    for item, program, unit in (("OpenSnitch", "opensnitchd", "opensnitchd"), ("USBGuard", "usbguard", "usbguard")):
        if runner.which(program) is None:
            rows.append(StateRow(item, "not installed"))
        else:
            active = is_active(runner, unit)
            rows.append(StateRow(item, f"{unit} {'active' if active else 'inactive'}", active))

    if fam == "arch":
        conf = _read(sys_path(ctx, "/etc/pacman.conf")) or ""
        on = blackarch_enabled(conf)
        rows.append(StateRow("BlackArch", "repository active" if on else "repository not enabled"))
    return rows


def show_summary(ctx: Context) -> list[StateRow]:
    rows = summary_rows(ctx)
    table = Table(title="Security (read-only)")
    table.add_column("Item")
    table.add_column("State")
    for row in rows:
        style = {True: "green", False: "yellow", None: ""}[row.good]
        state = escape(row.state)
        table.add_row(escape(row.item), f"[{style}]{state}[/]" if style else state)
    ctx.log.console.print(table)
    ctx.log.record("info", "security summary", rows=[r.__dict__ for r in rows])
    return rows
