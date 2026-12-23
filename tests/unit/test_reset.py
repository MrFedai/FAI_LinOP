"""Smart Factory Reset (D19, REC-001…REC-008): explicit plan, protected set (debloat/protected.py) for packages AND
configs, verified backup first (incl. `dconf dump /`), typed confirmation. FakeRunner + tmp_path only."""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest

from fai_linop.core.errors import ExitCode
from fai_linop.core.journal import Journal, read_journal
from fai_linop.recovery.commands import run_reset
from fai_linop.recovery.reset import DCONF_DUMP_FILE, PACKAGES_FILE, WORD, ResetModule, ResetPlan, linop_installed
from fai_linop.recovery.runs import load_run
from fai_linop.ui.menu import ConsoleUI
from helpers import output
from m9kit import assert_no_broad, bare, m9_ctx, mutating_argvs

INSTALLED = ("btop", "fastfetch", "neovim", "sudo")
DCONF = {"dconf": "/usr/bin/dconf"}


@pytest.fixture(autouse=True)
def owner(monkeypatch):
    monkeypatch.setattr("getpass.getuser", lambda: "arcontest")  # the m5kit FakeRunner's getent user


def home_with_configs(home: Path) -> None:
    for rel in (".config/btop/btop.conf", ".config/fastfetch/config.jsonc", ".config/nvim/init.lua",
                ".config/vlc/vlcrc", ".config/random-app/settings"):
        path = home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{rel}\n")
    (home / ".config/btop/btop.conf").chmod(0o600)
    os.symlink("btop.conf", home / ".config/btop/link.conf")


def record_install(ctx, *names, run_id="20261101T100000-earlier") -> None:
    """An earlier FAI_LinOP run that installed ``names`` (apps/install.py: the names on the STARTED entry)."""
    with Journal(ctx.paths.journal_file(run_id), run_id=run_id) as journal:
        journal.record("apps.install", "install.pacman", "started", kind="package", phase="apply",
                       packages=list(names))
        journal.record("apps.install", "install.pacman", "completed", kind="package", phase="apply", rc=0)


def reset_ctx(make_ctx, tmp_path, *, dry_run=False, installed=INSTALLED, programs=None,
              ours=("btop", "fastfetch")):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed=installed, programs={**DCONF, **(programs or {})},
                         dry_run=dry_run)
    runner.on(["dconf", "dump", "/"], stdout="[org/gnome/desktop/interface]\ncolor-scheme='prefer-dark'\n")
    if ours:
        record_install(ctx, *ours)
    home = tmp_path / "home"
    home_with_configs(home)
    return ctx, runner, home


def plan_for(ctx, home, **answers) -> ResetPlan:
    plan = ResetModule(home=home).plan(ctx, answers)
    assert isinstance(plan, ResetPlan)
    return plan


# ===================================================================== plan
def test_plan_lists_every_path_by_name_without_guessing(make_ctx, tmp_path):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    plan = plan_for(ctx, home)
    assert sorted(plan.configs) == [str(home / ".config/btop"), str(home / ".config/fastfetch")]
    # vlc / random-app have no entry in the explicit table: kept, no ~/.config/<pkg> guessing (D19)
    assert not any("vlc" in p or "random-app" in p for p in plan.configs)
    configs = next(a for a in plan.actions if a.id == "reset.configs")
    assert configs.details == plan.configs
    assert plan.actions[0].id == "reset.backup" and "dconf dump /" in plan.actions[0].details
    assert mutating_argvs(runner) == []  # planning changes nothing


def test_protected_package_keeps_its_config_with_the_reason(make_ctx, tmp_path):
    ctx, _, home = reset_ctx(make_ctx, tmp_path)
    plan = plan_for(ctx, home)
    assert str(home / ".config/nvim") not in plan.configs
    kept = [k for k in plan.kept_configs if ".config/nvim" in k]
    assert kept and "protected (" in kept[0] and "config kept" in kept[0]
    assert any(n.startswith("kept: ") and ".config/nvim" in n for n in plan.notes)


