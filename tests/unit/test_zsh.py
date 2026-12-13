"""Zsh + Oh-My-Zsh (TRM-011…TRM-016): managed ~/.zshrc block, pinned clones, chsh only when needed.
FakeRunner + tmp HOME only: no git clone, no chsh, no package install really runs."""

from __future__ import annotations

import pytest

from fai_linop.core.errors import PlanError
from fai_linop.core.flow import attention
from fai_linop.core.journal import read_journal
from fai_linop.core.profile import Profile
from fai_linop.core.recommended import apply_recommended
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
    base = {"name": "zsh", "set_default": True, "zsh_theme": "agnoster"}  # K-3: the theme decides Oh-My-Zsh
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


def zsh_runner(family="arch", **kw):
    kw.setdefault("programs", {"zsh": "/usr/bin/zsh"})
    kw.setdefault("fonts", Fonts(THEME_FONTS))
    return runner_for(family, installed=("zsh", "git"), **kw)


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
    clones = {a.id: a for a in plan.actions if a.kind == "git"}
    omz = clones.pop("git:ohmyzsh")
    assert omz.reversible and not omz.one_way  # K-6: Oh-My-Zsh is not ONE-WAY, never in the attention block
    # the plugins land inside the ~/.oh-my-zsh this run creates: removed with it, not ONE-WAY either
    assert all(a.reversible and not a.one_way for a in clones.values())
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
    for off in ({"zsh_theme": "none"}, {"ohmyzsh": False}):
        problem = Z.ZshModule()._plugin_problem(ctx, "git", isolated_home / ".oh-my-zsh", isolated_home, off)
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


def test_rollback_removes_the_oh_my_zsh_this_run_created(make_ctx, tmp_path, isolated_home, paths):
    """K-6: the journaled ~/.oh-my-zsh (created by this run) goes, with the plugin checkouts inside it; ~/.zshrc
    is restored from its backup."""
    (isolated_home / ".zshrc").write_bytes(USER_ZSHRC)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    run(Z.ZshModule(), ctx, answers())
    fake_clones(isolated_home)  # what the fetches left behind (the FakeRunner creates nothing)
    result = Z.ZshModule().rollback(ctx, read_journal(paths.journal_file("test-run")))
    entries = read_journal(paths.journal_file("test-run"))
    plugins = [e for e in entries if e.get("kind") == "git" and "plugins" in str(e.get("path"))]
    assert plugins and not any(e.get("one_way") for e in plugins)  # journaled as reversible
    assert "remove:.oh-my-zsh" in result.done and not (isolated_home / ".oh-my-zsh").exists()
    assert not any("left in place" in m or "not removed" in m for m in result.messages)  # plugins went with it
    assert (isolated_home / ".zshrc").read_bytes() == USER_ZSHRC
    assert not Z.ZshModule.reversible  # plugin / powerlevel10k checkouts are still ONE-WAY (D16)


def recommended_profile(tmp_path) -> str:
    p = Profile.load(tmp_path / "recommended.toml")
    apply_recommended(p, "desktop.gnome")
    return p.dumps()


def test_recommended_answers_on_an_empty_home_plan_no_one_way_step(make_ctx, tmp_path, isolated_home):
    """Orchestrator K-6 follow-up: the recommended set on a fresh home has no ONE-WAY step (no second confirmation
    in ``linop -m zsh``, nothing for Zsh in the overview attention block)."""
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(), profile=recommended_profile(tmp_path))
    module = Z.ZshModule()
    chosen = module.default_answers(ctx)
    assert chosen["zsh_theme"] == "agnoster"
    plan = module.plan(ctx, chosen)
    assert {"git:ohmyzsh", "git:zsh-autosuggestions", "git:zsh-syntax-highlighting"} <= {a.id for a in plan.actions}
    assert not any(a.one_way for a in plan.actions)
    assert not [k for k in attention(plan) if k[0] == "one-way"]


def test_plugins_into_an_existing_oh_my_zsh_stay_one_way(make_ctx, tmp_path, isolated_home):
    omz = isolated_home / ".oh-my-zsh"
    (omz / "plugins" / "git").mkdir(parents=True)
    (omz / "oh-my-zsh.sh").write_text("# omz, there before the run\n")
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    plan = Z.ZshModule().plan(ctx, answers())
    clones = [a for a in plan.actions if a.kind == "git"]
    assert [a.id for a in clones] == ["git:zsh-autosuggestions", "git:zsh-syntax-highlighting"]  # no Oh-My-Zsh clone
    assert all(a.one_way and not a.reversible for a in clones)  # rollback would not remove them (D16)


