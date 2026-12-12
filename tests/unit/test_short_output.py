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
from fai_linop.require.resolver import Requirement, Resolved
from fai_linop.ui.menu import ConsoleUI, _Answers
from fai_linop.ui.progress import WIDE, track
from fai_linop.ui.report import ROLLBACK_FOOTNOTE, Reporter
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


def dry_run(console, tmp_path, monkeypatch, home, machine, *flags):
    release, family, programs = MACHINES[machine]
    sr = SysRoot(tmp_path / "root").os_release(release).basics().nvme("0")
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
    assert "linop rollback restores it" in msgs


@pytest.mark.parametrize("machine", sorted(MACHINES))
def test_verbose_dry_run_shows_every_note(console, paths, tmp_path, monkeypatch, isolated_home, machine):
    text = dry_run(console, tmp_path, monkeypatch, isolated_home, machine, "-v")
    assert "gno.conf · font Adwaita Sans" in text and "terminator/config · font JetBrains Mono" in text
    # helper steps are back; which one depends on the host /etc (O1: a host with the journald cap shows only zram)
    assert "Restart systemd-journald" in text or "Reload systemd (zram generator)" in text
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
    always holds the full diff. A file overwrite keeps its full diff (D10)."""
    full = "-[s] apps=['a', 'b']\n+[s] apps=['a', 'c']\n-[s] n=1\n+[s] n=2\n"
    short = [("s apps: + c · − b", "s apps: + 1 · − 1"), ("s n: 1 → 2", "s n: 1 → 2")]
    plan = Plan("demo.short", [Action("dconf:gno.conf", "Load gno.conf", kind="dconf", diff=full, diff_short=short),
                               Action("file", "Write ~/.x", kind="file", diff="--- a\n+++ b\n-old\n+new\n")])
    ctx = make_ctx()
    Reporter(ctx.log).show_plan(Demo(), plan, False)
    text = output(console)
    assert "s apps: + c · − b" in text and "s n: 1 → 2" in text
    assert "+[s] apps" not in text and "-[s] n=1" not in text
    assert "-old" in text and "+new" in text  # D10: the file diff is unchanged
    assert "+[s] apps=['a', 'c']" in paths.log_file("test-run").read_text(encoding="utf-8")
    narrow = Console(file=io.StringIO(), width=30)
    Reporter(RunLog(narrow)).show_plan(Demo(), Plan("demo.short", [Action(
        "d", "Load", kind="dconf", diff=full, diff_short=[("folders/devtools apps: + aaaa, bbbb, cccc", "folders/d…: + 3")])]),
        False)
    assert "+ 3" in output(narrow) and "aaaa" not in output(narrow)
    verbose = Console(file=io.StringIO(), width=200)
    Reporter(RunLog(verbose, verbose=True)).show_plan(Demo(), plan, True)
    assert "+[s] apps=['a', 'c']" in output(verbose) and "-[s] n=1" in output(verbose)


def test_rollback_sentence_is_one_footnote_without_code(make_ctx, console):
    results = [ModuleResult("a", done=["x"], messages=["package installs are not rolled back automatically (D6)"]),
               ModuleResult("b", done=["y"], messages=["font packages are not rolled back automatically (D6)"])]
    Reporter(make_ctx().log).show_report(results, dry_run=True)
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
