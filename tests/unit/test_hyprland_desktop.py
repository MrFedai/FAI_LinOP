"""Hyprland adapter (DSK-003…DSK-023, DSP-010, owner Q1): packages, configs/hypr deploy with D18 #2 / #3 only, the
Q1 lines byte-identical and reported, D35 reports for the polkit path and $web."""

from __future__ import annotations

from fai_linop.desktop.hyprland import HyprlandModule, existing_block
from fai_linop.dotfiles import deploy as dot_deploy
from fai_linop.dotfiles.substitute import LINOP_SOURCE, MONITOR_BEGIN, MONITOR_END, check
from m5kit import context, runner_for
from test_display import EXTERNAL, LAPTOP, facts

REPO = dot_deploy.REPO_ROOT / "configs/hypr"
Q1_LINES = ("source = ~/.config/Ax-Shell/config/hypr/ax-shell.conf",
            "exec-once = /usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1",
            "workspace=2, monitor:HDMI-A-2")
PROFILE = ('[display]\n[[display.monitors]]\nvendor = "AUO"\nproduct = 39583\nx = 1920\ny = -260\nprimary = true\n'
           '[[display.monitors]]\nvendor = "SAM"\nproduct = 29269\nserial = "HNAW600123"\n')


def hypr_ctx(make_ctx, tmp_path, *, family="arch", profile=PROFILE, dry_run=False, programs=None):
    runner = runner_for(family, programs=programs)
    ctx = context(make_ctx, tmp_path, family=family, runner=runner, profile=profile, dry_run=dry_run)
    ctx.facts["system"] = facts("gnome", family=family, monitors=(LAPTOP, EXTERNAL))
    return ctx


def module_for(tmp_path) -> HyprlandModule:
    module = HyprlandModule()
    module.root = tmp_path / "sysroot"
    return module


def run(module, ctx):
    answers = module.default_answers(ctx)
    assert not [p for p in module.validate(ctx, answers) if p.blocking]
    plan = module.plan(ctx, answers)
    return plan, module.apply(ctx, plan), module.verify(ctx, plan)


def test_install_and_deploy_with_only_d18_differences(make_ctx, tmp_path, isolated_home):
    ctx = hypr_ctx(make_ctx, tmp_path, programs={"hyprctl": "/usr/bin/hyprctl"})  # what the install brings
    plan, result, checks = run(module_for(tmp_path), ctx)
    packages = " ".join(" ".join(a.argv) for a in plan.actions if a.kind == "package")
    assert "hyprland" in packages and "hypridle" in packages and "yay" not in packages  # official repos (N-03)
    assert [a.id for a in plan.actions if a.kind == "file"] == [
        "file:hyprland", "file:hypridle", "file:hyprlock", "file:linop-colors"]
    assert result.status == "completed", result.messages
    assert all(c.ok for c in checks)
    hypr = isolated_home / ".config/hypr"
    assert check("hyprland", (REPO / "hyprland.conf").read_bytes(), (hypr / "hyprland.conf").read_bytes()) == []
    assert check("hyprlock", (REPO / "hyprlock.conf").read_bytes(), (hypr / "hyprlock.conf").read_bytes()) == []
    assert LINOP_SOURCE in (hypr / "hyprlock.conf").read_text()  # D18 #3 without Ax-Shell
    assert (hypr / "hypridle.conf").read_bytes() == (REPO / "hypridle.conf").read_bytes()
    assert (hypr / "linop-colors.conf").read_bytes() == (REPO / "linop-colors.conf").read_bytes()


def test_q1_lines_stay_byte_identical(make_ctx, tmp_path, isolated_home):
    ctx = hypr_ctx(make_ctx, tmp_path)
    run(module_for(tmp_path), ctx)
    repo_lines = (REPO / "hyprland.conf").read_bytes().splitlines(keepends=True)
    live_lines = (isolated_home / ".config/hypr/hyprland.conf").read_bytes().splitlines(keepends=True)
    for line in Q1_LINES:
        repo = [raw for raw in repo_lines if raw.decode().strip() == line]
        assert repo and repo[0] in live_lines, line  # same bytes, line ending included


def test_q1_effects_are_reported(make_ctx, tmp_path):
    ctx = hypr_ctx(make_ctx, tmp_path)
    module = module_for(tmp_path)
    notes = "\n".join(module.plan(ctx, module.default_answers(ctx)).notes)
    assert "hyprland.conf:319 `source = ~/.config/Ax-Shell/config/hypr/ax-shell.conf` stays byte-identical" in notes
    assert "Ax-Shell is not installed" in notes
    assert "hyprland.conf:46 polkit agent `/usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1`" in notes
    assert "not at this path on this system" in notes
    assert "hyprland.conf:49 `workspace=2, monitor:HDMI-A-2`" in notes and "no HDMI-A-2 is connected" in notes
    agent = tmp_path / "sysroot/usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1"
    agent.parent.mkdir(parents=True)
    agent.write_text("")
    notes = "\n".join(module.plan(ctx, module.default_answers(ctx)).notes)
    assert "polkit-gnome-authentication-agent-1` stays byte-identical (owner Q1): present here" in notes


