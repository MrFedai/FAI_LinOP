"""Zsh + Oh-My-Zsh (TRM-011…TRM-016): managed ~/.zshrc block, pinned clones, chsh only when needed.
FakeRunner + tmp HOME only: no git clone, no chsh, no package install really runs."""

from __future__ import annotations

import pytest

from fai_linop.core.errors import PlanError
from fai_linop.core.journal import read_journal
from fai_linop.fonts.manager import font_steps, zsh_font_dotfiles
from fai_linop.terminal import BEGIN, END, SOURCES, find_block, set_block
from fai_linop.terminal import zsh as Z
from m5kit import USER, Fonts, mutating, run, runner_for
from m5kit import context as m5_context

PROFILE = ('[shell]\nname = "zsh"\nset_default = true\nohmyzsh = true\nzsh_theme = "agnoster"\n'
           'zsh_plugins = ["git", "zsh-autosuggestions", "zsh-syntax-highlighting"]\n')
USER_ZSHRC = (b"# my zshrc\nexport EDITOR=vim\nalias ll='ls -l'\n"
              b"export ZSH=\"$HOME/.oh-my-zsh\"\nZSH_THEME=\"robbyrussell\"\nplugins=(git)\n"
              b"source $ZSH/oh-my-zsh.sh\n# tail \xc3\xa7\xc4\x9f\n")


@pytest.fixture(autouse=True)
def system(monkeypatch, tmp_path):
    monkeypatch.setenv("LOGNAME", USER)
    shells = tmp_path / "shells"
    shells.write_text("/bin/sh\n/bin/bash\n/usr/bin/zsh\n/usr/bin/fish\n")
    monkeypatch.setattr("fai_linop.terminal.ETC_SHELLS", shells)


def answers(**kw):
    base = {"name": "zsh", "set_default": True, "ohmyzsh": True, "zsh_theme": "agnoster"}
    base.update(kw)
    return base


def fake_clones(home):
    """What the pinned clones leave behind (the FakeRunner does not create files)."""
    omz = home / ".oh-my-zsh"
    (omz / "plugins" / "git").mkdir(parents=True)
    (omz / "oh-my-zsh.sh").write_text("# omz\n")
    for name in Z.EXTERNAL_PLUGINS:
        (omz / "custom" / "plugins" / name).mkdir(parents=True)
        (omz / "custom" / "plugins" / name / f"{name}.zsh").write_text("#\n")


# agnoster's Powerline / Nerd glyph fonts (requirements.toml zsh.font.*): installed in the fake fontconfig, so
# these tests see only the zsh steps; the font steps themselves (K-2) are tested in test_theme_fonts_* below.
THEME_FONTS = ("DejaVu Sans", "DejaVu Sans Mono", "JetBrainsMono Nerd Font", "DejaVu Sans Mono for Powerline")


def zsh_runner(**kw):
    kw.setdefault("programs", {"zsh": "/usr/bin/zsh"})
    kw.setdefault("fonts", Fonts(THEME_FONTS))
    return runner_for(installed=("zsh", "git"), **kw)


def context(make_ctx, tmp_path, *, settled=True, **kw):
    """m5kit context; ``settled``: FAI_LinOP's fontconfig file is already what an earlier run wrote (with the theme
    fonts installed, the font steps then plan nothing and these tests see only the zsh steps)."""
    ctx = m5_context(make_ctx, tmp_path, **kw)
    if settled:
        steps = font_steps(ctx, zsh_font_dotfiles(answers()))
        if steps.file is not None:
            steps.file.change.target.parent.mkdir(parents=True, exist_ok=True)
            steps.file.change.target.write_bytes(steps.file.change.new)
    return ctx


# ------------------------------------------------------------------ managed block (pure)
def test_block_insert_update_remove_keeps_outside_bytes():
    text = "a\nb\n"
    once = set_block(text, ["X=1"], "t")
    assert once.startswith("a\nb\n" + BEGIN) and once.endswith(END + "\n")
    twice = set_block(once, ["X=2"], "t")
    assert twice.replace("X=2", "X=1") == once  # updated in place
    assert set_block(twice, None, "t") == text  # removed: the original bytes again
    assert set_block("no newline", ["X"], "t").startswith("no newline\n" + BEGIN)


