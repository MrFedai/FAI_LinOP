"""`linop check --report` (v4.7.0): one plain-text file that says what this machine is and how the last real runs ended.

Read-only and local (V23, V31): detection facts, the run journals, the owner's dotfiles and the kernel log of the last
five boots. No plan is built, nothing goes to the network, nothing is sent anywhere. The only thing written is the
report itself: ``~/.local/state/linop/reports/<YYYYMMDD-HHMMSS>.txt`` (0600, its folder 0700); a dry run prints the
text instead. Old reports are never deleted.

The text is made to be shown to somebody else: ``Scrubber`` takes out the user name, the host name, home paths, serial
numbers and network addresses, and the display section (V32) holds only the kind, the code and the count of known
kernel lines — never a kernel line itself (those carry process names and addresses).
"""

from __future__ import annotations

import getpass
import ipaddress
import os
import pwd
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from fai_linop import DISPLAY_NAME, __version__
from fai_linop.core.errors import LinopError
from fai_linop.core.module import Context, Module
from fai_linop.core.registry import Registry
from fai_linop.core.runner import CommandRunner, Result, failure_reason
from fai_linop.core.state import COMPLETED, FAILED, MODULE, SKIPPED, STARTED, private_dir, private_open
from fai_linop.detect import ROOT, read_line, under
from fai_linop.detect.gpu import GPUs
from fai_linop.detect.monitor import Monitor
from fai_linop.detect.system import SystemInfo
from fai_linop.dotfiles.deploy import FILE_DOTFILES, REPO_ROOT, get, inputs_from, plan_deploy, selected
from fai_linop.dotfiles.diff import SAME, stat_text
from fai_linop.recovery.runs import INTERRUPTED, RunInfo, list_runs
from fai_linop.require.resolver import home_of

BOOTS = 5  # this boot and the four before it (V32)
PROBE_TIMEOUT = 30.0
NOT_READABLE = "not readable"
NO_RUN = "no run yet"
REASON_WIDTH = 240
NOT_A_RESULT = ("not chosen", "declined")  # a "no" to the module's question says nothing about the module
OTHER_FLOWS = ("rollback", "reset", "dotfiles")  # their module entries are not an install result

# A login or host name made of such a word identifies nobody, and hiding it would garble the report ("<user> 26.04").
GENERIC = frozenset(("root", "home", "user", "users", "admin", "guest", "live", "linux", "localhost", "pc", "laptop",
                     "desktop", "ubuntu", "debian", "fedora", "arch", "archlinux", "gnome", "kde", "xfce", "linop"))


# ------------------------------------------------------------------ what must not be in the report
_USERINFO = re.compile(r"://[^/@\s]+@")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_UUID = re.compile(r"(?<![0-9a-f])[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?![0-9a-f])", re.I)
_LONG_HEX = re.compile(r"(?<![0-9a-z])[0-9a-f]{32,}(?![0-9a-z])", re.I)  # machine-id, boot id
_MAC = re.compile(r"(?<![0-9a-f:-])(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}(?![0-9a-f:-])", re.I)
_MAC_NAME = re.compile(r"\b(?:en|wl|ww)x[0-9a-f]{12}\b", re.I)  # an interface named after its MAC address
_IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.]*\w)")
_IPV6 = re.compile(r"(?<![\w:.])[0-9a-f]*:[0-9a-f:]*:[0-9a-f.]*(?:%\w+)?(?![\w:])", re.I)
_HOMES = re.compile(r"/(?:var/)?home/[^/\s'\":,;)]+")


def _ipv6(match: re.Match[str]) -> str:
    try:
        ipaddress.IPv6Address(match[0].partition("%")[0])
    except ValueError:  # a clock time, a PCI address …
        return match[0]
    return "<ip>"


