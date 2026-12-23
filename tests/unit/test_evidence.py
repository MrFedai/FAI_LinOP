"""`linop check --report` (V470 3): the evidence file — nothing personal in it, nothing but itself written.

cli.main() with a fake root, FakeRunner and journals written into tmp_path; never this machine's log or journals.
"""

from __future__ import annotations

import io
import stat

import pytest

from fai_linop.cli import main
from fai_linop.core.journal import Journal
from fai_linop.core.registry import default_registry
from fai_linop.core.runner import FakeRunner, Result
from fai_linop.core.state import COMPLETED, FAILED, MODULE, RUN, SKIPPED, STARTED
from fai_linop.recovery.runs import list_runs
from fai_linop.ui import evidence
from fai_linop.ui.evidence import NO_RUN, Scrubber, count_display_errors, last_result, write_report
from helpers import output
from sysroot import SysRoot, build_edid

USER, HOST, SERIAL = "zeynepkaya", "kaya-thinkpad", "203NTABC1234"
MAC, IP, IP6, UUID = "3c:a6:f6:12:ab:9e", "192.168.17.42", "fe80::3ea6:f6ff:fe12:ab9e", "6f1c2d3e-aaaa-4bbb-8ccc-0123456789ab"
MACHINE_ID = "0123456789abcdef0123456789abcdef"
ENV = {"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0",
       "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}
STAMP = f"2026-12-22T15:48:01+03:00 {HOST} kernel: "
KERNEL_LOG = "".join(STAMP + line + "\n" for line in (
    "Linux version 7.0.0-56-generic",
    f"NVRM: Xid (PCI:0000:01:00): 119, pid=4242, name=secretproc, Timeout after 6s of waiting for RPC {UUID}",
    "NVRM: Xid (PCI:0000:01:00): 119, pid=4242, name=secretproc, Timeout after 6s of waiting for RPC",
    "NVRM: Xid (PCI:0000:01:00): 154, GPU recovery action changed",
    "NVRM: nvCheckOkFailedNoLog: Check failed: Out of memory [NV_ERR_NO_MEMORY] (0x00000051)",
    "amdgpu 0000:66:00.0: amdgpu: ring gfx_0.0.0 timeout, signaled seq=12, emitted seq=14",
    "amdgpu 0000:66:00.0: amdgpu: GPU reset begin!",
    "[drm:drm_atomic_helper_wait_for_flip_done] *ERROR* [CRTC:79:crtc-0] flip_done timed out",
    f"wlan0: associated with {MAC} ({IP})",
))


@pytest.fixture(autouse=True)
def person(monkeypatch, tmp_path):
    """A machine that belongs to somebody: login, host and home carry names."""
    home = tmp_path / "home" / USER
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))
    monkeypatch.setenv("USER", USER)
    monkeypatch.setenv("LOGNAME", USER)
    return home


@pytest.fixture
def paths(person):
    from fai_linop.core.state import Paths
    return Paths.from_env()


def machine(tmp_path, *, boots=(KERNEL_LOG,)):
    sr = SysRoot(tmp_path / "root").os_release("arch").basics()
    sr.pci("0000:01:00.0", 0x10DE, 0x2786, driver="nvidia", boot_vga=True)
    sr.connector("card1-DP-1", edid=build_edid())
    (sr.path / "etc" / "hostname").write_text(HOST + "\n", encoding="utf-8")
    runner = FakeRunner(programs={p: f"/usr/bin/{p}" for p in ("pacman", "journalctl", "git")})

    def boot(argv):
        ago = int(argv[argv.index("-b") + 1].lstrip("-"))
        if ago < len(boots):
            return Result(argv, 0, boots[ago])
        return Result(argv, 1, "", f"No journal boot entry found for the specified boot (-{ago}).\n")

    runner.on(["journalctl"], prefix=True, respond=boot)
    runner.on(["git"], prefix=True, respond=lambda argv: Result(argv, 0, "abc1234\n" if "rev-parse" in argv else ""))
    return sr.path, runner


def linop(console, root, runner, *args):
    return main(list(args), console=console, runner=runner, system="Linux", euid=1000, root=root, env=ENV,
                machine="x86_64")


