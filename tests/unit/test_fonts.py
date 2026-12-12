"""Font manager (TRM-020…TRM-022, CFG-016, TRM-004; D34e, D35): FakeRunner + tmp HOME only."""

from __future__ import annotations

import tomllib
import xml.etree.ElementTree as ET

import pytest

from fai_linop.cli import pick_modules
from fai_linop.core.journal import read_journal
from fai_linop.core.registry import default_registry
from fai_linop.fonts import fallback
from fai_linop.fonts.manager import (
    FontData,
    FontInspector,
    FontsModule,
    charset,
    fc_escape,
    font_steps,
    match_check,
    requested_fonts,
    wanted_dotfiles,
    write_file,
)
from fai_linop.core.profile import Profile, validate_profile
from fai_linop.terminal.terminator import TerminatorModule
from m5kit import USER, Fonts, context, mutating, run, runner_for

OWNER = ('[modules]\n"terminal.terminator" = true\n"fonts.manager" = true\n[terminal]\nemulator = "terminator"\n'
         '[desktop]\nprimary = "none"\n')  # the GNOME fonts (CFG-016) are covered in test_gnome_fonts_* below
GNOME = OWNER.replace('primary = "none"', 'primary = "gnome"')  # + gno.conf: Adwaita Sans (fallback on Arch)
DATA = FontData.load()


@pytest.fixture(autouse=True)
def user(monkeypatch):
    monkeypatch.setenv("LOGNAME", USER)


def target(home):
    return home / fallback.TARGET


# ------------------------------------------------------------------ fontconfig queries
def test_inspector_lists_families_and_matches(make_ctx, tmp_path):
    runner = runner_for(fonts=Fonts(["JetBrains Mono", "DejaVu Sans Mono,DejaVu Sans Mono Book"],
                                    match={"Adwaita Mono": "JetBrains Mono"}))
    insp = FontInspector(runner)
    assert insp.has("jetbrains mono") and insp.has("DejaVu Sans Mono Book") and not insp.has("Adwaita Mono")
    assert insp.match("Adwaita Mono") == "JetBrains Mono"
    assert all(not c.mutating for c in runner.calls)  # read-only probes


def test_inspector_without_fontconfig_reports_nothing_installed():
    runner = runner_for(programs={"fc-list": None, "fc-match": None})
    insp = FontInspector(runner)
    assert not insp.available() and insp.families() == {} and insp.match("x") == ""
    assert runner.calls == []


def test_turkish_glyph_check_names_the_missing_letters():
    runner = runner_for(fonts=Fonts(["Old Mono", "Good Mono"], lacking={"Old Mono": "ğış"}))
    insp = FontInspector(runner)
    assert insp.missing_glyphs("Good Mono", DATA.turkish) == []
    assert insp.missing_glyphs("Old Mono", DATA.turkish) == ["ğ", "ı", "ş"]
    assert insp.missing_glyphs("Not Installed", DATA.turkish) == []  # nothing to check
    queries = [c.argv for c in runner.calls if c.argv[0] == "fc-list" and ":charset=" in c.argv[1]]
    assert queries[0] == ("fc-list", "Good Mono:charset=" + charset(DATA.turkish), "family")


def test_glyph_data_covers_the_turkish_letters_and_unicode():
    assert set("çğıİöşü") <= set(DATA.turkish) and DATA.unicode
    assert charset("çğıİ") == "e7 11f 131 130"
    assert fc_escape("A-B:C,D") == "A\\-B\\:C\\,D"