def test_powerlevel10k_stays_one_way_even_in_a_new_oh_my_zsh(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    plan = Z.ZshModule().plan(ctx, answers(zsh_theme="powerlevel10k"))
    clones = {a.id: a for a in plan.actions if a.kind == "git"}
    assert clones["git:powerlevel10k"].one_way  # D38 (owner): always ONE-WAY
    assert not clones["git:ohmyzsh"].one_way and not clones["git:zsh-autosuggestions"].one_way
    assert [k for k in attention(plan) if k[0] == "one-way"] == [("one-way", clones["git:powerlevel10k"].description)]


def test_rollback_never_removes_an_oh_my_zsh_that_was_there(make_ctx, tmp_path, isolated_home, paths):
    fake_clones(isolated_home)  # present before the run: no clone is planned, nothing journaled
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    plan, _, _ = run(Z.ZshModule(), ctx, answers())
    assert not any(a.kind == "git" for a in plan.actions)
    Z.ZshModule().rollback(ctx, read_journal(paths.journal_file("test-run")))
    assert (isolated_home / ".oh-my-zsh" / "oh-my-zsh.sh").is_file()


def test_rollback_removes_only_the_fixed_path_and_follows_no_symlink(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep").write_text("x")
    (isolated_home / ".oh-my-zsh").symlink_to(elsewhere)
    entry = {"module": Z.ZshModule.id, "action": "git:ohmyzsh:checkout", "status": "completed", "kind": "git"}
    other = {**entry, "path": str(elsewhere)}
    link = {**entry, "path": str(isolated_home / ".oh-my-zsh")}
    result = Z.ZshModule().rollback(ctx, [other, link])
    assert (elsewhere / "keep").is_file() and (isolated_home / ".oh-my-zsh").is_symlink()
    assert not any(d.startswith("remove:") for d in result.done)
    # a dry-run rollback removes nothing either
    (isolated_home / ".oh-my-zsh").unlink()
    (isolated_home / ".oh-my-zsh").mkdir()
    dry = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE, dry_run=True)
    Z.ZshModule().rollback(dry, [link])
    assert (isolated_home / ".oh-my-zsh").is_dir()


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
    plan, _, _ = run(Z.ZshModule(), ctx, answers(zsh_theme="none"))  # none = plain Zsh (K-3)
    assert not any(a.kind == "git" for a in plan.actions)
    assert (isolated_home / ".zshrc").read_bytes() == USER_ZSHRC
    run(Z.ZshModule(), ctx, answers())
    run(Z.ZshModule(), ctx, answers(ohmyzsh=False))  # older answers: ohmyzsh = False still means none
    assert (isolated_home / ".zshrc").read_bytes() == USER_ZSHRC


def test_theme_none_clones_nothing_and_leaves_a_plain_zshrc(make_ctx, tmp_path, isolated_home):
    (isolated_home / ".zshrc").write_bytes(USER_ZSHRC)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE, settled=False)
    plan = Z.ZshModule().plan(ctx, answers(zsh_theme="none"))
    assert plan.empty, [a.id for a in plan.actions]  # no clone, no git, no glyph fonts, ~/.zshrc untouched
    assert "git" not in Z.ZshModule().package_ids(ctx, answers(zsh_theme="none"))


def test_one_theme_question_with_none(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile="")
    questions = Z.ZshModule().questions(ctx)
    assert [q.key for q in questions] == ["zsh_theme"]  # no "Install Oh-My-Zsh?" (K-3)
    q = questions[0]
    assert q.prompt == "Which Zsh theme?" and q.default == "agnoster"
    assert q.choices == ("agnoster", "robbyrussell", "bira", "powerlevel10k", "none")
    assert q.hints["none"] == "plain Zsh, no Oh-My-Zsh" and len(q.detail) <= 60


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
    zshrc = next(a for a in plan.actions if a.id == "file:zshrc")
    assert b'ZSH_THEME="powerlevel10k/powerlevel10k"' in zshrc.change.new


P10K = {"zsh_theme": "powerlevel10k"}


def p10k_plan(make_ctx, tmp_path, isolated_home, fonts=THEME_FONTS, family="arch", **kw):
    fake_clones(isolated_home)
    theme = isolated_home / ".oh-my-zsh" / "custom" / "themes" / "powerlevel10k"
    theme.mkdir(parents=True)
    (theme / "powerlevel10k.zsh-theme").write_text("#\n")
    ctx = context(make_ctx, tmp_path, family=family, profile=PROFILE,
                  runner=zsh_runner(family, login="/usr/bin/zsh", fonts=Fonts(fonts)), **kw)
    return ctx, Z.ZshModule().plan(ctx, answers(**P10K))


