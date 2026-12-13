"""Report rows of the apply stage (owner 2026-12-13, D30): after ``✓ preflight`` every line is ONE terminal line —
the "no snapshot" line and one ``label  value`` row per read-only report (Boot · Memory · Packages · Optional ·
Services · Startup), the log file named once in the last row. The scene is the owner's run (Ubuntu, a Timeshift in
rsync mode, a 65-column terminal); the console width is fixed at 60 and 65. ``-v`` and the log file keep the full
sentences. FakeRunner + tmp_path only: the real system is never touched."""

from __future__ import annotations

import io
import re

import pytest
from rich.cells import cell_len
from rich.console import Console

from fai_linop.core.flow import RUN_PLANS_FACT, BatchFlow
from fai_linop.core.log import ROW_MAX, RunLog, read_log, row_text
from fai_linop.core.module import Action, Module, Plan
from fai_linop.core.preflight import CheckResult, Preflight
from fai_linop.debloat.protected import protected_set
from fai_linop.debloat.review import ReviewModule
from fai_linop.optimize.reports import gib, seconds
from fai_linop.optimize.steps import StepsModule
from fai_linop.recovery import snapshot as snap
from fai_linop.ui.menu import ConsoleUI
from fai_linop.ui.progress import ApplyList
from helpers import output
from m5kit import run
from m9kit import m9_ctx, put, root_of

MIB = 1024  # kB
RUN_ID = "20261213-150942-df36"
PROFILE = ('[modules]\n"t.apps" = true\n"optimize.steps" = true\n["optimize.steps"]\n'
           + "".join(f"{key} = false\n" for key in ("trim", "journald", "power", "zram", "bluetooth", "ananicy",
                                                    "network", "disk"))
           + "boot = true\nmemory = true\n")
SNAPSHOT_ROW = "! no start snapshot (Timeshift rsync is slow) · file backups"
ROWS = [
    "  Boot      33.8s · 0 failed",
    "  Memory    24.2 / 30.2 GiB free · swap 0 / 16 GiB",
    "  Packages  99 by hand · 18 protected · 81 to review",
    "  Optional  6 installed",
    "  Services  67 enabled · 16 essential · 0 failed",
    "  Startup   0 personal · 18 system · 34 user units",
]
FULL = [  # the sentences -v and the log file keep
    "Boot / service review: boot 33.765s; 0 failed unit(s)",
    "Memory analysis: RAM 30875 MiB, available 24814 MiB; swap 0/16383 MiB used",
    "Installed packages (read-only): 99 package(s) installed by hand; 18 protected, 81 you may review",
    "Optional packages (read-only): 6 optional / debloat-catalogue package(s) installed",
    "Services (read-only): 67 enabled service(s) (16 essential), 0 failed unit(s)",
    "Startup programs (read-only): 0 personal + 18 system autostart entries, 34 enabled user unit(s)",
    "Full report output: ",
    "no filesystem snapshot at the start: Timeshift (rsync) is slow",
]


class Apps(Module):
    """A module that changes something: preflight and the start snapshot run before it (D30)."""

    id = "t.apps"
    title = "Applications"
    menu = "apps"
    order = 10

    def plan(self, ctx, answers):
        return Plan(self.id, [Action("t.apps.run", "install vim", argv=("install", "vim"), sudo=True)])