def run_of(paths, run_id, *entries, flow="overview", end=COMPLETED, modules=("terminal.zsh",)):
    with Journal(paths.journal_file(run_id), run_id=run_id) as journal:
        journal.record("", RUN, STARTED, flow=flow, modules=list(modules))
        for module, action, status, extra in entries:
            journal.record(module, action, status, phase=extra.pop("phase", "verify"), **extra)
        if end:
            journal.record("", RUN, end)


def tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def the_report(paths) -> str:
    [path] = paths.reports_dir.glob("*.txt")
    return path.read_text(encoding="utf-8")


# ------------------------------------------------------------------ leak test
def test_nothing_personal_is_in_the_file(console, tmp_path, paths, person):
    root, runner = machine(tmp_path)
    leak = (f"cp {person}/.zshrc failed for {USER}@{HOST}: https://{USER}:x@example.org/{UUID} via {IP} [{IP6}] {MAC} "
            f"wlx3ca6f612ab9e /home/{USER}/x /home/someoneelse/y id {MACHINE_ID} panel {SERIAL}")
    run_of(paths, "20261220-100000-aaaa", ("terminal.zsh", "write", FAILED, {"message": leak, "phase": "apply"}),
           ("terminal.zsh", MODULE, FAILED, {"messages": [leak]}), end=FAILED)
    assert linop(console, root, runner, "check", "--report") == 0
    text = the_report(paths)
    assert "cp ~/.zshrc failed" in text  # the reason itself is there
    lowered = text.lower()
    for secret in (USER, HOST, str(person), SERIAL, MAC, IP, IP6, UUID, MACHINE_ID, "3ca6f612ab9e", "someoneelse",
                   "secretproc", "4242", "example.org/" + UUID):
        assert secret.lower() not in lowered, secret


def test_the_scrubber_leaves_ordinary_text_alone():
    scrub = Scrubber(users=("al",), hosts=("box",), homes=("/home/al",))
    text = ("Kernel 7.0.0-56 at 22:16:33, slot 0000:01:00.0, driver 595.112.07, installed later, std::string, "
            "/usr/share/boxes, palette")
    assert scrub.clean(text) == text
    assert scrub.clean("AL on Box: /home/al/.zshrc, al_x, /home/alice/z") == \
        "<user> on <host>: ~/.zshrc, <user>_x, /home/<user>/z"
    assert scrub.clean("::1 and 2001:db8::7%wlan0") == "<ip> and <ip>"


def test_a_generic_login_name_does_not_garble_the_distribution(monkeypatch, tmp_path):
    monkeypatch.setenv("USER", "ubuntu")
    monkeypatch.setenv("LOGNAME", "ubuntu")
    scrub = Scrubber.of_machine(home=tmp_path / "ubuntu", root=tmp_path)
    assert "ubuntu" not in scrub.users and scrub.clean("Ubuntu 26.04") == "Ubuntu 26.04"
    assert scrub.clean(f"{tmp_path}/ubuntu/.zshrc") == "~/.zshrc"


# ------------------------------------------------------------------ content
def test_the_report_says_what_the_machine_is(console, tmp_path, paths):
    root, runner = machine(tmp_path)
    assert linop(console, root, runner, "check", "--report") == 0
    text = the_report(paths)
    for expected in ("commit abc1234\n", "Distribution: Arch Linux rolling — supported", "Kernel: 6.17.9-arch1-1",
                     "Desktop: GNOME, session wayland", "Package manager: pacman", "(nvidia)", "Monitors: 1 connected",
                     "GSM LG ULTRAGEAR, 2560x1440@144", "GNOME settings (dconf): not compared here"):
        assert expected in text, expected
    for module in default_registry().flow():
        assert f"  {module.id} " in text
    assert text.count(NO_RUN) == len(default_registry().flow())  # no run was ever journaled