def test_packages_listed_by_name_protected_never_removed(make_ctx, tmp_path):
    ctx, _, home = reset_ctx(make_ctx, tmp_path)
    plan = plan_for(ctx, home, remove_packages=True)
    assert plan.native == ["btop", "fastfetch"]
    assert plan.native_cmd == ("pacman", "-Rs", "--noconfirm", "btop", "fastfetch")
    assert any(p.startswith("neovim (") for p in plan.protected)
    action = next(a for a in plan.actions if a.id == "reset.packages")
    assert action.details == ["btop", "fastfetch"] and action.reversible is False


def test_dependency_impact_on_a_protected_package_drops_the_removal(make_ctx, tmp_path):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    runner.on(["pacman", "-Rsp"], prefix=True, stdout="btop\nfastfetch\nsudo\n")
    plan = plan_for(ctx, home, remove_packages=True)
    assert plan.native == [] and plan.native_cmd == ()
    assert not any(a.id == "reset.packages" for a in plan.actions)
    assert any(n.startswith("packages: ") and "protected packages: sudo" in n for n in plan.notes)


def test_unknown_dependency_impact_drops_the_removal(make_ctx, tmp_path):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    runner.on(["pacman", "-Rsp"], prefix=True, returncode=1, stderr="error: database is locked\n")
    plan = plan_for(ctx, home, remove_packages=True)
    assert plan.native == [] and plan.native_cmd == ()
    assert not any(a.id == "reset.packages" for a in plan.actions)
    assert any("dependency impact unknown" in n and "database is locked" in n for n in plan.notes)


def test_installed_target_without_journal_record_is_kept(make_ctx, tmp_path):
    # btop came from FAI_LinOP (journal), fastfetch from the distribution / the user: kept, listed
    ctx, _, home = reset_ctx(make_ctx, tmp_path, ours=("btop",))
    plan = plan_for(ctx, home, remove_packages=True)
    assert plan.native == ["btop"] and plan.native_cmd == ("pacman", "-Rs", "--noconfirm", "btop")
    assert plan.not_ours == ["fastfetch"]
    assert "kept: fastfetch: not installed by FAI_LinOP" in plan.notes
    assert next(a for a in plan.actions if a.id == "reset.packages").details == ["btop"]


def test_no_journal_means_no_native_removal(make_ctx, tmp_path):
    ctx, _, home = reset_ctx(make_ctx, tmp_path, ours=())
    plan = plan_for(ctx, home, remove_packages=True)
    assert plan.native == [] and sorted(plan.not_ours) == ["btop", "fastfetch"]
    assert not any(a.id == "reset.packages" for a in plan.actions)


def test_dry_run_and_removal_records_do_not_count_as_installed(make_ctx, tmp_path):
    ctx, _, home = reset_ctx(make_ctx, tmp_path, ours=())
    with Journal(ctx.paths.journal_file("20261102T100000-other"), run_id="other") as journal:
        journal.record("apps.install", "install.pacman", "started", kind="package", phase="apply",
                       packages=["btop"])
        journal.record("apps.install", "install.pacman", "completed", kind="package", phase="apply", dry_run=True)
        journal.record("recovery.reset", "reset.packages", "completed", kind="package", phase="apply",
                       packages=["fastfetch"])
    plan = plan_for(ctx, home, remove_packages=True)
    assert plan.native == [] and sorted(plan.not_ours) == ["btop", "fastfetch"]


def test_removal_list_is_shown_before_the_typed_word(make_ctx, tmp_path, console):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    runner.on(["pacman", "-Qdtq"], stdout="libfoo\n")
    # start? yes -> remove packages? yes -> orphans? yes -> shell/gnome? no -> typed word (wrong)
    ui = ConsoleUI(ctx.log, stream=io.StringIO("y\ny\ny\nn\nnope\n"))
    code = run_reset(ctx, ui, confirm=None, interactive=True, module=ResetModule(home=home))
    text = output(console)
    assert code == ExitCode.ABORTED and mutating_argvs(runner) == []
    before = text[:text.index(f"Type {WORD}")]
    assert all(name in before for name in ("btop", "fastfetch", "libfoo"))


