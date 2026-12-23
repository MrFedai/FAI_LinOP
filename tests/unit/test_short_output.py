"""Short default output (D30, v4.1.1 406): one line per action the user sees, a note only when the user must know
something (≤ 100 characters, once per run), no internal codes or repository folders, no progress bar in a dry run;
-v shows every note as written and the log file keeps the full text. cli.main() with a fake root, FakeRunner and
a tmp HOME — never the real system."""

from __future__ import annotations

import io
import re

import pytest
from rich.console import Console

from fai_linop import cli
from fai_linop.cli import main
from fai_linop.core.flow import SKIP_CHOICE
from fai_linop.core.log import NOTE_MAX, RunLog, brief, needs_attention, plain, read_log, short_note
from fai_linop.core.module import Action, Module, ModuleResult, Plan
from fai_linop.core.state import Paths
from fai_linop.optimize.steps import JOURNALD_CONTENT, JOURNALD_DROPIN
from fai_linop.require.resolver import Requirement, Resolved
from fai_linop.ui.menu import ConsoleUI, _Answers
from fai_linop.ui.progress import WIDE, track
from fai_linop.ui.report import ROLLBACK_FOOTNOTE, SHORT_DIFF_MAX_KEYS, Reporter
from helpers import output
from m5kit import USER, runner_for
from sysroot import SysRoot
from test_gnome import PROGRAMS as GNOME_PROGRAMS
from test_gnome import Dconf

CODE = re.compile(r"\b(D\d{1,2}[a-z]?|M\d{1,2}[ab]?|[A-Z]{3}-\d{3})\b")
GNOME_WAYLAND = {"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0",
                 "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus", "USER": USER}
MACHINES = {
    "ubuntu": ("ubuntu-26.04", "debian", {"apt-get": "/usr/bin/apt-get", "dpkg-query": "/usr/bin/dpkg-query",
                                         "apt-cache": "/usr/bin/apt-cache", "flatpak": "/usr/bin/flatpak"}),
    "arch": ("arch", "arch", {"pacman": "/usr/bin/pacman", "flatpak": "/usr/bin/flatpak"}),
}
PICKS = ("Terminator", "Zsh")


class YesUI(ConsoleUI):
    """Yes to every module, Terminator + Zsh, the default for every other question."""

    def confirm(self, prompt, default):
        self.console.print(f">> {prompt}", markup=False, highlight=False)
        return True

    def ask(self, question, default):
        picker = getattr(question, "picker", None)
        if picker is not None:  # the apps checklist screen, numbered: Enter = done, then yes to every source
            return picker(self.console, _Answers(io.StringIO("\n" + "y\n" * 9)), default)
        self.console.print(f">> {question.prompt}", markup=False, highlight=False)
        if question.key.startswith("choice:"):
            return next((c for c in question.choices if c.startswith(PICKS)), SKIP_CHOICE)
        return default if default is not None else question.default


@pytest.fixture(autouse=True)
def shells(monkeypatch, tmp_path):
    monkeypatch.setenv("LOGNAME", USER)
    etc = tmp_path / "shells"
    etc.write_text("/bin/sh\n/bin/bash\n/usr/bin/zsh\n")
    monkeypatch.setattr("fai_linop.terminal.ETC_SHELLS", etc)


def dry_run(console, tmp_path, monkeypatch, home, machine, *flags, journald=None):
    release, family, programs = MACHINES[machine]
    sr = SysRoot(tmp_path / "root").os_release(release).basics().nvme("0")
    if journald is not None:
        sr.write(JOURNALD_DROPIN, journald)
    runner = runner_for(family, programs={**GNOME_PROGRAMS, **programs})
    Dconf().attach(runner)
    monkeypatch.setattr(cli, "ConsoleUI", YesUI)
    # D39: the overview asks no source question any more; the one Flathub yes is already saved (it was asked in the
    # staged apps screen before)
    prof = Paths.from_env().default_profile
    prof.parent.mkdir(parents=True, exist_ok=True)
    prof.write_text('["apps.install"]\napproved_repos = ["flathub"]\n', encoding="utf-8")
    code = main([*flags, "--dry-run"], console=console, runner=runner, system="Linux", euid=1000, root=sr.path,
                env=dict(GNOME_WAYLAND, HOME=str(home)), machine="x86_64",
                stdin=io.StringIO("\n"))  # D39: the overview screen, numbered; an empty line = Start (recommended set)
    text = output(console)
    assert code == 0, text
    assert runner.executed_mutating == []
    return text


