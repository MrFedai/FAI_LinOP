"""Coloured output (SYS-029): plan summaries and the final run summary (SYS-030).

Short by default (one line per action, D30), and every summary line is ONE terminal line, cut with "…" (v4.3.2);
``-v`` adds details (package names), tables and the full text. A file diff is one line per file
(``~/.zshrc: +3 −7 lines``, K-1), the full diff with ``-v`` and always in the log file (D10). Everything printed also
goes to the log file through ``RunLog``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from rich.markup import escape
from rich.table import Table

from fai_linop import DISPLAY_NAME, __version__
from fai_linop.core.flow import MARKS, overwrite_target, result_note
from fai_linop.core.log import FULL_DIFF_HINT, NOTE_PREFIX, RunLog, needs_attention, plain, print_line, short_note
from fai_linop.core.module import Action, Module, ModuleResult, Plan
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED
from fai_linop.detect.system import SystemInfo
from fai_linop.dotfiles.diff import stat_text
from fai_linop.ui.keys import detail_text
from fai_linop.ui.progress import row_line

PARTIAL = "partial"
STATUS_STYLE = {"completed": "green", "skipped": "yellow", "failed": "bold red", "partial": "yellow"}
ROLLBACK_NOTE = re.compile(r"\bnot rolled back automatically\b")  # "package installs are not rolled back …"
REMOVAL_LIST = re.compile(r"\bto remove: ")  # "packages to remove: a b c" (linop reset)
SHORT_DIFF_MAX_KEYS = 10  # dconf: more changed keys than this → no key list by default (owner 2026-12-13, v4.3.2)
ROLLBACK_FOOTNOTE ="Installed packages are not rolled back automatically; linop rollback restores files."
SUPPORT_STYLE = {"supported": "green", "experimental": "yellow", "unknown": "bold red"}


def system_facts(info: SystemInfo) -> list[tuple[str, str, str]]:
    """(label, value, status) rows of the brief §8 header; status "" when there is nothing to judge."""
    d, pm, s, gpus = info.distribution, info.package_manager, info.session, info.gpus
    if pm.consistent:
        pm_value, pm_status = pm.name, "ok"
    elif pm.expected:
        pm_value, pm_status = ", ".join(pm.present) or "none found", f"{pm.expected} missing"
    else:
        pm_value, pm_status = ", ".join(pm.present) or "none found", "no provider for this distribution"
    session = s.session_type if not s.remote or s.session_type == "ssh" else f"{s.session_type} over SSH"
    gpu_value = "; ".join(g.label for g in gpus.devices) or "none detected"
    nvidia = [g for g in gpus.devices if g.vendor == "nvidia"]
    gpu_status = ""
    if nvidia:
        gpu_status = "NVIDIA open modules ok" if all(g.nvidia_open_capable for g in nvidia) else \
            "NVIDIA older than Turing: open modules unsupported"
    connected = list(info.monitors)
    mon_value = "; ".join(m.label for m in connected) or "none detected"
    mon_status = f"{len(connected)} connected" if connected else ""
    return [
        ("Operating System", d.display_name, d.tier if d.tier == "supported" else f"{d.tier}: {d.reason}"),
        ("Version", d.version or "unknown", ""),
        ("Desktop", s.desktop_name, s.desktop_support if s.desktop else ""),
        ("Session", session, ""),
        ("Package Manager", pm_value, pm_status),
        ("GPU", gpu_value, gpu_status),
        ("Monitors", mon_value, mon_status),
    ]


def system_line(info: SystemInfo) -> str:
    """The one-line header (v4.3.2): ``Ubuntu 26.04 · GNOME (Wayland) · apt``. A missing package manager stays on
    the line (``apt missing``); GPU and monitors only with -v and in `linop check`."""
    d, pm, s = info.distribution, info.package_manager, info.session
    system = f"{d.display_name} {d.version}" if d.version and d.version not in d.display_name else d.display_name
    session = {"x11": "X11", "tty": "TTY", "ssh": "SSH"}.get(s.session_type, s.session_type.capitalize())
    if s.remote and s.session_type != "ssh":
        session += " over SSH"
    desktop = f"{s.desktop_name if s.desktop else 'no desktop'} ({session})"
    if pm.consistent:
        manager = pm.name
    elif pm.expected:
        manager = f"{pm.expected} missing"
    else:
        manager = "no package manager"
    return " · ".join((system, desktop, manager))


def system_details(info: SystemInfo) -> list[tuple[str, str]]:
    """Extra rows for -v."""
    d, h, s, v = info.distribution, info.hardware, info.session, info.virtualisation
    rows = [
        ("ID / ID_LIKE", f"{d.id or '-'} / {' '.join(d.id_like) or '-'}"),
        ("Family", d.family or "unknown"),
        ("os-release", d.source or "not found"),
        ("Architecture", h.architecture or "unknown"),
        ("Kernel", h.kernel or "unknown"),
        ("CPU", f"{h.cpu_model or 'unknown'}" + (f" ({h.cpu_threads} threads)" if h.cpu_threads else "")),
        ("Memory", h.memory_text),
        ("Storage (/)", h.storage_text),
        ("Display server", s.display_server or "none"),
        ("D-Bus session", "yes" if s.dbus else "no"),
        ("Virtualisation", v.summary),
    ]
    rows += [("  evidence", e) for e in v.evidence]
    if info.gpus.nvidia_driver:
        rows.append(("NVIDIA driver", f"{info.gpus.nvidia_driver} ({info.gpus.nvidia_module or 'unknown'} module)"))
    for g in info.gpus.devices:
        rows.append((f"  GPU {g.slot}", f"{g.pci_id}" + (" boot VGA" if g.boot_vga else "")))
    for m in info.monitors:
        modes = ", ".join(mode.text for mode in m.edid.modes[:8]) if m.edid else ", ".join(m.kernel_modes[:8])
        rows.append((f"  Monitor {m.connector}", f"{m.identity_text}; modes: {modes or 'none'}"))
        rows += [(f"  Monitor {m.connector}", f"problem: {p}") for p in m.problems]
    return rows


def changes(plan: Plan) -> int:
    """Actions that change something: read-only reports are not counted (v4.1.1 405)."""
    return sum(a.kind != "report" for a in plan.actions)


def plan_count(plan: Plan) -> str:
    """"6 change(s), 3 report(s)"; a side that is zero is left out."""
    changed = changes(plan)
    reports = len(plan.actions) - changed
    parts = [f"{changed} change(s)"] if changed or not reports else []
    if reports:
        parts.append(f"{reports} report(s)")
    return ", ".join(parts)


def action_key(action: Action) -> tuple[str, ...] | None:
    """What makes two actions "the same" in one summary: the same target written with the same diff, or the
    same description with the same command. None = never merged (removals, ONE-WAY steps, anything else)."""
    if action.one_way or action.removes:
        return None
    target = overwrite_target(action)
    if target or action.diff:
        return ("file", target, action.diff or "")
    if action.argv:
        return ("cmd", action.description, *action.argv)
    return None


def unseen_actions(plan: Plan, seen: set[tuple[str, ...]]) -> list[Action]:
    """The plan's actions not yet shown for an earlier module; records the new ones in ``seen``.
    Display only: the plan itself is never changed (applying an identical second write is already empty)."""
    visible: list[Action] = []
    for action in plan.actions:
        key = action_key(action)
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        visible.append(action)
    return visible


class Reporter:
    def __init__(self, log: RunLog) -> None:
        self.log = log
        self.console = log.console
        self._short_diffs = False  # a file diff was shown as one line (show_plans prints the -v hint once)
        self.titles: dict[str, str] = {}  # module id -> title, for the failed lines of the final report

    def header(self) -> None:
        self.log.record("info", f"{DISPLAY_NAME} {__version__}")
        self.console.print(f"[bold cyan]{DISPLAY_NAME}[/] [dim]{__version__}[/]")

    def system_header(self, info: SystemInfo) -> None:
        """Brief §8 header above the menu (SYS-014): ONE line by default (v4.3.2); -v one line per fact (GPU,
        monitors too). The log file always gets every fact."""
        self.log.record("info", "system", **{label: value for label, value, _ in system_facts(info)},
                        support=info.support)
        if self.verbose:
            for label, value, _ in system_facts(info):
                self.console.print(f"{label}: {escape(value)}", highlight=False)
        else:
            print_line(self.console, self.log.masker.mask(system_line(info)))
        if info.support != "supported":
            self.log.warning(f"Support level: {info.support} — {info.distribution.reason}")
        if info.virtualisation.live:
            self.log.warning("Live system detected: every change is lost at the next reboot.")

    def compatibility(self, info: SystemInfo, verbose: bool) -> None:
        """`linop check` (SYS-019): the §8 facts with a status column; -v adds hardware and evidence rows."""
        table = Table(title="Compatibility")
        table.add_column("Item")
        table.add_column("Detected")
        table.add_column("Status")
        for label, value, status in system_facts(info):
            table.add_row(label, escape(value), escape(status))
            self.log.record("info", "check", item=label, value=value, status=status)
        details = system_details(info)
        for label, value in details:
            self.log.record("debug", "check detail", item=label, value=value)
        if verbose:
            for label, value in details:
                table.add_row(f"[dim]{escape(label)}[/]", escape(value), "")
        self.console.print(table)
        style = SUPPORT_STYLE.get(info.support, "")
        self.console.print(f"Support level: [{style}]{info.support}[/]", highlight=False)
        self.log.record("info", "support", support=info.support, reason=info.distribution.reason)
        if info.support == "unknown":
            self.log.warning("Unknown distribution: modules that install packages are unavailable here; "
                             "read-only checks still work.")
        if info.virtualisation.live:
            self.log.warning("Live system detected: every change is lost at the next reboot.")
        if info.virtualisation.container or info.virtualisation.vm:
            self.log.info(f"Running in a {info.virtualisation.summary}: hardware, GPU, monitor and desktop "
                          "results do not describe a physical machine.")
        for problem in info.problems:
            self.log.warning(problem)

    def show_plan(self, module: Module, plan: Plan, verbose: bool,
                  actions: Sequence[Action] | None = None) -> None:
        """``actions``: the subset to show (``show_plans`` drops what an earlier module already showed)."""
        self.titles[module.id] = module.title
        shown = plan.actions if actions is None else list(actions)
        if plan.actions and not shown:
            count = "no new changes (shown above)"
        elif actions is None:
            count = plan_count(plan)
        else:
            count = plan_count(Plan(plan.module_id, shown))
        self.log.record("info", f"{module.title}: {count}")
        head = f"[*] {self.log.masker.mask(module.title)}: {count}"
        if self.verbose:
            self.console.print(head, style="bold green", markup=False, highlight=False)
        else:
            print_line(self.console, head, "bold green")
        reports = [a for a in shown if a.kind == "report" and not a.one_way]
        if len(reports) > 1 and not self.verbose:  # read-only steps: ONE line, their names with -v (v4.3.2)
            self.log.record("info", f"  • {len(reports)} read-only reports",
                            actions=[a.id for a in reports], names=[a.description for a in reports])
            print_line(self.console, f"  • {len(reports)} read-only reports")
            shown = [a for a in shown if a not in reports]
        for action in shown:
            marks = []
            if action.one_way:
                marks.append("ONE-WAY, not covered by rollback")  # D16
            if action.needs_reboot:
                marks.append("reboot")
            if action.sudo:
                marks.append("sudo")
            suffix = f" ({', '.join(marks)})" if marks else ""
            line = f"  • {action.description}{suffix}"
            # one line per action the user sees (D30), never wrapped (v4.3.2): a helper step (restart, reload,
            # chmod) only with -v
            if action.helper and not action.one_way:
                self.log.debug(line, action=action.id, kind=action.kind)
            else:
                self.log.info(line, one_line=True, action=action.id, kind=action.kind)
            for detail in action.details:
                self.log.debug(f"      {detail}")
            if action.diff:  # the log file always gets the full diff (D10)
                self.log.record("info", f"diff for {action.id}", diff=action.diff)
                self.diff(action)
        for note in plan.notes:
            self.note(note)

    def diff(self, action: Action) -> None:
        """A file diff (D10, v4.3.2 K-1): ONE line per file by default (``~/.zshrc: +3 −7 lines``); dconf keys one
        line per key (owner 2026-12-11), none when more than SHORT_DIFF_MAX_KEYS change (owner 2026-12-13: the
        action line already says ``88 of 88 keys change``); the full diff with -v."""
        if not self.verbose:
            if action.diff_short and len(action.diff_short) <= SHORT_DIFF_MAX_KEYS:
                self.short_diff(action.diff_short)
            elif action.diff_short:  # many keys (first run): the action line counts them; the keys with -v (v4.3.2)
                self._short_diffs = True
            else:
                target = overwrite_target(action) or action.id
                print_line(self.console, f"      {self.log.masker.mask(target)}: {stat_text(action.diff or '')}",
                           "yellow")
                self._short_diffs = True
            return
        for line in (action.diff or "").splitlines():
            style = "green" if line.startswith("+") else "red" if line.startswith("-") else "dim"
            self.console.print(f"      {self.log.masker.mask(line)}", style=style, markup=False, highlight=False)

    def short_diff(self, pairs: Sequence[tuple[str, str]]) -> None:
        """One line per changed key: the full line when it fits the terminal, else the compact one, cut with "…"."""
        room = max(20, self.console.width - 7)
        mask = self.log.masker.mask
        for full, compact in pairs:
            line = mask(full) if len(mask(full)) <= room else mask(compact)
            if len(line) > room:
                line = line[:room - 1] + "…"
            self.console.print(f"      {line}", style="yellow", markup=False, highlight=False)

    def note(self, note: str) -> None:
        """Default output: only what the user must know, one line ≤ 100 characters, once per run (v4.1.1 406);
        -v prints every note as written; the log file always has the full text."""
        self.log.record("info", f"note: {note}")
        if self.verbose:
            self.console.print(self.log.masker.mask(f"{NOTE_PREFIX}{note}"), markup=False, highlight=False)
            return
        if REMOVAL_LIST.search(note):  # every name before a removal is confirmed (D19): never cut short
            self.console.print(self.log.masker.mask(f"{NOTE_PREFIX}{plain(note)}"), markup=False, highlight=False)
            return
        short = short_note(note)
        if needs_attention(short) and self.log.once(short):  # one terminal line (v4.3.2): "…" when too wide
            print_line(self.console, self.log.masker.mask(f"{NOTE_PREFIX}{short}"))

    @property
    def verbose(self) -> bool:
        return self.log.verbose

    def show_plans(self, items: Sequence[tuple[Module, Plan]], verbose: bool) -> None:
        if not items:
            self.log.info("No changes planned.")
            return
        seen: set[tuple[str, ...]] = set()
        self._short_diffs = False
        for module, plan in items:  # the same write / command shows once, under the first module (v4.3.0 #6)
            self.show_plan(module, plan, verbose, unseen_actions(plan, seen))
        if self._short_diffs:  # file diffs were one line each: say once where the full diff is
            self.console.print(detail_text(FULL_DIFF_HINT))
        if verbose:
            table = Table(title="Plan")
            table.add_column("Module")
            table.add_column("Changes", justify="right")
            table.add_column("Reversible")
            for module, plan in items:
                rev = "yes" if module.reversible and all(a.reversible for a in plan.actions) else "partial"
                table.add_row(escape(module.title), str(changes(plan)), rev)
            self.console.print(table)

    def show_report(self, results: Sequence[ModuleResult], dry_run: bool) -> None:
        """The end of a run (owner 2026-12-13, v4.3.2 K-3): the apply list already showed every module, so ONE count
        line (``7 done · 1 failed · 1 skipped``) + one line per failed module with its reason. The table only with
        -v, never in a dry run (nothing was done: its "completed 0 0" rows misled). The log file has every result."""
        if not results:
            return
        for r in results:
            self.log.record("info", "result", module=r.module_id, status=r.status, done=r.done, failed=r.failed,
                            messages=r.messages)
        if self.verbose and not dry_run:
            self._result_table(results)
        line = summary_line(results, dry_run)
        if line:
            self.log.record("info", line)
            print_line(self.console, line, "bold")
        for r in results:
            if r.status in (FAILED, PARTIAL):
                title = self.titles.get(r.module_id, r.module_id)
                print_line(self.console, row_line(MARKS[r.status], title,
                                                  self.log.masker.mask(self.log.text(result_note(r))), r.status))
        # the "not rolled back" sentence of every package module becomes one footnote (v4.1.1 406)
        if not dry_run and any(ROLLBACK_NOTE.search(m) for r in results for m in r.messages):
            self.console.print(ROLLBACK_FOOTNOTE, style="dim", markup=False, highlight=False)

    def _result_table(self, results: Sequence[ModuleResult]) -> None:
        table = Table(title="Summary")
        table.add_column("Module")
        table.add_column("Status")
        table.add_column("Done", justify="right")
        table.add_column("Failed", justify="right")
        table.add_column("Notes")
        for r in results:
            style = STATUS_STYLE.get(r.status, "")
            status = escape(r.status)
            messages = [m for m in r.messages if not ROLLBACK_NOTE.search(m)]
            table.add_row(escape(r.module_id), f"[{style}]{status}[/]" if style else status, str(len(r.done)),
                          str(len(r.failed)), escape(self.log.masker.mask(self.log.text("; ".join(messages)))))
        self.console.print(table)


def summary_line(results: Sequence[ModuleResult], dry_run: bool) -> str:
    """``7 done · 1 failed · 1 skipped``; a zero count is left out. A dry run changed nothing: no "done" count."""
    done = sum(r.status == COMPLETED for r in results)
    failed = sum(r.status in (FAILED, PARTIAL) for r in results)
    skipped = sum(r.status == SKIPPED for r in results)
    parts = [] if dry_run else [f"{done} done"]
    parts += [f"{failed} failed"] if failed else []
    parts += [f"{skipped} skipped"] if skipped else []
    return " · ".join(parts)