@dataclass(frozen=True)
class Scrubber:
    """Takes everything out of a text that names the person, the machine or its network."""

    users: tuple[str, ...] = ()
    hosts: tuple[str, ...] = ()
    homes: tuple[str, ...] = ()
    serials: tuple[str, ...] = ()

    @classmethod
    def of_machine(cls, *, home: Path, root: Path = ROOT, monitors: Iterable[Monitor] = ()) -> Scrubber:
        users = [os.environ.get("USER", ""), os.environ.get("LOGNAME", ""), home.name]
        try:
            users.append(getpass.getuser())
            entry = pwd.getpwuid(os.getuid())
            users += [entry.pw_name, entry.pw_gecos.split(",")[0]]
        except (KeyError, OSError):  # a uid without a passwd entry (container)
            pass
        hosts = [os.uname().nodename, read_line(under(root, "/etc/hostname"))]
        hosts += [h.split(".")[0] for h in hosts]
        serials = [m.edid.serial for m in monitors if m.edid is not None]
        return cls(_names(users), _names(hosts), tuple(dict.fromkeys((str(home), str(home.resolve())))),
                   tuple(s for s in dict.fromkeys(serials) if len(s) > 2))

    def clean(self, text: str) -> str:
        for home in sorted(self.homes, key=len, reverse=True):
            if len(home) > 1:
                text = re.sub(re.escape(home) + r"(?![\w.-])", "~", text)
        text = _HOMES.sub("/home/<user>", text)
        text = _EMAIL.sub("<email>", _USERINFO.sub("://", text))
        for pattern, mark in ((_UUID, "<uuid>"), (_LONG_HEX, "<id>"), (_MAC, "<mac>"), (_MAC_NAME, "<mac>"),
                              (_IPV4, "<ip>")):
            text = pattern.sub(mark, text)
        text = _IPV6.sub(_ipv6, text)
        named = [(s, "<serial>") for s in self.serials] + [(h, "<host>") for h in self.hosts]
        named += [(u, "<user>") for u in self.users]
        for name, mark in sorted(named, key=lambda pair: len(pair[0]), reverse=True):
            text = re.sub(rf"(?<![^\W_]){re.escape(name)}(?![^\W_])", mark, text, flags=re.I)
        return text


