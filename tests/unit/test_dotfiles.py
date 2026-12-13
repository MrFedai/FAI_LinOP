"""Dotfile manager safety (D8, D10, D11, CFG-001…CFG-003): FakeRunner + tmp_path only, never the real HOME."""

from __future__ import annotations

import ast
import io
import shutil
from pathlib import Path

import pytest

from fai_linop.cli import main
from fai_linop.core.errors import BackupError, PlanError
from fai_linop.core.journal import read_journal
from fai_linop.core.log import read_log
from fai_linop.core.runner import FakeRunner
from fai_linop.dotfiles import capture as cap
from fai_linop.dotfiles import deploy as dep
from fai_linop.dotfiles.substitute import AXSHELL_SOURCE, LINOP_SOURCE, MONITOR_BEGIN, Inputs, monitor_block
from helpers import output

REPO = Path(__file__).resolve().parents[2]
CONFIGS = REPO / "configs"
TERMINATOR = (CONFIGS / "terminator" / "config").read_bytes()


def inputs(home: Path, **kw) -> Inputs:
    return Inputs("arcontest", home, monitor_block=monitor_block([], []), **kw)


def deploy(ctx, home, names=("terminator",), **kw):
    plan = dep.plan_deploy(names, inputs(home, **kw), home=home)
    dep.show(plan, ctx.log)
    return plan, dep.write_changes(plan, journal=ctx.journal, backup=ctx.backup, dry_run=ctx.dry_run)


def configs_snapshot() -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in CONFIGS.rglob("*") if p.is_file()}


# ------------------------------------------------------------------ deploy
def test_first_deploy_creates_and_journals(make_ctx, isolated_home, paths):
    ctx = make_ctx()
    plan, result = deploy(ctx, isolated_home)
    target = isolated_home / ".config/terminator/config"
    assert result.written == ["terminator"] and target.read_bytes() == TERMINATOR
    entries = read_journal(paths.journal_file("test-run"))
    assert [e["status"] for e in entries] == ["started", "completed"]
    assert entries[0]["created"] is True and entries[0]["module"] == "dotfiles"


def test_second_deploy_changes_nothing(make_ctx, isolated_home, paths):
    ctx = make_ctx()
    deploy(ctx, isolated_home)
    target = isolated_home / ".config/terminator/config"
    before = (target.stat().st_mtime_ns, len(read_journal(paths.journal_file("test-run"))))
    plan, result = deploy(ctx, isolated_home)
    assert plan.pending == [] and result.written == [] and result.unchanged == ["terminator"]
    assert (target.stat().st_mtime_ns, len(read_journal(paths.journal_file("test-run")))) == before


def test_dry_run_writes_nothing(make_ctx, isolated_home, paths):
    ctx = make_ctx(dry_run=True)
    target = isolated_home / ".config/terminator/config"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"my own config\n")
    plan, result = deploy(ctx, isolated_home)
    assert plan.pending and result.written == []
    assert target.read_bytes() == b"my own config\n"
    assert not paths.runs_dir.exists()  # no journal, no backup (only the log file is written)
    assert ctx.runner.executed_mutating == []


def test_no_overwrite_without_the_diff_shown(make_ctx, isolated_home):
    ctx = make_ctx()
    target = isolated_home / ".config/terminator/config"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"mine\n")
    plan = dep.plan_deploy(["terminator"], inputs(isolated_home), home=isolated_home)
    with pytest.raises(PlanError, match="diff was not shown"):
        dep.write_changes(plan, journal=ctx.journal, backup=ctx.backup, dry_run=False)
    assert target.read_bytes() == b"mine\n"


def test_overwrite_shows_diff_and_journals_backup_before_writing(make_ctx, isolated_home, console, monkeypatch):
    ctx = make_ctx()
    target = isolated_home / ".config/terminator/config"
    target.parent.mkdir(parents=True)
    target.write_bytes(TERMINATOR.replace(b"#241f31", b"#000000"))
    seen = []
    real_write = dep.write_atomic

    def spy(path, data):
        started = [e for e in ctx.journal.entries if e["status"] == "started"]
        seen.append(started[-1])
        assert Path(started[-1]["backup"]).read_bytes() == path.read_bytes()  # verified copy exists already
        real_write(path, data)

    monkeypatch.setattr(dep, "write_atomic", spy)
    plan, result = deploy(ctx, isolated_home)
    assert result.written == ["terminator"] and target.read_bytes() == TERMINATOR
    text = output(console)
    assert "terminator: update ~/.config/terminator/config, 1 line changed (backup first)" in text  # K-1
    log_text = ctx.log.path.read_text(encoding="utf-8")  # the full diff: always in the log file (D10)
    assert '-    background_color = \\"#000000\\"' in log_text and '+    background_color = \\"#241f31\\"' in log_text
    assert seen and seen[0]["backup"] and seen[0]["before"] != seen[0]["after"]
    record = ctx.backup.get(target)
    assert record is not None and b"#000000" in Path(record.copy).read_bytes()