def notes(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("  note: ")]


@pytest.mark.parametrize("machine", sorted(MACHINES))
def test_default_dry_run_is_short(console, paths, tmp_path, monkeypatch, isolated_home, machine):
    text = dry_run(console, tmp_path, monkeypatch, isolated_home, machine)
    assert "[*] GNOME settings" in text and "[*] Terminator" in text  # the run reached both font users
    assert "Set up fonts" not in text and "[*] Fonts" not in text  # K-2: each module installs its own fonts
    assert "choose what to apply" in text and "[x] ★ recommended settings" in text  # D39: the overview screen first
    assert not CODE.search(text), CODE.search(text)
    assert "configs/" not in text and "data/" not in text
    assert [line for line in text.splitlines() if "already present" in line] == []
    lines = notes(text)
    assert lines, "a note the user must know is still shown"
    assert all(len(line) <= NOTE_MAX for line in lines), [line for line in lines if len(line) > NOTE_MAX]
    assert len(lines) == len(set(lines)), "the same note twice"
    assert [line for line in lines if line.endswith("…")] == [], "a note cut short loses its reason"
    # a dry run installs nothing: no ✓ "installed" line, the would-be count instead
    assert not re.search(r"✓ \S+: \d+ package\(s\) installed", text)
    # D39: the overview dry run stops after the summary (no per-module apply), so the would-be count is a plan line
    assert re.search(r"\n  • Install \d+ package\(s\) with \w+", text), "the would-be install line"
    assert "Installing applications" not in text and "ETA" not in text  # no progress bar in a dry run
    assert text.count("not rolled back automatically") <= 1  # one footnote under the summary
    assert "Restart systemd-journald" not in text and "Reload systemd" not in text  # helper steps only with -v
    assert "Make ~/.local/share/nautilus/scripts/Trash executable" not in text
    # the log file keeps every note as written (D30)
    events = read_log(sorted(paths.logs_dir.glob("*.jsonl"))[0])
    msgs = "\n".join(e["msg"] for e in events)
    assert "gno.conf · font Adwaita Sans" in msgs and "note: " in msgs
    # D39: a dry run applies nothing, so no module `result` event (which carried the "(D6)" rollback notes);
    # the attention block's rollback hint is in the log instead
    assert "linop rollback restores" in msgs
    # v4.3.2 K-1: a file diff is one line per file on the screen ("+3 −7 lines"), the log file keeps it whole
    assert not re.search(r"^\s+[-+]\[org/gnome", text, re.M)


@pytest.mark.parametrize("capped", [False, True], ids=["no-journald-cap", "journald-cap"])
@pytest.mark.parametrize("machine", sorted(MACHINES))
def test_verbose_dry_run_shows_every_note(console, paths, tmp_path, monkeypatch, isolated_home, machine, capped):
    text = dry_run(console, tmp_path, monkeypatch, isolated_home, machine, "-v",
                   journald=JOURNALD_CONTENT if capped else None)
    assert "gno.conf · font Adwaita Sans" in text and "terminator/config · font JetBrains Mono" in text
    # helper steps are back; the journald one only when the fake /etc has no cap yet (the host's /etc is never read)
    assert ("Restart systemd-journald" in text) is not capped
    assert ("already in place — nothing to do" in text) is capped
    assert "Reload systemd (zram generator)" in text
    assert "Installing applications" not in text  # still no progress bar: nothing is installed


# ------------------------------------------------------------------ the text rules
def test_plain_removes_codes_and_repository_folders():
    assert plain("Deploy configs/terminator/config to ~/.config/terminator/config byte-identical (D8)") == \
        "Deploy terminator/config to ~/.config/terminator/config byte-identical"
    assert plain("enabling it is the GNOME module's question (M6a, CFG-032)") == \
        "enabling it is the GNOME module's question"
    assert plain("no mapping in data/packages.toml") == "no mapping in packages.toml"
    assert plain("solid black (D18 default, profile wallpaper.mode)") == "solid black (default, profile wallpaper.mode)"
    assert plain("~/.config/kitty and /usr/share/data/x stay") == "~/.config/kitty and /usr/share/data/x stay"
    assert plain("Install 2 package(s) with apt (sudo)") == "Install 2 package(s) with apt (sudo)"