def test_first_deploy_writes_identity_layout_with_hyprland_keywords(make_ctx, tmp_path, isolated_home):
    ctx = hypr_ctx(make_ctx, tmp_path)
    run(module_for(tmp_path), ctx)
    block = existing_block(isolated_home / ".config/hypr/hyprland.conf")
    assert "monitor=eDP-1,highres,1920x-260,1" in block and "monitor=HDMI-A-1,highres,0x0,1" in block
    assert not any("@" in line for line in block)  # no mode written without the compositor (D13)


def test_existing_block_is_kept_and_second_run_is_idempotent(make_ctx, tmp_path, isolated_home):
    ctx = hypr_ctx(make_ctx, tmp_path)
    module = module_for(tmp_path)
    run(module, ctx)
    conf = isolated_home / ".config/hypr/hyprland.conf"
    text = conf.read_text()
    start, end = text.index(MONITOR_BEGIN), text.index(MONITOR_END)
    conf.write_text(text[:start] + MONITOR_BEGIN + "\nmonitor=desc:AU Optronics 0x9A9F,verified,0x0,1\n" + text[end:])
    plan = module.plan(ctx, module.default_answers(ctx))
    assert not [a for a in plan.actions if a.kind == "file"]
    assert "hyprland.conf monitor block: kept as it is (display.monitors owns its content)" in plan.notes


def test_axshell_installed_keeps_hyprlock_untouched(make_ctx, tmp_path, isolated_home):
    colors = isolated_home / ".config/Ax-Shell/config/hypr/colors.conf"
    colors.parent.mkdir(parents=True)
    colors.write_text("$primary = rgb(ffffff)\n")
    ctx = hypr_ctx(make_ctx, tmp_path)
    plan, result, _ = run(module_for(tmp_path), ctx)
    assert "file:linop-colors" not in [a.id for a in plan.actions]
    assert (isolated_home / ".config/hypr/hyprlock.conf").read_bytes() == (REPO / "hyprlock.conf").read_bytes()


def test_fedora_reports_polkit_path_and_web_command(make_ctx, tmp_path):
    ctx = hypr_ctx(make_ctx, tmp_path, family="fedora")
    module = module_for(tmp_path)
    notes = "\n".join(module.plan(ctx, module.default_answers(ctx)).notes)
    assert "polkit-gnome-authentication-agent-1: unsupported — this distribution installs the polkit agent" in notes
    assert "google-chrome-stable: Flatpak" in notes and "flatpak run com.google.Chrome" in notes


def test_validate_blocks_where_hyprland_is_not_packaged(make_ctx, tmp_path):
    module = module_for(tmp_path)
    ctx = hypr_ctx(make_ctx, tmp_path, family="debian")
    assert any(p.blocking and "not packaged for debian" in p.message for p in module.validate(ctx, {}))
    ctx = hypr_ctx(make_ctx, tmp_path, family="debian", programs={"Hyprland": "/usr/local/bin/Hyprland"})
    assert not [p for p in module.validate(ctx, {}) if p.blocking]  # built by hand: the configs still deploy
    assert any(p.blocking for p in module.validate(make_ctx(), {}))


def test_rollback_and_dry_run(make_ctx, tmp_path, isolated_home, paths):
    dry = hypr_ctx(make_ctx, tmp_path, dry_run=True)
    module = module_for(tmp_path)
    plan, result, checks = run(module, dry)
    assert plan.actions and checks == [] and dry.runner.executed_mutating == []
    assert not (isolated_home / ".config/hypr").exists() and not paths.runs_dir.exists()

    conf = isolated_home / ".config/hypr/hyprland.conf"
    conf.parent.mkdir(parents=True)
    conf.write_text("# my own config\n")
    ctx = hypr_ctx(make_ctx, tmp_path)
    run(module, ctx)
    assert conf.read_text() != "# my own config\n"
    result = module.rollback(ctx, ctx.journal.entries)
    assert conf.read_text() == "# my own config\n"  # overwritten file restored from its verified backup
    assert not (isolated_home / ".config/hypr/hypridle.conf").exists()  # created file removed
    assert "package installs are not rolled back (D6)" in result.messages