# ------------------------------------------------------------------ fallback file content
def test_fallback_file_is_valid_xml_with_alias_and_accept():
    data = fallback.render({"Adwaita Mono": ["JetBrains Mono", "Noto Sans Mono", "DejaVu Sans Mono"],
                            "Adwaita Sans": ["Noto Sans", "Adwaita Sans", "DejaVu Sans"]})
    root = ET.fromstring(data)
    assert root.tag == "fontconfig"
    aliases = {a.findtext("family"): [f.text for f in a.find("accept")] for a in root.findall("alias")}
    assert aliases == {"Adwaita Mono": ["JetBrains Mono", "Noto Sans Mono", "DejaVu Sans Mono"],
                       "Adwaita Sans": ["Noto Sans", "DejaVu Sans"]}  # the requested family is never its own fallback
    assert all(a.get("binding") == "same" for a in root.findall("alias"))
    assert data.startswith(b'<?xml version="1.0"?>\n<!DOCTYPE fontconfig')
    assert fallback.render({"A & B": ["C"]}).count(b"A &amp; B") == 1


def test_fallback_follows_the_profile_order(make_ctx, tmp_path, isolated_home):
    profile = OWNER + '[fonts]\nmonospace = ["Fira Code", "DejaVu Sans Mono"]\n'
    ctx = context(make_ctx, tmp_path, profile=profile)
    run(FontsModule(), ctx)
    root = ET.fromstring(target(isolated_home).read_bytes())
    accept = [f.text for f in root.find("alias").find("accept")]
    assert accept == ["Fira Code", "DejaVu Sans Mono"]


# ------------------------------------------------------------------ requested fonts / Nerd Font only on demand
def test_owner_profile_requests_jetbrains_mono_and_no_nerd_font_without_a_setting():
    profile = Profile(path=None, text=OWNER)  # type: ignore[arg-type]
    names = {r.name for r in requested_fonts(profile, DATA)}
    assert names == {"JetBrains Mono"}  # Terminator only (K-3; no GNOME module in this profile, no Kitty / Zsh / Starship)


@pytest.mark.parametrize("desktop", ["kde", "xfce"])
def test_kde_and_xfce_bring_the_gno_conf_fonts(desktop):
    """The ArCoN look on KDE / Xfce sets gno.conf's fonts (desktop/theme.py), so the profile asks for them too."""
    profile = Profile(path=None, text=OWNER.replace('primary = "none"', f'primary = "{desktop}"'))  # type: ignore[arg-type]
    assert {r.name for r in requested_fonts(profile, DATA)} == {"Adwaita Sans", "JetBrains Mono"}


@pytest.mark.parametrize("extra, nerd", [
    ('[shell]\nname = "zsh"\nohmyzsh = true\nzsh_theme = "agnoster"\n', True),
    ('[shell]\nname = "zsh"\nohmyzsh = true\nzsh_theme = "robbyrussell"\n', False),
    ('[shell]\nstarship_preset = "pastel"\n[modules]\n"terminal.starship" = true\n', True),
    ('[shell]\nstarship_preset = "pure-preset"\n[modules]\n"terminal.starship" = true\n', False),
    ('[terminal]\nemulator = "kitty"\n', True),
    ('[desktop]\nprimary = "hyprland"\n', True),  # hyprlock: Iosevka Nerd Font
    ("", False),
])
def test_nerd_font_only_when_a_setting_needs_it(extra, nerd):
    profile = Profile(path=None, text=extra)  # type: ignore[arg-type]
    names = {r.name for r in requested_fonts(profile, DATA)}
    assert any("Nerd" in n for n in names) is nerd, (names, wanted_dotfiles(profile, DATA))


def test_gnome_fonts_are_requested_with_their_chains(make_ctx, tmp_path, isolated_home):
    """CFG-016: gno.conf asks for Adwaita Sans 11 / JetBrains Mono 11 (K-3); both get an alias, the dotfile stays."""
    ctx = context(make_ctx, tmp_path, profile=GNOME)
    run(FontsModule(), ctx)
    root = ET.fromstring(target(isolated_home).read_bytes())
    families = {a.findtext("family") for a in root.findall("alias")}
    assert families == {"Adwaita Sans", "JetBrains Mono"}