def test_brief_is_one_short_line_without_source_head_and_reasons():
    line = ("gno.conf · extension clipboard-indicator@tudmotu.com: unsupported — gnome-shell-extension-clipboard-"
            "indicator: not verified as a package; extensions are handled by the GNOME module (M6a) [enabling it is "
            "the GNOME module's question (M6a, CFG-032)]")
    short = brief(line)
    assert short.startswith("extension clipboard-indicator@tudmotu.com: unsupported")
    assert len("  note: " + short) <= NOTE_MAX and not CODE.search(short)
    assert brief("TRIM: unsupported here (no fstrim.timer unit from util-linux)") == "TRIM: unsupported here"
    assert brief("10 app(s) selected (presets: base; 1 single)") == "10 app(s) selected"


def _req(kind, name, **kw):
    return Requirement(id=f"x.{name}", dotfile="configs/gno.conf", ref="", desktop="gnome", kind=kind, name=name, **kw)


def test_resolver_note_has_a_meaningful_short_form():
    ext = Resolved(_req("extension", "clipboard-indicator@tudmotu.com", package="gnome-shell-extension-clipboard-"
                        "indicator", note="enabling it is the GNOME module's question (M6a, CFG-032)"),
                   "ubuntu", "unsupported", "gnome-shell-extension-clipboard-indicator: not verified as a package")
    note = ext.note
    assert note == ext.line and "(M6a, CFG-032)" in note  # -v and the log file keep the full line
    assert note.short == "extension clipboard-indicator: no package here — get it from extensions.gnome.org"
    assert short_note(note) == note.short and needs_attention(note.short)
    font = Resolved(_req("font", "Adwaita Mono", fallback="monospace"), "debian", "fallback",
                    "fontconfig monospace: JetBrains Mono → DejaVu Sans Mono (requested font first when installed; "
                    "D34e file written by the font manager, M5)")
    assert font.short == "font Adwaita Mono: not packaged here, fallback JetBrains Mono"
    theme = Resolved(_req("gtk-theme", "adw-gtk3-dark"), "fedora", "fallback",
                     "Adwaita-dark: gtk-theme is rendered as GTK3's built-in dark theme (D18 #1, owner 2026-11-30)")
    assert theme.short == "gtk-theme adw-gtk3-dark: fallback Adwaita-dark"
    present = Resolved(_req("icon-theme", "default"), "arch", "native", "provided by GNOME", present=True)
    assert not needs_attention(present.short)
    assert short_note("plain note without a short form (D8)") == "plain note without a short form"


@pytest.mark.parametrize("note, shown", [
    ("unavailable: adwaita-fonts: fonts-adwaita is not in the ubuntu repositories", True),
    ("skipped: Flathub not approved — com.google.Chrome", True),
    ("storage health: smartctl not installed — check skipped", True),
    ("Files: Ctrl+D works after Files restarts", True),
    ("font JetBrains Mono: fallback — fontconfig: JetBrains Mono → DejaVu Sans Mono", True),
    ("icon-theme default: already present", False),
    ("font Adwaita Sans: native — package fonts-adwaita", False),
    ("Bluetooth AutoEnable: already the default", False),
    ("wallpaper: none — solid black background; the private repo is not needed", False),
    ("10 app(s) selected, 10 package(s) in the queue, 0 already installed", False),
])
def test_only_notes_the_user_must_know_are_shown(note, shown):
    assert needs_attention(brief(note)) is shown


# ------------------------------------------------------------------ reporter
class Demo(Module):
    id, title, ask, summary = "demo.short", "Demo", "Run the demo", "demo"

    def plan(self, ctx, answers):
        return Plan(self.id)


def test_same_note_is_printed_once_per_run(make_ctx, console):
    ctx = make_ctx()
    reporter = Reporter(ctx.log)
    plan = Plan("demo.short", [Action("a", "do a", argv=("true",))],
                notes=["gno.conf · font X: fallback — DejaVu Sans", "font X: fallback — DejaVu Sans (D35)"])
    reporter.show_plan(Demo(), plan, False)
    reporter.show_plan(Demo(), Plan("demo.short", [Action("b", "do b", argv=("true",))],
                                    notes=["terminator/config · font X: fallback — DejaVu Sans"]), False)
    assert output(console).count("note: font X: fallback — DejaVu Sans") == 1