def test_orphans_listed_and_protected_orphans_stay(make_ctx, tmp_path):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    runner.on(["pacman", "-Qdtq"], stdout="libfoo\nsudo\n")
    plan = plan_for(ctx, home, orphans=True)
    assert plan.orphans == ["libfoo"] and plan.orphan_cmd == ("pacman", "-Rs", "--noconfirm", "libfoo")
    assert any(p.startswith("sudo (orphan,") for p in plan.protected)
    assert_no_broad([plan.orphan_cmd])  # never `pacman -Rns $(pacman -Qdtq)`


def test_gnome_part_resets_named_keys_never_the_whole_database(make_ctx, tmp_path):
    ctx, _, home = reset_ctx(make_ctx, tmp_path)
    (home / ".zshrc").write_text("zsh")
    plan = plan_for(ctx, home, shell_gnome=True)
    assert plan.shell_paths == [str(home / ".zshrc")]
    assert plan.dconf_keys and all(k.count("/") >= 2 and k != "/" for k in plan.dconf_keys)
    assert "/org/gnome/desktop/interface/color-scheme" in plan.dconf_keys


# ===================================================================== typed confirmation
def test_validate_needs_the_exact_word(make_ctx, tmp_path):
    ctx, _, _ = reset_ctx(make_ctx, tmp_path)
    module = ResetModule()
    assert module.validate(ctx, {"confirm": "clean"}) and module.validate(ctx, {})
    assert module.validate(ctx, {"confirm": WORD}) == []


def test_non_interactive_without_confirmation_is_refused(make_ctx, tmp_path, console):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    ui = ConsoleUI(ctx.log, stream=io.StringIO(""))
    code = run_reset(ctx, ui, confirm=None, interactive=False, module=ResetModule(home=home))
    assert code == ExitCode.USAGE and "--confirm CLEAN" in output(console)
    assert mutating_argvs(runner) == [] and (home / ".config/btop").is_dir()


def test_wrong_typed_word_changes_nothing(make_ctx, tmp_path):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    # start? yes -> remove packages? no -> orphans? no -> shell/gnome? no -> typed word
    ui = ConsoleUI(ctx.log, stream=io.StringIO("y\nn\nn\nn\nclean\n"))
    code = run_reset(ctx, ui, confirm=None, interactive=True, module=ResetModule(home=home))
    assert code == ExitCode.ABORTED
    assert mutating_argvs(runner) == [] and (home / ".config/btop").is_dir()
    assert not (ctx.backup.root / DCONF_DUMP_FILE).exists()


def test_dry_run_changes_nothing(make_ctx, tmp_path):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path, dry_run=True)
    ui = ConsoleUI(ctx.log, stream=io.StringIO(""))
    assert run_reset(ctx, ui, confirm=None, interactive=False, module=ResetModule(home=home)) == 0
    assert (home / ".config/btop/btop.conf").is_file() and not ctx.backup.root.exists()
    assert [c for c in runner.calls if c.mutating and c.executed] == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_unreadable_journal_is_not_counted_and_reset_goes_on(make_ctx, tmp_path):
    """v4.1.2 #8: a run whose journal cannot be read is skipped; the other runs still count."""
    ctx, _, _ = reset_ctx(make_ctx, tmp_path)
    broken = ctx.paths.journal_file("20260101-000000-aaaa")
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("{}\n")
    broken.chmod(0)
    try:
        names = linop_installed(ctx)
    finally:
        broken.chmod(0o600)
    assert {"btop", "fastfetch"} <= names