def test_failed_backup_means_no_write(make_ctx, isolated_home, monkeypatch):
    ctx = make_ctx()
    target = isolated_home / ".config/terminator/config"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"mine\n")

    def broken(path):
        raise BackupError("disk full")

    monkeypatch.setattr(ctx.backup, "backup", broken)
    _, result = deploy(ctx, isolated_home)
    assert result.failed == ["terminator"] and target.read_bytes() == b"mine\n"
    assert [e["status"] for e in ctx.journal.entries] == ["failed"]


def test_symlinked_or_changed_targets_are_not_touched(make_ctx, isolated_home, tmp_path):
    ctx = make_ctx()
    real = tmp_path / "stow" / "config"
    real.parent.mkdir()
    real.write_bytes(b"managed by stow\n")
    target = isolated_home / ".config/terminator/config"
    target.parent.mkdir(parents=True)
    target.symlink_to(real)
    _, result = deploy(ctx, isolated_home)
    assert result.failed == ["terminator"] and target.is_symlink() and real.read_bytes() == b"managed by stow\n"
    target.unlink()
    target.write_bytes(b"v1\n")
    plan = dep.plan_deploy(["terminator"], inputs(isolated_home), home=isolated_home)
    dep.show(plan, ctx.log)
    target.write_bytes(b"v2 edited meanwhile\n")
    result = dep.write_changes(plan, journal=ctx.journal, backup=ctx.backup, dry_run=False)
    assert result.failed == ["terminator"] and target.read_bytes() == b"v2 edited meanwhile\n"


def test_rendering_that_breaks_d18_is_refused(isolated_home, monkeypatch):
    monkeypatch.setattr(dep, "render", lambda rule, source, inputs: source + b"extra = 1\n")
    with pytest.raises(PlanError, match="violates D8/D18"):
        dep.plan_deploy(["terminator"], inputs(isolated_home), home=isolated_home)


def test_hyprland_set_with_linop_colors_and_permissions_kept(make_ctx, isolated_home):
    ctx = make_ctx()
    lock = isolated_home / ".config/hypr/hyprlock.conf"
    lock.parent.mkdir(parents=True)
    lock.write_bytes(b"old\n")
    lock.chmod(0o600)
    _, result = deploy(ctx, isolated_home, names=("hyprland", "hypridle", "hyprlock", "linop-colors"))
    assert sorted(result.written) == ["hypridle", "hyprland", "hyprlock", "linop-colors"]
    assert lock.read_text().splitlines()[0] == LINOP_SOURCE and (lock.stat().st_mode & 0o777) == 0o600
    assert (isolated_home / ".config/hypr/linop-colors.conf").read_bytes() == (CONFIGS / "hypr/linop-colors.conf").read_bytes()
    assert MONITOR_BEGIN in (isolated_home / ".config/hypr/hyprland.conf").read_text()


def test_gno_is_not_a_file_deploy(isolated_home):
    plan = dep.plan_deploy(["gno"], inputs(isolated_home), home=isolated_home)
    assert plan.changes == [] and "dconf" in plan.notes[0]


def test_selection_follows_the_profile(make_ctx, isolated_home):
    owner = (REPO / "profiles" / "mrfedai.toml").read_text()
    assert dep.selected(make_ctx(profile_text=owner).profile, isolated_home) == ["terminator"]  # D26: no Hyprland
    hypr = make_ctx(profile_text='[desktop]\nprimary = "hyprland"\n[terminal]\nemulator = "kitty"\n').profile
    assert dep.selected(hypr, isolated_home) == ["hyprland", "hypridle", "hyprlock", "linop-colors"]
    ax = isolated_home / ".config/Ax-Shell/config/hypr/colors.conf"
    ax.parent.mkdir(parents=True)
    ax.write_text("$primary = rgb(000000)\n")
    assert "linop-colors" not in dep.selected(hypr, isolated_home)
    assert dep.inputs_from(hypr, user="u", home=isolated_home).axshell is True


def test_deploy_never_writes_the_repo(make_ctx, isolated_home):
    before = configs_snapshot()
    deploy(make_ctx(), isolated_home, names=("terminator", "hyprland", "hypridle", "hyprlock", "linop-colors"))
    assert configs_snapshot() == before