# ------------------------------------------------------------------ plan / apply / verify
def test_missing_requested_font_falls_back_and_is_reported(make_ctx, tmp_path, isolated_home):
    """Arch, Adwaita Sans not installed, no verified Arch package (reported), Noto Sans installed -> fallback only."""
    fonts = Fonts(["JetBrains Mono", "Noto Sans", "DejaVu Sans Mono"], match={"Adwaita Sans": "Noto Sans"})
    ctx = context(make_ctx, tmp_path, runner=runner_for(fonts=fonts), profile=GNOME)
    plan, result, checks = run(FontsModule(), ctx)
    assert [a.id for a in plan.actions] == ["file:50-linop-fallback.conf", "fc-cache"]
    notes = "\n".join(plan.notes)
    assert "Adwaita Sans: fallback" in notes and "not verified" in notes
    assert "font JetBrains Mono: already present" in notes
    assert result.status == "completed" and all(c.ok for c in checks), checks
    assert ("fc-cache", "-f") in [c.argv for c in ctx.runner.calls]
    assert b"<family>Adwaita Sans</family>" in target(isolated_home).read_bytes()


def test_installed_requested_font_wins(make_ctx, tmp_path):
    fonts = Fonts(["JetBrains Mono", "DejaVu Sans Mono"])
    ctx = context(make_ctx, tmp_path, runner=runner_for(fonts=fonts), profile=OWNER)
    plan, result, checks = run(FontsModule(), ctx)
    assert "already present" in "\n".join(plan.notes)
    fc = next(c for c in checks if c.name == "fc-match:JetBrains Mono")
    assert fc.ok and fc.detail.startswith("JetBrains Mono")


def test_fc_match_check_fails_when_the_chain_is_not_used():
    runner = runner_for(fonts=Fonts(["JetBrains Mono"], match={"Adwaita Mono": "DejaVu Sans"}))
    check = match_check(FontInspector(runner), "Adwaita Mono", ["JetBrains Mono", "DejaVu Sans Mono"])
    assert not check.ok and "expected JetBrains Mono" in check.detail
    check = match_check(FontInspector(runner_for(fonts=Fonts([]))), "Adwaita Mono", ["Nope"])
    assert not check.ok and "none of" in check.detail


def test_mapped_missing_nerd_font_is_installed_on_arch_only(make_ctx, tmp_path):
    profile = OWNER + '[shell]\nname = "zsh"\nohmyzsh = true\nzsh_theme = "agnoster"\n'
    ctx = context(make_ctx, tmp_path, profile=profile)
    plan = FontsModule().plan(ctx, {})
    install = next(a for a in plan.actions if a.kind == "package")
    assert install.sudo and {"ttf-jetbrains-mono-nerd", "powerline-fonts"} <= set(install.argv)  # v4.1.2 #11
    ctx = context(make_ctx, tmp_path, family="debian", runner=runner_for("debian"), profile=profile)
    plan = FontsModule().plan(ctx, {})
    installs = [a for a in plan.actions if a.kind == "package"]
    assert len(installs) == 1 and "fonts-powerline" in installs[0].argv  # no Nerd package on Debian: fallback only
    assert not any("nerd" in part for a in installs for part in a.argv)
    assert "JetBrainsMono Nerd Font: fallback" in "\n".join(plan.notes)


def test_empty_chain_installs_one_mapped_family(make_ctx, tmp_path):
    """Adwaita Sans falls back on Arch; no family of the sans chain is installed -> the first mapped one is."""
    ctx = context(make_ctx, tmp_path, runner=runner_for(fonts=Fonts(["Some Sans", "JetBrains Mono"])), profile=GNOME)
    plan = FontsModule().plan(ctx, {})
    install = next(a for a in plan.actions if a.kind == "package")
    assert install.argv[-1] == "ttf-dejavu"  # DejaVu Sans: first mapped family of the sans chain, one package
    assert "DejaVu Sans is installed to back it" in "\n".join(plan.notes)