def test_helper_step_shows_only_with_verbose(make_ctx, console, paths):
    plan = Plan("demo.short", [Action("a", "Journal size cap", argv=("true",)),
                               Action("b", "Restart systemd-journald", argv=("true",), helper=True)])
    Reporter(make_ctx().log).show_plan(Demo(), plan, False)
    assert "Journal size cap" in output(console) and "Restart systemd-journald" not in output(console)
    verbose = Console(file=io.StringIO(), width=200)
    Reporter(RunLog(verbose, verbose=True)).show_plan(Demo(), plan, True)
    assert "Restart systemd-journald" in output(verbose)


def test_dconf_diff_is_one_line_per_key_full_diff_with_verbose_and_in_the_log(make_ctx, console, paths):
    """Owner 2026-12-11: the dconf action prints one line per changed key; -v prints the full diff; the log file
    always holds the full diff. A file overwrite is ONE line (v4.3.2 K-1)."""
    full = "-[s] apps=['a', 'b']\n+[s] apps=['a', 'c']\n-[s] n=1\n+[s] n=2\n"
    short = [("s apps: + c · − b", "s apps: + 1 · − 1"), ("s n: 1 → 2", "s n: 1 → 2")]
    plan = Plan("demo.short", [Action("dconf:gno.conf", "Load gno.conf", kind="dconf", diff=full, diff_short=short),
                               Action("file", "Write ~/.x", kind="file", diff="--- a\n+++ b\n-old\n+new\n")])
    ctx = make_ctx()
    Reporter(ctx.log).show_plan(Demo(), plan, False)
    text = output(console)
    assert "s apps: + c · − b" in text and "s n: 1 → 2" in text
    assert "+[s] apps" not in text and "-[s] n=1" not in text
    assert "1 line changed" in text and "-old" not in text and "+new" not in text  # K-1: one line per file
    log_text = paths.log_file("test-run").read_text(encoding="utf-8")
    assert "+[s] apps=['a', 'c']" in log_text and "-old\\n+new" in log_text  # the log file: every diff in full
    narrow = Console(file=io.StringIO(), width=30)
    Reporter(RunLog(narrow)).show_plan(Demo(), Plan("demo.short", [Action(
        "d", "Load", kind="dconf", diff=full, diff_short=[("folders/devtools apps: + aaaa, bbbb, cccc", "folders/d…: + 3")])]),
        False)
    assert "+ 3" in output(narrow) and "aaaa" not in output(narrow)
    verbose = Console(file=io.StringIO(), width=200)
    Reporter(RunLog(verbose, verbose=True)).show_plan(Demo(), plan, True)
    assert "+[s] apps=['a', 'c']" in output(verbose) and "-[s] n=1" in output(verbose)
    assert "-old" in output(verbose) and "+new" in output(verbose)  # -v: the full file diff (D10)



def test_dconf_key_list_drops_when_more_than_ten_keys_change(make_ctx, console, paths):
    """Owner 2026-12-13 (v4.3.2): a first run changes ~88 keys; the action line already counts them, so the
    key list is not printed (one hint line instead); -v and the log file still have every key."""
    keys = [(f"s k{i}: {i} → {i + 1}", f"s k{i}: {i} → {i + 1}") for i in range(SHORT_DIFF_MAX_KEYS + 1)]
    full = "".join(f"-[s] k{i}={i}\n+[s] k{i}={i + 1}\n" for i in range(SHORT_DIFF_MAX_KEYS + 1))
    plan = Plan("demo.short", [Action("dconf:gno.conf", "Load gno.conf: 11 of 11 keys change", kind="dconf",
                                      diff=full, diff_short=keys)])
    ctx = make_ctx()
    Reporter(ctx.log).show_plans([(Demo(), plan)], False)
    text = output(console)
    assert "11 of 11 keys change" in text and "s k0:" not in text and "-v shows the full diff" in text
    assert "+[s] k10=11" in paths.log_file("test-run").read_text(encoding="utf-8")
    few = Plan("demo.short", [Action("d", "Load", kind="dconf", diff=full, diff_short=keys[:SHORT_DIFF_MAX_KEYS])])
    narrow = Console(file=io.StringIO(), width=80)
    Reporter(RunLog(narrow)).show_plan(Demo(), few, False)
    assert "s k9: 9 → 10" in output(narrow)  # ten keys or fewer: one line per key, as before