def test_block_goes_before_the_oh_my_zsh_source_line():
    text = USER_ZSHRC.decode()
    out = set_block(text, ["ZSH_THEME=\"agnoster\""], "t", before=Z.OMZ_SOURCE)
    assert out.index(BEGIN) < out.index("source $ZSH/oh-my-zsh.sh") and out.replace(
        out[find_block(out)[0]:find_block(out)[1]], "") == text


def test_damaged_block_is_never_guessed():
    with pytest.raises(PlanError):
        find_block(f"x\n{BEGIN}\ny\n")
    with pytest.raises(PlanError):
        find_block(f"x\n{END}\n")


# ------------------------------------------------------------------ plan / apply
def test_fresh_home_clones_pinned_commits_and_writes_the_block(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(), profile=PROFILE)
    plan = Z.ZshModule().plan(ctx, answers())
    ids = [a.id for a in plan.actions]
    assert ids == ["git:ohmyzsh", "git:zsh-autosuggestions", "git:zsh-syntax-highlighting", "file:zshrc", "chsh"]
    clones = [a for a in plan.actions if a.kind == "git"]
    assert all(a.one_way and not a.reversible for a in clones)  # D16 ONE-WAY in the summary
    Z.ZshModule().apply(ctx, plan)
    cmds = [c.argv for c in ctx.runner.calls if c.mutating]
    fetches = [c for c in cmds if c[:1] == ("git",) and "fetch" in c]
    assert {f[-1] for f in fetches} == {SOURCES[n].ref for n in ("ohmyzsh", *Z.EXTERNAL_PLUGINS)}
    assert all(f[-2].startswith("https://github.com/") and "--depth" in f for f in fetches)
    flat = " ".join(" ".join(c.argv) for c in ctx.runner.calls)
    assert "curl" not in flat and "install.sh" not in flat and " sh -c" not in flat  # D24: no curl | sh
    assert ("sudo", "--", "chsh", "-s", "/usr/bin/zsh", USER) in cmds
    text = (isolated_home / ".zshrc").read_text()
    assert 'ZSH_THEME="agnoster"' in text and "plugins=(git zsh-autosuggestions zsh-syntax-highlighting)" in text
    assert 'source "$ZSH/oh-my-zsh.sh"' in text  # no source line of the user's: the block sources it


def test_existing_zshrc_outside_lines_are_kept_byte_for_byte(make_ctx, tmp_path, isolated_home, paths):
    fake_clones(isolated_home)
    zshrc = isolated_home / ".zshrc"
    zshrc.write_bytes(USER_ZSHRC)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    plan, result, checks = run(Z.ZshModule(), ctx, answers())
    assert [a.id for a in plan.actions] == ["file:zshrc"] and result.status == "completed"
    action = plan.actions[0]
    assert action.diff and "+# >>> linop >>>" in action.diff  # overwrite: diff always shown (D10)
    new = zshrc.read_bytes()
    start, stop = find_block(new.decode("utf-8", "surrogateescape"))
    outside = new[:start] + new[stop:]
    assert outside == USER_ZSHRC  # every byte outside the block, incl. non-ASCII, is unchanged
    assert new.index(BEGIN.encode()) < new.index(b"source $ZSH/oh-my-zsh.sh")
    assert b'source "$ZSH/oh-my-zsh.sh"' not in new  # the user's own source line is used, never doubled
    record = ctx.backup.get(zshrc)
    assert record is not None and ctx.backup.verify(record)
    assert all(c.ok for c in checks), checks
    # rollback restores the user's file
    Z.ZshModule().rollback(ctx, read_journal(paths.journal_file("test-run")))
    assert zshrc.read_bytes() == USER_ZSHRC