def _names(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(v for v in dict.fromkeys(v.strip() for v in values) if len(v) > 1 and v.lower() not in GENERIC)


# ------------------------------------------------------------------ display errors in the kernel log (V32)
@dataclass(frozen=True)
class Known:
    """A kernel line that is known to go with a broken picture; ``code``: what is shown of it besides the count."""

    title: str
    pattern: re.Pattern[str]


KNOWN_LINES = (
    Known("NVIDIA Xid", re.compile(r"NVRM: Xid \([^)]*\): (?P<code>\d+)")),
    Known("NVIDIA memory error", re.compile(r"NVRM:.*(?:out of memory|NV_ERR_(?:NO_MEMORY|INSUFFICIENT_RESOURCES))"
                                            r"|nvidia.*Failed to allocate NVKMS memory", re.I)),
    Known("amdgpu ring timeout", re.compile(r"amdgpu.*\bring (?P<code>[a-z]+)[\w.]* timeout", re.I)),
    Known("amdgpu GPU reset", re.compile(r"amdgpu.*GPU reset begin", re.I)),
    Known("flip timeout", re.compile(r"flip_done timed out|Flip event timeout", re.I)),
)


def count_display_errors(log: str) -> Counter[str]:
    """``{"NVIDIA Xid 119": 2, "flip timeout": 1}``; a line counts once, under the first kind that fits."""
    found: Counter[str] = Counter()
    for line in log.splitlines():
        for known in KNOWN_LINES:
            match = known.pattern.search(line)
            if match:
                code = match.groupdict().get("code")
                found[f"{known.title} {code}" if code else known.title] += 1
                break
    return found


def display_section(runner: CommandRunner) -> list[str]:
    """One line per boot. No sudo: a kernel log this user may not read is ``not readable``."""
    if runner.which("journalctl") is None:
        return [f"{NOT_READABLE}: journalctl is not installed"]
    out: list[str] = []
    for ago in range(BOOTS):
        name = "this boot" if not ago else f"{ago} boot{'s' if ago > 1 else ''} ago"
        result = runner.run(["journalctl", "-k", "-b", f"-{ago}" if ago else "0", "--no-pager", "-o", "short-iso", "-q"],
                            mutating=False, timeout=PROBE_TIMEOUT)
        if not result.ok or not result.stdout.strip():  # a boot always logs something: empty = no permission
            if ago and "No journal boot entry" in result.stderr:
                out.append(f"{name}: not in the journal")
                break
            out.append(f"{name}: {NOT_READABLE}")
            continue
        found = count_display_errors(result.stdout)
        errors = ", ".join(f"{kind} ×{count}" for kind, count in sorted(found.items())) or "none"
        out.append(f"{name} (started {_when(result.stdout.split(maxsplit=1)[0])}): {errors}")
    return out


# ------------------------------------------------------------------ last real run of each module
@dataclass
class Last:
    """How a module's newest real run ended."""

    status: str
    date: str
    reasons: list[str] = field(default_factory=list)
    rolled_back: bool = False

    @property
    def text(self) -> str:
        return f"{self.status:<{len(COMPLETED)}}  {self.date}" + ("  (rolled back since)" if self.rolled_back else "")


def _when(ts: str) -> str:
    try:
        moment = datetime.fromisoformat(ts)
    except ValueError:
        return "unknown date"
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    return f"{moment:%Y-%m-%d %H:%M}"


def _one_line(text: object) -> str:
    line = " ".join(str(text).split())
    return line if len(line) <= REASON_WIDTH else line[: REASON_WIDTH - 1] + "…"


def _reasons(run: RunInfo, module_id: str, verdict: dict[str, object]) -> list[str]:
    """Why it failed: the module's own messages, else its failed steps with their message / exit code."""
    messages = verdict.get("messages")
    found = [*messages] if isinstance(messages, list) else []
    found.append(verdict.get("message") or "")
    lines = [_one_line(m) for m in found if m]
    for e in run.entries:
        if e.get("module") == module_id and e.get("status") == FAILED and e.get("action") != MODULE:
            why = e.get("message") or (failure_reason(Result((), int(e["rc"]))) if e.get("rc") else "")
            lines.append(_one_line(f"step {e.get('action')}: {why or 'failed'}"))
    return list(dict.fromkeys(lines)) or ["no reason in the journal"]


def last_result(runs: Sequence[RunInfo], module_id: str) -> Last | None:
    """``runs`` newest first. Dry runs write no journal, so every run here is a real one."""
    for run in runs:
        if run.flow in OTHER_FLOWS:
            continue
        entries = [e for e in run.entries if e.get("module") == module_id and e.get("action") == MODULE
                   and not e.get("dry_run") and e.get("message") not in NOT_A_RESULT]
        if not entries:
            continue
        last = entries[-1]
        status = str(last.get("status", ""))
        date = _when(str(last.get("ts", "")))
        if status == STARTED:
            return Last(INTERRUPTED, date, rolled_back=bool(run.rolled_back_by))
        if status not in (COMPLETED, FAILED, SKIPPED):
            continue
        reasons: list[str] = []
        if status == FAILED:
            reasons = _reasons(run, module_id, last)
            status = "failed (part of it was done)" if last.get("partial") is True else FAILED
        elif status == SKIPPED and last.get("message"):
            reasons = [_one_line(last["message"])]
        return Last(status, date, reasons, bool(run.rolled_back_by))
    return None


def modules_section(runs: Sequence[RunInfo], modules: Sequence[Module]) -> list[str]:
    width = max((len(m.id) for m in modules), default=0)
    out: list[str] = []
    for module in modules:
        last = last_result(runs, module.id)
        out.append(f"{module.id:<{width}}  {last.text if last else NO_RUN}")
        out += [f"    {reason}" for reason in (last.reasons if last else [])]
    return out


# ------------------------------------------------------------------ the other sections
def linop_version(runner: CommandRunner, repo: Path = REPO_ROOT) -> str:
    """``4.7.0, commit 99d93ef``; ``modified`` when tracked files differ from the commit."""
    if runner.which("git") is None:
        return f"{__version__}, commit unknown"
    git = ["git", "--no-optional-locks", "-C", str(repo)]  # no lock: not even git's own index file is refreshed
    commit = runner.run([*git, "rev-parse", "--short", "HEAD"], mutating=False, timeout=PROBE_TIMEOUT)
    if not commit.ok or not commit.stdout.strip():
        return f"{__version__}, commit unknown"
    changed = runner.run([*git, "diff", "--quiet", "HEAD"], mutating=False, timeout=PROBE_TIMEOUT)
    return f"{__version__}, commit {commit.stdout.strip()}" + (" (modified)" if changed.returncode == 1 else "")


def system_section(info: SystemInfo) -> list[str]:
    d, s, pm = info.distribution, info.session, info.package_manager
    return [
        f"Distribution: {d.display_name} {d.version or '(no version)'} — {info.support}",
        f"Kernel: {info.hardware.kernel or 'unknown'} ({info.hardware.architecture or 'unknown architecture'})",
        f"Desktop: {s.desktop_name}, session {s.session_type}{' over SSH' if s.remote else ''}",
        f"Package manager: {pm.name or ', '.join(pm.present) or 'none found'}",
        f"Virtual machine / container: {info.virtualisation.summary}",
    ]


def display_facts(gpus: GPUs, monitors: Sequence[Monitor]) -> list[str]:
    out = [f"Graphics card: {g.label}" for g in gpus.devices] or ["Graphics card: none detected"]
    if gpus.nvidia_driver:
        out.append(f"NVIDIA driver: {gpus.nvidia_driver} ({gpus.nvidia_module or 'unknown'} kernel module)")
    if any(g.driver and g.driver != "nvidia" for g in gpus.devices):
        out.append("Other graphics drivers: part of the kernel above")
    out.append(f"Monitors: {len(monitors)} connected")
    for m in monitors:  # brand and model only: ``identity_text`` would add the serial number
        model = f"{m.edid.vendor} {m.edid.name or format(m.edid.product_code, '04x')}" if m.edid else "no EDID"
        best = m.edid.preferred if m.edid else None
        out.append(f"  {model}" + (f", {best.text}" if best else ""))
    return out


def dotfiles_section(ctx: Context, home: Path) -> list[str]:
    present = [n for n in FILE_DOTFILES if (home / str(get(n).target)).is_file()]  # not selected, but on this machine
    names = list(dict.fromkeys([*selected(ctx.profile, home), *present]))
    info: SystemInfo = ctx.facts["system"]
    inputs = inputs_from(ctx.profile, user=getpass.getuser(), home=home, monitors=info.monitors)
    plan = plan_deploy(names, inputs, home=home)
    out = [f"~/{c.target.relative_to(home)}: {'same as the repository' if c.status == SAME else stat_text(c.diff)}"
           for c in plan.changes]
    return (out or ["no dotfile selected"]) + ["GNOME settings (dconf): not compared here"]


def _guarded(section: Callable[[], list[str]]) -> list[str]:
    """One unreadable source costs its own section, never the report."""
    try:
        return section()
    except (LinopError, OSError, ValueError, KeyError) as exc:
        return [f"{NOT_READABLE} ({type(exc).__name__})"]


def report_text(ctx: Context, registry: Registry, *, now: datetime | None = None, root: Path = ROOT) -> str:
    info: SystemInfo = ctx.facts["system"]
    home = home_of()
    sections: list[tuple[str, list[str]]] = [
        ("System", _guarded(lambda: system_section(info))),
        ("Graphics", _guarded(lambda: display_facts(info.gpus, info.monitors))),
        ("Display errors in the kernel log (known kinds, count only)", _guarded(lambda: display_section(ctx.runner))),
        ("Last real run of each module", _guarded(lambda: modules_section(list_runs(ctx.paths), registry.flow()))),
        ("Dotfiles: lines that differ from the repository", _guarded(lambda: dotfiles_section(ctx, home))),
    ]
    lines = [f"{DISPLAY_NAME} report", f"Date: {now or datetime.now():%Y-%m-%d %H:%M}",
             f"Version: {_guarded(lambda: [linop_version(ctx.runner)])[0]}",
             "Left out on purpose: user name, host name, home paths, serial numbers, network addresses."]
    for title, body in sections:
        lines += ["", title, *(f"  {line}" for line in body)]
    return Scrubber.of_machine(home=home, root=root, monitors=info.monitors).clean("\n".join(lines) + "\n")


def write_report(text: str, folder: Path, *, now: datetime | None = None) -> Path:
    """A new file, owner-only; an existing report is never overwritten."""
    private_dir(folder)
    stem = f"{now or datetime.now():%Y%m%d-%H%M%S}"
    number = 1
    while True:
        path = folder / (f"{stem}.txt" if number == 1 else f"{stem}-{number}.txt")
        try:
            with open(path, "x", encoding="utf-8", opener=private_open) as fh:
                fh.write(text)
            return path
        except FileExistsError:
            number += 1