def test_known_kernel_lines_become_a_code_and_a_count(console, tmp_path, paths):
    root, runner = machine(tmp_path, boots=(STAMP + "Linux version 7\n", KERNEL_LOG, "", KERNEL_LOG))
    assert linop(console, root, runner, "check", "--report") == 0
    section = the_report(paths).split("Display errors")[1].split("\n\n")[0].splitlines()[1:]
    assert section[0].startswith("  this boot (started 2026-12-22 ") and section[0].endswith(": none")
    assert section[1].endswith("): NVIDIA Xid 119 ×2, NVIDIA Xid 154 ×1, NVIDIA memory error ×1, amdgpu GPU reset ×1, "
                               "amdgpu ring timeout gfx ×1, flip timeout ×1")
    assert section[2] == "  2 boots ago: not readable"  # an empty log = no permission, never "none"
    assert section[4] == "  4 boots ago: not in the journal" and len(section) == 5


def test_a_kernel_log_that_cannot_be_read_never_asks_for_sudo(console, tmp_path, paths):
    root, runner = machine(tmp_path, boots=("",))
    assert linop(console, root, runner, "check", "--report") == 0
    assert "this boot: not readable" in the_report(paths)
    assert not [c for c in runner.calls if c.argv[0] == "sudo" or c.sudo]
    del runner.programs["journalctl"]
    assert evidence.display_section(runner) == ["not readable: journalctl is not installed"]


def test_ordinary_kernel_lines_are_not_counted():
    assert not count_display_errors("NVRM: loading NVIDIA UNIX Open Kernel Module\namdgpu: ring gfx uses VM inv eng 0\n"
                                    "Out of memory: Killed process 77 (x)\n")


# ------------------------------------------------------------------ last real run
def test_the_newest_result_of_each_module_with_its_reason(paths):
    run_of(paths, "20261210-100000-aaaa", ("terminal.zsh", MODULE, COMPLETED, {}))
    run_of(paths, "20261211-100000-bbbb", ("terminal.zsh", MODULE, STARTED, {"phase": "apply"}),
           ("terminal.zsh", "clone", FAILED, {"rc": 128, "phase": "apply"}),
           ("terminal.zsh", MODULE, FAILED, {"messages": ["Zsh theme:\n  not cloned"], "partial": True}), end=FAILED)
    run_of(paths, "20261212-100000-cccc", ("terminal.zsh", MODULE, SKIPPED, {"message": "declined", "phase": "ask"}),
           ("optimize.steps", MODULE, STARTED, {"phase": "apply"}), end="")
    run_of(paths, "20261213-100000-dddd", ("terminal.zsh", MODULE, COMPLETED, {"phase": "rollback"}), flow="rollback")
    runs = list_runs(paths)
    zsh = last_result(runs, "terminal.zsh")
    assert zsh.status == "failed (part of it was done)"
    assert zsh.reasons == ["Zsh theme: not cloned", "step clone: exit code 128"]
    assert last_result(runs, "optimize.steps").status == "interrupted"
    assert last_result(runs, "desktop.gnome") is None


def test_a_rolled_back_run_says_so(paths):
    run_of(paths, "20261210-100000-aaaa", ("terminal.zsh", MODULE, COMPLETED, {}))
    with Journal(paths.journal_file("20261211-100000-bbbb"), run_id="20261211-100000-bbbb") as journal:
        journal.record("", RUN, STARTED, flow="rollback", target="20261210-100000-aaaa", modules=["terminal.zsh"])
        journal.record("terminal.zsh", MODULE, COMPLETED, phase="rollback")
        journal.record("", RUN, COMPLETED)
    assert last_result(list_runs(paths), "terminal.zsh").text.endswith("(rolled back since)")


def test_a_damaged_run_costs_only_itself(console, tmp_path, paths):
    root, runner = machine(tmp_path)
    run_of(paths, "20261210-100000-aaaa", ("terminal.zsh", MODULE, COMPLETED, {}))
    broken = paths.journal_file("20261211-100000-bbbb")
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"\xff\x00 not json\n[1]\n")
    (paths.runs_dir / "20261212-100000-cccc" / "journal.jsonl").mkdir(parents=True)  # not even a file
    assert linop(console, root, runner, "check", "--report") == 0
    assert "terminal.zsh" in the_report(paths) and "completed  20" in the_report(paths)