# ------------------------------------------------------------------ v4.3.2 O1: summary lines never wrap
LONG = "Install the very long list of applications " + "and their fonts " * 8 + "(sudo)"
DIFF = "--- /x/.zshrc\n+++ /x/.zshrc\n" + "-old\n" * 7 + "+new\n" * 3


def demo_plan() -> Plan:
    reports = [Action(f"report.{n}", f"{n.title()} report (read-only)", kind="report", argv=("true",))
               for n in ("boot", "network", "disk", "memory", "services", "autostart")]
    return Plan("demo.short", [Action("long", LONG, argv=("true",)),
                               Action("zshrc", "Write ~/.zshrc", kind="file", diff=DIFF), *reports],
                notes=["storage health: smartctl not installed — check skipped " + "because the package " * 5])


@pytest.mark.parametrize("width", [60, 80])
def test_summary_lines_never_wrap(width, tmp_path):
    """60 and 80 columns: every summary line is one terminal line (rows = logical lines), cut with "…"."""
    narrow = Console(file=io.StringIO(), width=width, force_terminal=False, highlight=False)
    log = RunLog(narrow, tmp_path / "log.jsonl")
    Reporter(log).show_plans([(Demo(), demo_plan())], False)
    lines = output(narrow).splitlines()
    # [*] head · 6 read-only reports · long action · file action · its diff line · note · the -v hint
    assert len(lines) == 7, lines
    assert all(len(line) <= width for line in lines)
    assert lines[1] == "  • 6 read-only reports" and "Boot report" not in output(narrow)
    assert lines[2].endswith("…") and lines[3] == "  • Write ~/.zshrc"
    assert lines[4].strip() == "/x/.zshrc: +3 −7 lines"
    assert lines[-1].strip() == "-v shows the full diff"
    log.close()
    events = "\n".join(str(e) for e in read_log(tmp_path / "log.jsonl"))
    assert LONG in events and "+new" in events and "Boot report (read-only)" in events  # the file is never cut


def test_verbose_summary_gives_the_full_text(tmp_path):
    wide = Console(file=io.StringIO(), width=60, force_terminal=False, highlight=False)
    Reporter(RunLog(wide, verbose=True)).show_plans([(Demo(), demo_plan())], True)
    text = output(wide).replace("\n", " ")
    assert "(sudo)" in text and "Boot report (read-only)" in text and "+new" in text
    assert "-v shows the full diff" not in text


@pytest.mark.parametrize("diff, text", [
    ("--- a\n+++ b\n-x\n+y\n", "1 line changed"),
    ("--- a\n+++ b\n-x\n-y\n+z\n", "+1 −2 lines"),
    ("--- a\n+++ b\n+x\n+y\n", "+2 lines"),
    ("--- a\n+++ b\n-x\n-y\n+u\n+v\n", "2 lines changed"),
])
def test_stat_text_counts_added_and_removed_lines(diff, text):
    from fai_linop.dotfiles.diff import stat_text
    assert stat_text(diff) == text


def test_rollback_sentence_is_one_footnote_without_code(make_ctx, console):
    results = [ModuleResult("a", done=["x"], messages=["package installs are not rolled back automatically (D6)"]),
               ModuleResult("b", done=["y"], messages=["font packages are not rolled back automatically (D6)"])]
    Reporter(make_ctx().log).show_report(results, dry_run=False)  # a dry run installed nothing: no footnote
    text = output(console)
    assert text.count("rolled back automatically") == 1 and ROLLBACK_FOOTNOTE in text and "(D6)" not in text


# ------------------------------------------------------------------ progress
def test_dry_run_draws_no_progress_bar():
    console = Console(file=io.StringIO(), width=200, force_terminal=False)
    with track(console, "Installing", total=2, show=False) as bar:
        bar.advance(1, where="zsh")
        bar.advance(1)
    assert output(console) == "" and bar.completed == 2


def test_narrow_terminal_drops_rate_and_eta():
    console = Console(file=io.StringIO(), width=WIDE - 30, force_terminal=False)
    with track(console, "Installing", total=2) as bar:
        bar.advance(2, where="zsh")
    text = output(console)
    assert "100%" in text and "2/2" in text and "ETA" not in text and "/s" not in text
    assert "0:00:00" in text  # elapsed time stays: a long download is visibly alive
    assert all(len(line) <= WIDE - 30 for line in text.splitlines())