def owner_scene(make_ctx, tmp_path, width, *, verbose=False, failed=0):
    """The owner's machine as the reports see it: Ubuntu, rsync Timeshift, 99 manual packages, 67 services."""
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian", profile=PROFILE, programs={"timeshift": "/usr/bin/timeshift"})
    console = Console(file=io.StringIO(), force_terminal=False, width=width, highlight=False)
    # a run id as long as a real one: its log row is 64 columns, wider than a 60-column terminal
    ctx.log = ctx.runner.log = RunLog(console, ctx.log.path.with_name(f"{RUN_ID}.jsonl"), run_id=RUN_ID)
    ctx.log.verbose = ctx.verbose = verbose
    root = root_of(ctx)
    runner.on(["findmnt", "-n", "-o", "FSTYPE", "/"], stdout="ext4\n")
    put(root, "/etc/timeshift/timeshift.json", '{"backup_device_uuid" : "abcd", "btrfs_mode" : "false"}')
    runner.on(["systemd-analyze", "time", "--no-pager"],
              stdout="Startup finished in 5.1s (firmware) + 3.2s (loader) + 4.0s (kernel) + 21.465s (userspace) "
                     "= 33.765s\ngraphical.target reached after 21.4s in userspace.\n")
    runner.on(["systemd-analyze", "blame", "--no-pager"], stdout="5.0s slow.service\n1.0s fast.service\n")
    runner.on(["systemctl", "--failed"], prefix=True,
              stdout="".join(f"bad{i}.service loaded failed failed Bad\n" for i in range(failed)))
    put(root, "/proc/meminfo", f"MemTotal: {30875 * MIB} kB\nMemAvailable: {24814 * MIB} kB\n"
                               f"SwapTotal: {16383 * MIB} kB\nSwapFree: {16383 * MIB} kB\n")
    protected = sorted(protected_set(ctx).names)[:18]
    runner.on(["apt-mark", "showmanual"], stdout="\n".join(protected + [f"tool-{i}" for i in range(81)]) + "\n")
    ctx.facts["package_manager"].native.present_of = lambda names: list(names)[:6]
    units = [f"systemd-part{i}.service" for i in range(16)] + [f"app{i}.service" for i in range(51)]
    runner.on(["systemctl", "list-unit-files", "--type=service"], prefix=True,
              stdout="".join(f"{u} enabled enabled\n" for u in units))
    for i in range(18):
        put(root, f"/etc/xdg/autostart/agent{i}.desktop", "[Desktop Entry]\n")
    runner.on(["systemctl", "--user"], prefix=True,
              stdout="".join(f"user{i}.service enabled enabled\n" for i in range(34)))
    return ctx, root


def apply(ctx, root):
    preflight = Preflight(ctx.runner, ctx.log,
                          disk=lambda: CheckResult("disk", True, "50.0 GB free on / (need 10 GB)"),
                          network=lambda required: CheckResult("network", True, "reached", fatal=required),
                          sudo=lambda runner: CheckResult("sudo", True, "sudo available"),
                          speed=lambda: CheckResult("speed", True, "900 KiB/s", fatal=False))
    ui = ConsoleUI(ctx.log, stream=io.StringIO(""))
    BatchFlow(ctx, ui, preflight, snapshot=lambda c: snap.take_snapshot(c, root=root)).run([Apps(), StepsModule()], yes=True)
    return output(ctx.log.console)


def after_preflight(text: str) -> list[str]:
    lines = text.splitlines()
    return lines[lines.index("✓ preflight") + 1:]


def log_row(ctx) -> str:
    return f"  log       {str(ctx.log.path).replace(str(ctx.log.path.home()), '~')}"


# ------------------------------------------------------------------ 1) the owner's run at 60 and 65 columns
@pytest.mark.parametrize("width", [60, 65])
def test_every_line_after_preflight_is_one_terminal_line(make_ctx, tmp_path, width):
    ctx, root = owner_scene(make_ctx, tmp_path, width)
    lines = after_preflight(apply(ctx, root))
    print("\n".join(["✓ preflight", *lines]))  # pytest -s: the screen as the owner sees it
    assert lines[:8] == [SNAPSHOT_ROW, "✓ Applications", *ROWS]
    assert lines[8] == log_row(ctx) and cell_len(lines[8]) == 64  # the log file: once, last, never cut or folded
    assert sum("log  " in line or "Full report output" in line for line in lines) == 1
    assert lines[9:] == ["✓ System optimisation", "2 done"]
    for line in lines[:8] + lines[9:]:  # the log row is the only one that may be wider (it is copied, never cut)
        assert cell_len(line) <= min(width, ROW_MAX) and "…" not in line, line
    for filler in ("(read-only)", "package(s)", "unit(s)", "debloat-catalogue", "MiB", "33.765"):
        assert filler not in "\n".join(lines), filler


def test_narrower_than_the_rows_cuts_with_an_ellipsis_never_wraps(make_ctx, tmp_path):
    ctx, root = owner_scene(make_ctx, tmp_path, 40)
    lines = after_preflight(apply(ctx, root))
    assert len(lines) == 11  # still one line per row
    assert all(cell_len(line) <= 40 for line in lines[:8] + lines[9:])
    assert lines[0].endswith("…") and lines[3].endswith("…") and lines[2] == ROWS[0]
    assert lines[8] == log_row(ctx)