def test_one_failing_section_never_costs_the_report(console, tmp_path, paths, monkeypatch):
    root, runner = machine(tmp_path)
    monkeypatch.setattr(evidence, "plan_deploy", lambda *a, **k: (_ for _ in ()).throw(PermissionError(13, "denied")))
    assert linop(console, root, runner, "check", "--report") == 0
    assert "Dotfiles: lines that differ from the repository\n  not readable (PermissionError)" in the_report(paths)


def test_a_changed_dotfile_is_a_line_count(console, tmp_path, paths, person):
    root, runner = machine(tmp_path)
    target = person / ".config" / "terminator" / "config"
    target.parent.mkdir(parents=True)
    target.write_text("my own secret setting\n", encoding="utf-8")
    assert linop(console, root, runner, "check", "--report") == 0
    text = the_report(paths)
    assert "~/.config/terminator/config: +" in text and "my own secret setting" not in text


# ------------------------------------------------------------------ what it writes
def test_only_the_report_is_written_and_it_is_private(console, tmp_path, paths, person):
    root, runner = machine(tmp_path)
    run_of(paths, "20261210-100000-aaaa", ("terminal.zsh", MODULE, COMPLETED, {}))
    before = tree(person)
    assert linop(console, root, runner, "check", "--report") == 0
    new = set(tree(person)) - set(before)
    assert {n.rsplit("/", 2)[1] for n in new} == {"reports", "logs"} and len(new) == 2  # + the log every command writes
    assert all(tree(person)[name] == data for name, data in before.items())
    [path] = paths.reports_dir.glob("*.txt")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(paths.reports_dir.stat().st_mode) == 0o700
    assert all(not c.mutating for c in runner.calls)
    lines = [line for line in output(console).splitlines() if "Report:" in line]
    assert lines == [f"Report: ~/.local/state/linop/reports/{path.name}"]


def test_a_second_report_never_replaces_the_first(tmp_path):
    from datetime import datetime
    now = datetime(2026, 12, 23, 22, 0, 5)
    first, second = (write_report(t, tmp_path / "reports", now=now) for t in ("one", "two"))
    assert (first.name, second.name) == ("20261223-220005.txt", "20261223-220005-2.txt")
    assert first.read_text() == "one" and second.read_text() == "two"


@pytest.mark.parametrize("args", [("--dry-run", "check", "--report")])
def test_dry_run_prints_the_text_and_writes_no_file(console, tmp_path, paths, args):
    root, runner = machine(tmp_path)
    assert linop(console, root, runner, *args) == 0
    text = output(console)
    assert "FAI_LinOP report" in text and "NVIDIA Xid 119 ×2" in text and "Report:" not in text
    assert USER not in text.split("FAI_LinOP report")[1] and not paths.reports_dir.exists()


def test_without_the_option_nothing_is_written(console, tmp_path, paths):
    root, runner = machine(tmp_path)
    assert linop(console, root, runner, "check") == 0
    assert not paths.reports_dir.exists() and "Report:" not in output(console)


@pytest.mark.parametrize("args", [("--report",), ("plan", "--report"), ("--check", "--report"), ("runs", "--report")])
def test_the_option_belongs_to_check_only(tmp_path, args, capsys):
    root, runner = machine(tmp_path)
    from rich.console import Console
    assert linop(Console(file=io.StringIO()), root, runner, *args) == 2
    assert "--report" in capsys.readouterr().err and runner.calls == []


def test_a_folder_that_cannot_be_written_is_an_error_not_a_crash(console, tmp_path, paths):
    root, runner = machine(tmp_path)
    paths.reports_dir.parent.mkdir(parents=True)
    paths.reports_dir.write_text("in the way", encoding="utf-8")
    assert linop(console, root, runner, "check", "--report") == 1
    assert "the report could not be written" in output(console)


def test_the_status_column_does_not_repeat_itself(console, tmp_path):
    root, runner = machine(tmp_path)
    assert linop(console, root, runner, "check") == 0
    [row] = [line for line in output(console).splitlines() if "Operating System" in line]
    assert row.count("supported") == 1 and "supported distribution" not in output(console)