def test_glyph_problem_is_reported_in_the_plan_and_fails_verify(make_ctx, tmp_path):
    fonts = Fonts(["JetBrains Mono"], lacking={"JetBrains Mono": "ı"})
    ctx = context(make_ctx, tmp_path, runner=runner_for(fonts=fonts), profile=OWNER)
    plan, _, checks = run(FontsModule(), ctx)
    assert "font JetBrains Mono: no Turkish glyph(s) ı" in "\n".join(plan.notes)
    bad = next(c for c in checks if c.name == "turkish-glyphs:JetBrains Mono")
    assert not bad.ok and "ı" in bad.detail


def test_fontconfig_missing_is_installed_first(make_ctx, tmp_path):
    runner = runner_for(programs={"fc-list": None, "fc-match": None})
    ctx = context(make_ctx, tmp_path, runner=runner, profile=OWNER)
    module = FontsModule()
    assert [p.blocking for p in module.validate(ctx, {})] == [False]
    plan = module.plan(ctx, {})
    install = next(a for a in plan.actions if a.kind == "package")
    assert "fontconfig" in install.argv
    assert any("glyph check skipped" in n for n in plan.notes)


def test_second_run_is_idempotent(make_ctx, tmp_path, isolated_home, paths):
    ctx = context(make_ctx, tmp_path, runner=runner_for(fonts=Fonts(["JetBrains Mono", "DejaVu Sans Mono"])),
                  profile=OWNER)
    run(FontsModule(), ctx)
    before = target(isolated_home).stat().st_mtime_ns
    plan = FontsModule().plan(ctx, {})
    assert plan.empty and target(isolated_home).stat().st_mtime_ns == before


def test_overwrite_shows_diff_and_keeps_a_journaled_backup(make_ctx, tmp_path, isolated_home, paths):
    t = target(isolated_home)
    t.parent.mkdir(parents=True)
    t.write_text("<fontconfig><!-- old --></fontconfig>\n")
    ctx = context(make_ctx, tmp_path, profile=OWNER)
    plan, result, _ = run(FontsModule(), ctx)
    action = next(a for a in plan.actions if a.kind == "file")
    assert action.diff and "-<fontconfig><!-- old --></fontconfig>" in action.diff
    record = ctx.backup.get(t)
    assert record is not None and ctx.backup.verify(record)
    entries = read_journal(paths.journal_file("test-run"))
    started = [e for e in entries if e.get("kind") == "file" and e["status"] == "started" and "path" in e]
    assert started and started[0]["backup"] == record.copy and started[0]["action"].startswith("fonts.manager:")
    # rollback puts the old bytes back
    rb = FontsModule().rollback(ctx, entries)
    assert t.read_text() == "<fontconfig><!-- old --></fontconfig>\n" and rb.done


def test_rollback_removes_a_created_file(make_ctx, tmp_path, isolated_home, paths):
    ctx = context(make_ctx, tmp_path, profile=OWNER)
    run(FontsModule(), ctx)
    assert target(isolated_home).exists()
    FontsModule().rollback(ctx, read_journal(paths.journal_file("test-run")))
    assert not target(isolated_home).exists()


def test_dry_run_writes_nothing_and_runs_no_command(make_ctx, tmp_path, isolated_home, paths):
    ctx = context(make_ctx, tmp_path, profile=OWNER + '[shell]\nname = "zsh"\nohmyzsh = true\n', dry_run=True)
    plan, result, checks = run(FontsModule(), ctx)
    assert plan.actions and result.status == "completed" and checks == []
    assert not target(isolated_home).exists() and not paths.runs_dir.exists()
    assert ctx.runner.executed_mutating == [] and mutating(ctx.runner)  # recorded, never executed


def test_unknown_distribution_is_blocked_not_crashed(make_ctx):
    ctx = make_ctx(profile_text=OWNER)
    problems = FontsModule().validate(ctx, {})
    assert problems and problems[0].blocking and "unknown distribution" in problems[0].message