def test_p10k_without_nerd_font_gets_an_icon_free_p10k_file(make_ctx, tmp_path, isolated_home):
    ctx, plan = p10k_plan(make_ctx, tmp_path, isolated_home, fonts=["DejaVu Sans", "DejaVu Sans Mono"],
                          family="debian", settled=False)  # Debian packages no Nerd font
    p10k = next(a for a in plan.actions if a.id == "file:p10k.zsh")
    assert p10k.change.target == isolated_home / ".p10k.zsh" and p10k.change.old is None
    assert b"POWERLEVEL9K_MODE=ascii" in p10k.change.new and b"__LINOP" not in p10k.change.new


def test_p10k_with_nerd_font_uses_the_nerdfont_mode(make_ctx, tmp_path, isolated_home):
    ctx, plan = p10k_plan(make_ctx, tmp_path, isolated_home)
    p10k = next(a for a in plan.actions if a.id == "file:p10k.zsh")
    assert b"POWERLEVEL9K_MODE=nerdfont-complete" in p10k.change.new


def test_p10k_nerd_font_installed_by_this_plan_counts(make_ctx, tmp_path, isolated_home):
    ctx, plan = p10k_plan(make_ctx, tmp_path, isolated_home, fonts=["DejaVu Sans", "DejaVu Sans Mono"],
                          settled=False)
    # Arch maps the Nerd font to a package: the plan installs it, so the file already uses the glyph mode
    assert any(a.kind == "package" and "ttf-jetbrains-mono-nerd" in a.argv for a in plan.actions)
    assert b"nerdfont-complete" in next(a for a in plan.actions if a.id == "file:p10k.zsh").change.new


def test_existing_p10k_file_is_never_touched(make_ctx, tmp_path, isolated_home):
    (isolated_home / ".p10k.zsh").write_text("# my wizard output\n")
    ctx, plan = p10k_plan(make_ctx, tmp_path, isolated_home)
    assert "file:p10k.zsh" not in [a.id for a in plan.actions]
    run(Z.ZshModule(), ctx, answers(**P10K))
    assert (isolated_home / ".p10k.zsh").read_text() == "# my wizard output\n"


def test_zshrc_block_has_wizard_off_and_source_only_for_p10k(make_ctx, tmp_path, isolated_home):
    ctx, plan = p10k_plan(make_ctx, tmp_path, isolated_home)
    run(Z.ZshModule(), ctx, answers(**P10K))
    text = (isolated_home / ".zshrc").read_text()
    assert "POWERLEVEL9K_DISABLE_CONFIGURATION_WIZARD=true" in text
    assert "[[ -r ~/.p10k.zsh ]] && source ~/.p10k.zsh" in text
    assert text.index("DISABLE_CONFIGURATION_WIZARD") < text.index("oh-my-zsh.sh")
    run(Z.ZshModule(), ctx, answers())  # back to agnoster: the lines go
    text = (isolated_home / ".zshrc").read_text()
    assert "p10k" not in text and "POWERLEVEL9K" not in text
    assert Z.ZshModule().plan(ctx, answers()).empty


def test_p10k_second_run_is_empty_and_dry_run_writes_nothing(make_ctx, tmp_path, isolated_home):
    ctx, _ = p10k_plan(make_ctx, tmp_path, isolated_home)
    run(Z.ZshModule(), ctx, answers(**P10K))
    assert (isolated_home / ".p10k.zsh").is_file()
    plan = Z.ZshModule().plan(ctx, answers(**P10K))
    assert [a.id for a in plan.actions] == [], [a.id for a in plan.actions]


def test_p10k_dry_run_writes_no_file(make_ctx, tmp_path, isolated_home):
    fake_clones(isolated_home)
    ctx = context(make_ctx, tmp_path, runner=zsh_runner(login="/usr/bin/zsh"), profile=PROFILE, dry_run=True)
    plan, result, _ = run(Z.ZshModule(), ctx, answers(**P10K))
    assert any(a.id == "file:p10k.zsh" for a in plan.actions)
    assert not (isolated_home / ".p10k.zsh").exists() and not (isolated_home / ".zshrc").exists()


def test_rollback_removes_only_the_p10k_file_linop_created(make_ctx, tmp_path, isolated_home, paths):
    ctx, _ = p10k_plan(make_ctx, tmp_path, isolated_home)
    run(Z.ZshModule(), ctx, answers(**P10K))
    entries = read_journal(paths.journal_file("test-run"))
    result = Z.ZshModule().rollback(ctx, entries)
    assert "restore:.p10k.zsh" in result.done and not (isolated_home / ".p10k.zsh").exists()
    assert (isolated_home / ".oh-my-zsh").is_dir()  # there before the run (fake_clones): never removed (K-6)
    # a file the user changed afterwards is kept
    (isolated_home / ".p10k.zsh").write_text("# mine\n")
    Z.ZshModule().rollback(ctx, entries)
    assert (isolated_home / ".p10k.zsh").read_text() == "# mine\n"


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