def test_reset_questions_are_short_with_a_detail_line(make_ctx, tmp_path):
    ctx, _, _ = reset_ctx(make_ctx, tmp_path)
    for q in ResetModule().questions(ctx):
        assert len(q.prompt) <= 50 and "(" not in q.prompt and not q.prompt.startswith("Also"), q.prompt
        assert q.detail, q.key


# ===================================================================== apply + rollback
def test_backup_first_then_delete_then_rollback_restores(make_ctx, tmp_path):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    ui = ConsoleUI(ctx.log, stream=io.StringIO(""))
    module = ResetModule(home=home)
    code = run_reset(ctx, ui, confirm=WORD, interactive=False, module=module)
    assert code == 0
    assert not (home / ".config/btop").exists() and not (home / ".config/fastfetch").exists()
    assert (home / ".config/nvim/init.lua").is_file() and (home / ".config/vlc/vlcrc").is_file()
    dump = ctx.backup.root / DCONF_DUMP_FILE
    assert "color-scheme" in dump.read_text() and (ctx.backup.root / PACKAGES_FILE).is_file()
    for backup in (dump, ctx.backup.root / PACKAGES_FILE):  # v4.1.2 #203: reset backups are owner-only
        assert backup.stat().st_mode & 0o777 == 0o600
    calls = [bare(c.argv) for c in runner.calls]
    assert ("dconf", "dump", "/") in calls
    assert_no_broad(mutating_argvs(runner))  # no `dconf reset -f /`
    entries = read_journal(ctx.journal.path)
    actions = [e["action"] for e in entries if e["module"] == module.id and e["status"] == "completed"]
    assert actions.index("reset.backup") < actions.index("reset.configs")

    result = module.rollback(ctx, [e for e in entries if e["module"] == module.id])
    assert result.status == "completed"
    conf = home / ".config/btop/btop.conf"
    assert conf.read_text() == ".config/btop/btop.conf\n" and conf.stat().st_mode & 0o777 == 0o600
    assert os.readlink(home / ".config/btop/link.conf") == "btop.conf"


def test_failed_backup_deletes_nothing(make_ctx, tmp_path, monkeypatch):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    monkeypatch.setattr(ctx.backup, "verify_all", lambda records=None: ["backup of x is corrupt"])
    module = ResetModule(home=home)
    plan = module.plan(ctx, {})
    result = module.apply(ctx, plan)
    assert result.status == "failed" and "nothing deleted" in result.messages[0]
    assert (home / ".config/btop/btop.conf").is_file()
    assert mutating_argvs(runner) == []


def test_package_removal_runs_listed_command_and_is_not_reinstalled_on_rollback(make_ctx, tmp_path):
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    module = ResetModule(home=home)
    plan = module.plan(ctx, {"remove_packages": True})
    module.apply(ctx, plan)
    assert ("pacman", "-Rs", "--noconfirm", "btop", "fastfetch") in mutating_argvs(runner)
    runner.calls.clear()
    entries = [e for e in read_journal(ctx.journal.path) if e["module"] == module.id]
    result = module.rollback(ctx, entries)
    assert any("NOT reinstalled" in m and "btop" in m for m in result.messages)
    assert not any(a[:2] == ("pacman", "-S") for a in mutating_argvs(runner))


def test_a_partly_done_reset_is_journaled_as_partial(make_ctx, tmp_path):
    """V35 (V5): the status stays "failed" for older readers, the extra field says part of the work was done."""
    ctx, runner, home = reset_ctx(make_ctx, tmp_path)
    runner.on(["pacman", "-Rs", "--noconfirm"], prefix=True, returncode=1, stderr="failed")
    ui = ConsoleUI(ctx.log, stream=io.StringIO("y\ny\nn\nn\n"))
    run_reset(ctx, ui, confirm=WORD, interactive=True, module=ResetModule(home=home))
    assert not (home / ".config/btop").exists()
    last = [e for e in read_journal(ctx.journal.path) if e["action"] == "module"][-1]
    assert (last["status"], last.get("partial")) == ("failed", True)
    assert load_run(ctx.paths, ctx.journal.run_id).partial