def test_second_run_changes_nothing(make_ctx, tmp_path, isolated_home):
    fake_clones(isolated_home)
    (isolated_home / ".zshrc").write_bytes(USER_ZSHRC)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    run(Z.ZshModule(), ctx, answers())
    first = (isolated_home / ".zshrc").read_bytes()
    plan = Z.ZshModule().plan(ctx, answers())
    assert plan.empty, [a.id for a in plan.actions]
    assert (isolated_home / ".zshrc").read_bytes() == first
    assert first.count(b"ZSH_THEME=\"agnoster\"") == 1  # no duplicate lines


def test_theme_update_rewrites_only_the_block(make_ctx, tmp_path, isolated_home):
    fake_clones(isolated_home)
    (isolated_home / ".zshrc").write_bytes(USER_ZSHRC)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    run(Z.ZshModule(), ctx, answers())
    run(Z.ZshModule(), ctx, answers(zsh_theme="bira"))
    new = (isolated_home / ".zshrc").read_bytes()
    assert b'ZSH_THEME="bira"' in new and b'ZSH_THEME="agnoster"' not in new
    start, stop = find_block(new.decode("utf-8", "surrogateescape"))
    assert new[:start] + new[stop:] == USER_ZSHRC


def test_plugin_without_its_command_is_not_enabled(make_ctx, tmp_path, isolated_home):
    fake_clones(isolated_home)
    (isolated_home / ".oh-my-zsh" / "plugins" / "docker").mkdir()
    profile = PROFILE.replace('"git", ', '"git", "docker", "nosuchplugin", ')
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=profile)
    plan, _, _ = run(Z.ZshModule(), ctx, answers())
    notes = "\n".join(plan.notes)
    assert "zsh plugin docker: needs the `docker` command" in notes
    assert "zsh plugin nosuchplugin: no such Oh-My-Zsh plugin" in notes
    text = (isolated_home / ".zshrc").read_text()
    assert "plugins=(git zsh-autosuggestions zsh-syntax-highlighting)" in text and "docker" not in text


def test_git_plugin_needs_git_when_oh_my_zsh_is_off(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(programs={"git": None}), profile=PROFILE)
    problem = Z.ZshModule()._plugin_problem(ctx, "git", isolated_home / ".oh-my-zsh", isolated_home, {"ohmyzsh": False})
    assert "needs the `git` command" in problem


def test_chsh_only_when_the_login_shell_differs(make_ctx, tmp_path, isolated_home):
    fake_clones(isolated_home)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    def ids(ctx, **kw):
        return [a.id for a in Z.ZshModule().plan(ctx, answers(**kw)).actions]

    assert "chsh" not in ids(ctx)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/bin/bash"), profile=PROFILE)
    assert "chsh" in ids(ctx)
    assert "chsh" not in ids(ctx, set_default=False)
    assert "chsh" not in ids(ctx, name="fish")


def test_chsh_is_journaled_and_rolled_back(make_ctx, tmp_path, isolated_home, paths):
    fake_clones(isolated_home)
    (isolated_home / ".zshrc").write_bytes(USER_ZSHRC)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/bin/bash"), profile=PROFILE)
    run(Z.ZshModule(), ctx, answers())
    entries = read_journal(paths.journal_file("test-run"))
    shell = next(e for e in entries if e["action"] == "login-shell")
    assert shell["previous"] == "/bin/bash" and shell["new"] == "/usr/bin/zsh"
    result = Z.ZshModule().rollback(ctx, entries)
    assert ("sudo", "--", "chsh", "-s", "/bin/bash", USER) in [c.argv for c in ctx.runner.calls]
    assert "restore:login-shell" in result.done


def test_oh_my_zsh_checkout_is_one_way_on_rollback(make_ctx, tmp_path, isolated_home, paths):
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    run(Z.ZshModule(), ctx, answers())
    result = Z.ZshModule().rollback(ctx, read_journal(paths.journal_file("test-run")))
    assert any("ONE-WAY" in m for m in result.messages)
    assert not Z.ZshModule.reversible