# ------------------------------------------------------------------ K-2: each module installs its own fonts
def test_fonts_module_is_not_in_the_full_run_but_stays_runnable():
    """K-2 (owner 2026-12-12): no "Set up fonts?" in the staged run or `linop apply`; `-m fonts` and the menu stay."""
    registry = default_registry()
    assert "fonts.manager" not in [m.id for m in registry.flow()]
    assert "terminal.terminator" in [m.id for m in registry.flow()]
    assert [m.id for m in pick_modules(registry, "fonts")] == ["fonts.manager"]
    assert "fonts.manager" in [m.id for m in registry.for_menu("personal")]


def test_old_profile_answer_for_fonts_is_read_and_ignored():
    data = tomllib.loads(OWNER)
    assert data["modules"]["fonts.manager"] is True and validate_profile(data) == []


def test_font_steps_of_a_dotfile_and_the_shared_file(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path, profile=OWNER)
    steps = font_steps(ctx, ["configs/terminator/config"])
    assert steps.packages == ["font-jetbrains-mono"] and steps.names == {"ttf-jetbrains-mono"}
    assert steps.file is not None and steps.file.id == "file:50-linop-fallback.conf"
    notes = "\n".join(str(n) for n in steps.notes)
    assert "terminator/config · font JetBrains Mono: native — package ttf-jetbrains-mono" in notes
    assert [a.id for a in steps.finish([])] == ["file:50-linop-fallback.conf", "fc-cache"]
    assert font_steps(ctx, []).finish([]) == [] and font_steps(ctx, ["configs/hypr/hypridle.conf"]).packages == []


def test_shared_file_is_the_same_whichever_module_writes_it(make_ctx, tmp_path, isolated_home):
    """The fontconfig file is rendered from every font of the profile: Terminator's plan and GNOME's are the same
    bytes, so the second module plans nothing for it; installed fonts: no install, no fc-cache (idempotent)."""
    fonts = Fonts(["JetBrains Mono", "Noto Sans", "DejaVu Sans Mono"])
    ctx = context(make_ctx, tmp_path, runner=runner_for(fonts=fonts), profile=GNOME)
    first = font_steps(ctx, ["configs/terminator/config"])
    second = font_steps(ctx, ["configs/gno.conf"])
    assert first.file.change.new == second.file.change.new
    run(TerminatorModule(), ctx)
    after = font_steps(ctx, ["configs/gno.conf"])
    assert after.packages == [] and after.file is None and after.finish([]) == []


def test_terminator_installs_its_font_without_gnome(make_ctx, tmp_path, isolated_home):
    """D12: Terminator's font comes with Terminator, no desktop module needed."""
    ctx = context(make_ctx, tmp_path, profile=OWNER)
    plan = TerminatorModule().plan(ctx, {})
    install = next(a for a in plan.actions if a.kind == "package")
    assert "ttf-jetbrains-mono" in install.argv
    assert [a.id for a in plan.actions][-2:] == ["file:50-linop-fallback.conf", "fc-cache"]


def test_module_font_steps_in_a_dry_run_write_nothing(make_ctx, tmp_path, isolated_home, paths):
    ctx = context(make_ctx, tmp_path, profile=OWNER, dry_run=True)
    plan, result, _ = run(TerminatorModule(), ctx)
    assert plan.actions and result.status == "completed"
    assert not target(isolated_home).exists() and ctx.runner.executed_mutating == []


def test_second_module_finds_the_file_written_in_a_batch_run(make_ctx, tmp_path, isolated_home):
    """`linop apply` plans every module first: the second plan of the same file finds it already written."""
    ctx = context(make_ctx, tmp_path, profile=OWNER)
    first = font_steps(ctx, ["configs/terminator/config"]).file
    second = font_steps(ctx, ["configs/terminator/config"]).file
    assert write_file(ctx, "terminal.terminator", first.change).ok
    assert write_file(ctx, "terminal.zsh", second.change).ok  # same bytes: nothing to do, not "changed since"