# ------------------------------------------------------------------ 2) -v and the log file keep the full text
def test_verbose_and_the_log_file_keep_the_full_sentences(make_ctx, tmp_path):
    ctx, root = owner_scene(make_ctx, tmp_path, 65)
    apply(ctx, root)
    logged = "\n".join(e["msg"] for e in read_log(ctx.log.path))
    for sentence in FULL:
        assert sentence in logged, sentence
    assert "  Boot      " not in logged  # the short rows are screen-only

    ctx, root = owner_scene(make_ctx, tmp_path / "v", 200, verbose=True)
    text = apply(ctx, root)
    for sentence in FULL:
        assert sentence in text, sentence
    assert "  Packages  " not in text


# ------------------------------------------------------------------ 3) colour from one place
def styles(text) -> dict[str, str]:
    return {text.plain[span.start:span.end].strip(): str(span.style) for span in text.spans}


def test_row_colours_label_bold_value_dim_failed_green_or_red():
    ok = styles(row_text("Boot", "33.8s · 0 failed"))
    assert ok["Boot"] == "bold" and ok["33.8s ·"] == "dim" and ok["0 failed"] == "green"
    bad = styles(row_text("Services", "67 enabled · 16 essential · 2 failed"))
    assert bad["2 failed"] == "bold red" and bad["67 enabled · 16 essential ·"] == "dim"
    net = styles(row_text("Network", "1 up · route NO · DNS FAILED"))
    assert net["NO"] == "bold red" and net["FAILED"] == "bold red"
    assert row_text("Boot", "x").plain == "  Boot      x" and row_text("log", "~/x").plain == "  log       ~/x"


def test_failed_units_show_in_the_rows(make_ctx, tmp_path):
    ctx, root = owner_scene(make_ctx, tmp_path, 65, failed=2)
    lines = after_preflight(apply(ctx, root))
    assert lines[2] == "  Boot      33.8s · 2 failed" and lines[6] == "  Services  67 enabled · 16 essential · 2 failed"


# ------------------------------------------------------------------ 4) numbers: one decimal
def test_durations_and_sizes_have_one_decimal():
    assert seconds("33.765s") == "33.8s" and seconds("12.3s") == "12.3s" and seconds("30.04s") == "30s"
    assert seconds("1min 2.345s") == "1min 2.3s" and seconds("950ms") == "950ms" and seconds("time unknown") == "time unknown"
    assert gib(24814) == "24.2" and gib(30875) == "30.2" and gib(16383) == "16" and gib(0) == "0"


# ------------------------------------------------------------------ 5) the snapshot line
def test_snapshot_lines_fit_60_columns(make_ctx, tmp_path):
    ctx, root = owner_scene(make_ctx, tmp_path, 60)
    assert snap.no_snapshot_line(ctx, snap.TIMESHIFT_RSYNC) == SNAPSHOT_ROW[2:]
    ctx.facts[RUN_PLANS_FACT] = [("optimize.snapshot", Plan("optimize.snapshot"))]
    snap.take_snapshot(ctx, root=root)
    assert output(ctx.log.console).splitlines() == ["! no snapshot now: snapshot at the end of this run"]
    for line in (SNAPSHOT_ROW, "! " + snap.no_snapshot_line(ctx)):
        assert cell_len(line) <= ROW_MAX and "install it" not in line


# ------------------------------------------------------------------ 6) the staged path: `linop -m review`
def test_review_module_prints_the_same_rows_and_names_the_log(make_ctx, tmp_path):
    ctx, _ = owner_scene(make_ctx, tmp_path, 60)
    run(ReviewModule(), ctx)
    assert output(ctx.log.console).splitlines() == [*ROWS[2:], log_row(ctx)]


# ------------------------------------------------------------------ 7) under the live list (a real terminal)
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def test_rows_above_the_live_list_stay_one_line_each(make_ctx, tmp_path):
    ctx, _ = owner_scene(make_ctx, tmp_path, 60)
    ctx.log.console = console = Console(file=io.StringIO(), force_terminal=True, width=60)
    assert cell_len(log_row(ctx)) > 60
    rows = ApplyList(ctx.log, [("a", "Applications"), ("b", "System optimisation")], live=True)
    try:
        rows.start("b")
        run(ReviewModule(), ctx)  # the four review rows + the log row, printed while the list is drawn
    finally:
        rows.close()
    lines = [ANSI.sub("", ln).rstrip() for ln in output(console).replace("\r", "\n").splitlines()]
    for row in ROWS[2:]:
        assert lines.count(row) == 1, row
    assert lines.count(log_row(ctx)) == 1  # not folded by rich: the terminal wraps it, the path copies whole
    assert all(cell_len(ln) <= 60 for ln in lines if ln != log_row(ctx))