# ------------------------------------------------------------------ capture (D11)
@pytest.fixture
def repo_copy(tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(CONFIGS, root / "configs")
    return root


def test_capture_reverses_generated_parts_and_keeps_owner_edits(make_ctx, isolated_home, repo_copy):
    ctx = make_ctx()
    deploy(ctx, isolated_home, names=("hyprland", "hyprlock"))
    live = isolated_home / ".config/hypr/hyprland.conf"
    live.write_text(live.read_text().replace("$mainMod = ALT", "$mainMod = SUPER"))
    plan = cap.plan_capture(["hyprland", "hyprlock"], home=isolated_home, repo_root=repo_copy)
    statuses = {c.name: c.status for c in plan.changes}
    assert statuses == {"hyprland": "update", "hyprlock": "same"}  # hyprlock: linop line -> Ax-Shell line again
    dep.show(plan, ctx.log)
    result = dep.write_changes(plan, journal=ctx.journal, backup=ctx.backup, dry_run=False)
    assert result.written == ["hyprland"]
    repo_file = (repo_copy / "configs/hypr/hyprland.conf").read_text()
    original = (CONFIGS / "hypr/hyprland.conf").read_text()
    assert repo_file == original.replace("$mainMod = ALT", "$mainMod = SUPER")  # monitor lines restored
    assert MONITOR_BEGIN not in repo_file and AXSHELL_SOURCE in (repo_copy / "configs/hypr/hyprlock.conf").read_text()
    assert ctx.backup.get(repo_copy / "configs/hypr/hyprland.conf") is not None


def test_capture_of_missing_files_and_gno(isolated_home, repo_copy):
    plan = cap.plan_capture(["terminator", "gno"], home=isolated_home, repo_root=repo_copy)
    assert plan.changes == [] and len(plan.notes) == 2
    assert cap.deployed(isolated_home) == []


def test_capture_is_never_called_outside_the_cli():
    """D11: only `linop dotfiles capture` reaches the capture module."""
    users = []
    for path in sorted((REPO / "fai_linop").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and (
                    node.module == "fai_linop.dotfiles.capture"
                    or (node.module == "fai_linop.dotfiles" and any(a.name == "capture" for a in node.names))):
                users.append(path.relative_to(REPO).as_posix())
    assert users == ["fai_linop/cli.py"]


# ------------------------------------------------------------------ CLI
def run(console, *args, stdin=""):
    return main(list(args), console=console, runner=FakeRunner(), system="Linux", euid=1000,
                stdin=io.StringIO(stdin))


def test_cli_deploy_dry_run_and_real(console, isolated_home, paths):
    target = isolated_home / ".config/terminator/config"
    assert run(console, "--dry-run", "dotfiles", "deploy") == 0
    assert not target.exists() and not paths.runs_dir.exists()
    assert "would be written; nothing was changed" in output(console)
    assert run(console, "dotfiles", "deploy", "--yes") == 0
    assert target.read_bytes() == TERMINATOR
    assert run(console, "dotfiles", "deploy", "--yes") == 0
    assert "up to date" in output(console)


def test_cli_deploy_asks_and_no_means_nothing(console, isolated_home):
    target = isolated_home / ".config/terminator/config"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"mine\n")
    assert run(console, "dotfiles", "deploy", "terminator", stdin="n\n") == 0
    assert target.read_bytes() == b"mine\n"
    text = output(console)
    assert "Nothing written." in text
    # v4.3.2 K-1: one line per file, the full diff with -v and always in the log file
    assert "-mine" not in text and "terminator: update ~/.config/terminator/config, +" in text
    assert "-v shows the full diff" in text


def test_cli_full_diff_with_verbose_and_always_in_the_log(console, isolated_home, paths):
    target = isolated_home / ".config/terminator/config"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"mine\n")
    assert run(console, "dotfiles", "diff") == 0
    assert "-mine" not in output(console)
    assert "-mine" in "\n".join(str(e) for e in read_log(sorted(paths.logs_dir.glob("*.jsonl"))[-1]))
    assert run(console, "-v", "dotfiles", "diff") == 0
    assert "-mine" in output(console) and "+[global_config]" in output(console)


def test_cli_diff_is_read_only(console, isolated_home, paths):
    target = isolated_home / ".config/terminator/config"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"mine\n")
    assert run(console, "dotfiles", "diff") == 0
    assert target.read_bytes() == b"mine\n" and not paths.runs_dir.exists()
    assert "terminator: update ~/.config/terminator/config" in output(console)  # one line per file (K-1)


def test_cli_capture_needs_explicit_consent(console, isolated_home, repo_copy, monkeypatch):
    monkeypatch.setattr("fai_linop.cli.REPO_ROOT", repo_copy)
    live = isolated_home / ".config/terminator/config"
    live.parent.mkdir(parents=True)
    live.write_bytes(TERMINATOR.replace(b"0.95", b"0.80"))
    repo_file = repo_copy / "configs/terminator/config"
    assert run(console, "dotfiles", "capture", stdin="\n") == 0  # default answer is No
    assert repo_file.read_bytes() == TERMINATOR
    assert run(console, "--dry-run", "dotfiles", "capture", "--yes") == 0
    assert repo_file.read_bytes() == TERMINATOR
    assert run(console, "dotfiles", "capture", "--yes") == 0
    assert repo_file.read_bytes() == live.read_bytes()
    assert "INTO the repository" in output(console)


def test_cli_rejects_unknown_names_and_missing_action(console):
    assert run(console, "dotfiles", "deploy", "gno.conf") == 2
    assert run(console, "dotfiles") == 2