def test_unpinned_source_is_skipped_never_downloaded(make_ctx, tmp_path, isolated_home, monkeypatch):
    monkeypatch.setitem(SOURCES, "ohmyzsh", SOURCES["ohmyzsh"].__class__("ohmyzsh", "https://x.invalid/omz.git", ""))
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    plan = Z.ZshModule().plan(ctx, answers())
    assert not any(a.kind == "git" for a in plan.actions) and not any(a.kind == "file" for a in plan.actions)
    assert any("no pinned commit" in n for n in plan.notes)


def test_foreign_oh_my_zsh_folder_is_left_untouched(make_ctx, tmp_path, isolated_home):
    (isolated_home / ".oh-my-zsh").mkdir()
    (isolated_home / ".oh-my-zsh" / "mine.txt").write_text("x")
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    plan = Z.ZshModule().plan(ctx, answers())
    assert plan.actions == [] and any("left untouched" in n for n in plan.notes)


def test_oh_my_zsh_off_removes_only_our_block(make_ctx, tmp_path, isolated_home):
    fake_clones(isolated_home)
    (isolated_home / ".zshrc").write_bytes(USER_ZSHRC)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    run(Z.ZshModule(), ctx, answers())
    run(Z.ZshModule(), ctx, answers(ohmyzsh=False))
    assert (isolated_home / ".zshrc").read_bytes() == USER_ZSHRC


def test_zsh_and_git_are_installed_through_the_mapping(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path, runner=runner_for(), profile=PROFILE)
    plan = Z.ZshModule().plan(ctx, answers())
    install = plan.actions[0]
    assert install.kind == "package" and install.sudo and {"zsh", "git"} <= set(install.argv)


def test_powerlevel10k_is_a_pinned_clone(make_ctx, tmp_path, isolated_home):
    fake_clones(isolated_home)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    plan = Z.ZshModule().plan(ctx, answers(zsh_theme="powerlevel10k"))
    clone = next(a for a in plan.actions if a.id == "git:powerlevel10k")
    assert clone.dest.endswith(".oh-my-zsh/custom/themes/powerlevel10k") and clone.one_way
    zshrc = next(a for a in plan.actions if a.kind == "file")
    assert b'ZSH_THEME="powerlevel10k/powerlevel10k"' in zshrc.change.new


def test_theme_fonts_are_installed_by_the_zsh_module_and_then_nothing(make_ctx, tmp_path, isolated_home):
    """K-2: agnoster's glyph fonts are this module's own step (no GNOME needed, D12); fonts present -> none (idempotent)."""
    fake_clones(isolated_home)
    (isolated_home / ".zshrc").write_bytes(USER_ZSHRC)
    fonts = Fonts(["DejaVu Sans", "DejaVu Sans Mono"])
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh", fonts=fonts), profile=PROFILE,
                  settled=False)
    first = Z.ZshModule().plan(ctx, answers()).actions
    installs = [a for a in first if a.kind == "package"]
    assert installs and {"ttf-jetbrains-mono-nerd", "powerline-fonts"} <= set(installs[0].argv)
    assert [a.id for a in first][-2:] == ["file:50-linop-fallback.conf", "fc-cache"]
    fonts.families += ["JetBrainsMono Nerd Font", "DejaVu Sans Mono for Powerline"]  # what the install leaves
    run(Z.ZshModule(), ctx, answers())
    plan = Z.ZshModule().plan(ctx, answers())
    assert plan.empty, [a.id for a in plan.actions]
    assert Z.ZshModule().plan(ctx, answers(zsh_theme="robbyrussell")).actions[0].kind == "file"  # no glyphs: no fonts


def test_dry_run_changes_nothing(make_ctx, tmp_path, isolated_home, paths):
    (isolated_home / ".zshrc").write_bytes(USER_ZSHRC)
    ctx = context(make_ctx, tmp_path, runner=runner_for(), profile=PROFILE, dry_run=True)
    plan, result, checks = run(Z.ZshModule(), ctx, answers())
    assert plan.actions and result.status == "completed" and checks == []
    assert (isolated_home / ".zshrc").read_bytes() == USER_ZSHRC
    assert not (isolated_home / ".oh-my-zsh").exists() and not paths.runs_dir.exists()
    assert ctx.runner.executed_mutating == [] and mutating(ctx.runner)
