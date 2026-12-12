"""Terminal emulators and shells (TRM-001…TRM-010, TRM-017…TRM-019), lifecycle, D12, menu wiring.
FakeRunner + tmp HOME only."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from fai_linop.core import features as F
from fai_linop.core.journal import read_journal
from fai_linop.core.log import RunLog
from fai_linop.core.module import Module
from fai_linop.core.profile import validate_profile
from fai_linop.core.registry import default_registry
from fai_linop.terminal import BEGIN, SOURCES, GnomeTerminalModule, Source, find_block
from fai_linop.terminal.alacritty import AlacrittyModule, with_import
from fai_linop.terminal.bash import BashModule
from fai_linop.terminal.fish import FishModule
from fai_linop.terminal.kitty import KITTY_CONF_DEFAULT, KittyModule
from fai_linop.terminal.starship import STATE, StarshipModule
from fai_linop.terminal.terminator import TerminatorModule
from fai_linop.ui.menu import MENU, ConsoleUI, entry_modules, render_menu
from helpers import output
from m5kit import USER, Fonts, context, mutating, run, runner_for

REPO = Path(__file__).resolve().parents[2]
TERMINATOR = (REPO / "configs" / "terminator" / "config").read_bytes()
M5_MODULE_FILES = sorted((REPO / "fai_linop" / "terminal").glob("*.py")) + sorted((REPO / "fai_linop" / "fonts").glob("*.py"))


@pytest.fixture(autouse=True)
def system(monkeypatch, tmp_path):
    monkeypatch.setenv("LOGNAME", USER)
    shells = tmp_path / "shells"
    shells.write_text("/bin/sh\n/bin/bash\n/usr/bin/zsh\n/usr/bin/fish\n")
    monkeypatch.setattr("fai_linop.terminal.ETC_SHELLS", shells)


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in root.rglob("*") if p.is_file()}


# ------------------------------------------------------------------ Terminator (D8)
FONT_STEPS = ("file:50-linop-fallback.conf", "fc-cache")  # K-2: the module's own font steps come last


def own_kinds(plan) -> list[str]:
    """The module's own steps, without its font steps (fontconfig file + fc-cache)."""
    return [a.kind for a in plan.actions if a.id not in FONT_STEPS]


def test_terminator_installs_and_deploys_byte_identical(make_ctx, tmp_path, isolated_home):
    """K-2 / D12: no GNOME in this profile, Terminator still installs its own font (JetBrains Mono, K-3)."""
    ctx = context(make_ctx, tmp_path)
    plan, result, checks = run(TerminatorModule(), ctx)
    assert [a.kind for a in plan.actions] == ["package", "file", "file", "command"]
    assert [a.id for a in plan.actions][-2:] == list(FONT_STEPS)
    assert {"terminator", "ttf-jetbrains-mono"} <= set(plan.actions[0].argv)  # one install step
    assert (isolated_home / ".config/terminator/config").read_bytes() == TERMINATOR  # D8: byte for byte
    assert b"<family>JetBrains Mono</family>" in (isolated_home / ".config/fontconfig/conf.d/50-linop-fallback.conf").read_bytes()
    assert result.status == "completed"
    assert any(c.name == "terminator-config-byte-identical" and c.ok for c in checks)
    notes = "\n".join(plan.notes)
    assert "terminator/config · font JetBrains Mono: native — package ttf-jetbrains-mono" in notes  # D35 (K-3)
    assert "dependency terminator/config · app terminator: native" in notes
    assert "dependency terminator/config · font" not in notes  # one font line, from the font steps


def test_terminator_font_on_every_family(make_ctx, tmp_path, isolated_home):
    for family, name in (("debian", "fonts-jetbrains-mono"), ("fedora", "jetbrains-mono-fonts")):
        ctx = context(make_ctx, tmp_path, family=family, runner=runner_for(family))
        plan = TerminatorModule().plan(ctx, {})
        assert name in plan.actions[0].argv, family


def test_terminator_second_run_and_changed_file(make_ctx, tmp_path, isolated_home, paths):
    fonts = Fonts(["JetBrains Mono", "DejaVu Sans", "DejaVu Sans Mono"])
    ctx = context(make_ctx, tmp_path, runner=runner_for(installed=("terminator",), fonts=fonts,
                                                        programs={"terminator": "/usr/bin/terminator"}))
    run(TerminatorModule(), ctx)
    assert TerminatorModule().plan(ctx, {}).empty  # idempotent
    target = isolated_home / ".config/terminator/config"
    target.write_bytes(TERMINATOR.replace(b"#241f31", b"#000000"))
    plan, _, _ = run(TerminatorModule(), ctx)
    assert plan.actions[0].diff and "-" in plan.actions[0].diff and target.read_bytes() == TERMINATOR
    assert ctx.backup.get(target) is not None


def test_terminator_symlink_is_not_replaced(make_ctx, tmp_path, isolated_home):
    real = isolated_home / "elsewhere"
    real.write_text("x")
    target = isolated_home / ".config/terminator/config"
    target.parent.mkdir(parents=True)
    target.symlink_to(real)
    ctx = context(make_ctx, tmp_path, runner=runner_for(installed=("terminator",)))
    plan = TerminatorModule().plan(ctx, {})
    assert not any(a.id == "file:terminator" for a in plan.actions) and any("symlink" in n for n in plan.notes)


# ------------------------------------------------------------------ Kitty
def test_kitty_creates_conf_only_when_absent(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path)
    plan, _, _ = run(KittyModule(), ctx, {"kitty_theme": "none"})
    conf = isolated_home / ".config/kitty/kitty.conf"
    assert conf.read_text() == KITTY_CONF_DEFAULT
    conf.write_text("font_size 13\n")
    plan = KittyModule().plan(ctx, {"kitty_theme": "none"})
    assert not any(a.kind == "file" for a in plan.actions) and conf.read_text() == "font_size 13\n"


def test_kitty_theme_without_a_pin_is_reported_not_downloaded(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path, runner=runner_for(installed=("kitty",)))
    plan = KittyModule().plan(ctx, {"kitty_theme": "dracula"})
    assert not any(a.kind == "git" for a in plan.actions)
    assert any("not applied, nothing downloaded" in n for n in plan.notes)
    assert not SOURCES["kitty-themes"].is_pinned  # owner must pin it (no invented SHA)


def test_kitty_theme_from_a_pinned_source_goes_into_the_block(make_ctx, tmp_path, isolated_home, monkeypatch):
    pinned = Source("kitty-themes", "https://github.com/kovidgoyal/kitty-themes.git", "a" * 40, "test",
                    {"dracula": "themes/Dracula.conf"})
    monkeypatch.setitem(SOURCES, "kitty-themes", pinned)
    conf = isolated_home / ".config/kitty/kitty.conf"
    conf.parent.mkdir(parents=True)
    conf.write_text("font_size 13\n")
    ctx = context(make_ctx, tmp_path, runner=runner_for(installed=("kitty",)))
    plan, _, _ = run(KittyModule(), ctx, {"kitty_theme": "dracula"})
    assert own_kinds(plan) == ["package", "git", "file"]  # package: JetBrainsMono Nerd Font (K-2)
    assert plan.actions[0].argv[-1] == "ttf-jetbrains-mono-nerd"
    text = conf.read_text()
    assert text.startswith("font_size 13\n" + BEGIN) and "include " in text and "Dracula.conf" in text
    fetch = next(c.argv for c in ctx.runner.calls if "fetch" in c.argv)
    assert fetch[-1] == "a" * 40


# ------------------------------------------------------------------ Alacritty
def test_alacritty_imports_a_pinned_theme_and_keeps_the_rest(make_ctx, tmp_path, isolated_home):
    conf = isolated_home / ".config/alacritty/alacritty.toml"
    conf.parent.mkdir(parents=True)
    conf.write_text("# my alacritty\n[font]\nsize = 11.0  # keep\n")
    ctx = context(make_ctx, tmp_path, runner=runner_for(installed=("alacritty",)))
    plan, _, _ = run(AlacrittyModule(), ctx, {"alacritty_theme": "dracula"})
    clone = next(a for a in plan.actions if a.kind == "git")
    assert clone.source.ref == "52d05307d64d988e16678f98f876b54592c2777f"
    text = conf.read_text()
    assert text.startswith("# my alacritty\n[font]\nsize = 11.0  # keep\n")
    assert "alacritty-theme/themes/dracula.toml" in text
    switched = with_import(text, "/t/alacritty-theme/themes/nord.toml", str(isolated_home / ".local/share/linop/themes/alacritty-theme"))
    assert "dracula" not in switched and "nord.toml" in switched


def test_alacritty_invalid_toml_is_not_touched(make_ctx, tmp_path, isolated_home):
    conf = isolated_home / ".config/alacritty/alacritty.toml"
    conf.parent.mkdir(parents=True)
    conf.write_text("this is = = not toml\n")
    ctx = context(make_ctx, tmp_path, runner=runner_for(installed=("alacritty",)))
    plan = AlacrittyModule().plan(ctx, {"alacritty_theme": "nord"})
    assert not any(a.kind == "file" for a in plan.actions) and any("not valid TOML" in n for n in plan.notes)


def test_alacritty_no_theme_touches_nothing(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path, runner=runner_for(installed=("alacritty",)))
    assert AlacrittyModule().plan(ctx, {"alacritty_theme": "none"}).empty


# ------------------------------------------------------------------ fish / bash
def test_fish_installs_adds_guarded_starship_block_and_chsh(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path)
    plan, result, _ = run(FishModule(), ctx, {"name": "fish", "set_default": True, "starship": True})
    assert [a.kind for a in plan.actions] == ["package", "file", "chsh"]
    text = (isolated_home / ".config/fish/config.fish").read_text()
    assert "if type -q starship\n    starship init fish | source\nend" in text
    assert ("sudo", "--", "chsh", "-s", "/usr/bin/fish", USER) in [c.argv for c in ctx.runner.calls]
    plan2 = FishModule().plan(ctx, {"name": "fish", "set_default": False, "starship": True})
    assert not any(a.kind == "file" for a in plan2.actions)  # idempotent block


def test_bash_block_keeps_bashrc_and_needs_no_package(make_ctx, tmp_path, isolated_home, paths):
    bashrc = isolated_home / ".bashrc"
    bashrc.write_bytes(b"# mine\nalias l=ls\n")
    ctx = context(make_ctx, tmp_path)
    plan, _, _ = run(BashModule(), ctx, {"name": "zsh", "set_default": True, "starship": True})
    assert [a.kind for a in plan.actions] == ["file"]  # bash is not the chosen login shell: no chsh
    new = bashrc.read_bytes()
    start, stop = find_block(new.decode())
    assert new[:start] + new[stop:] == b"# mine\nalias l=ls\n"
    assert b'eval "$(starship init bash)"' in new and b"command -v starship" in new
    BashModule().rollback(ctx, read_journal(paths.journal_file("test-run")))
    assert bashrc.read_bytes() == b"# mine\nalias l=ls\n"


# ------------------------------------------------------------------ Starship
def starship_runner(family="arch", **kw):
    runner = runner_for(family, **kw)
    runner.on(["starship", "preset", "pastel"], stdout="# pastel preset\nformat = '$all'\n")
    return runner


def test_starship_preset_written_and_user_edits_kept(make_ctx, tmp_path, isolated_home, paths):
    ctx = context(make_ctx, tmp_path, runner=starship_runner(installed=("starship",), programs={"starship": "/usr/bin/starship"},
                                                             fonts=Fonts(["JetBrainsMono Nerd Font", "DejaVu Sans Mono"])))
    plan, result, checks = run(StarshipModule(), ctx, {"starship_preset": "pastel"})
    target = isolated_home / ".config/starship.toml"
    assert target.read_text().startswith("# pastel preset") and (paths.state_dir / STATE).exists()
    assert all(c.ok for c in checks)
    assert StarshipModule().plan(ctx, {"starship_preset": "pastel"}).empty  # idempotent
    target.write_text("# my own prompt\n")
    plan = StarshipModule().plan(ctx, {"starship_preset": "pastel"})
    assert plan.empty and any("edited outside FAI_LinOP" in n for n in plan.notes)


def test_starship_installed_by_this_run_writes_the_preset_after_install(make_ctx, tmp_path, isolated_home):
    ctx = context(make_ctx, tmp_path, runner=starship_runner())
    plan, result, _ = run(StarshipModule(), ctx, {"starship_preset": "pastel"})
    assert own_kinds(plan) == ["package", "starship-preset"]
    assert {"starship", "ttf-jetbrains-mono-nerd"} <= set(plan.actions[0].argv) and result.status == "completed"
    assert (isolated_home / ".config/starship.toml").exists()


def test_starship_on_fedora_needs_explicit_copr_approval(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path, family="fedora", runner=starship_runner("fedora"))
    keys = [q.key for q in StarshipModule().questions(ctx)]
    assert "starship_copr" in keys
    plan = StarshipModule().plan(ctx, {"starship_preset": "pastel", "starship_copr": False})
    assert not any("copr" in " ".join(a.argv) for a in plan.actions) and not any(a.kind == "package" for a in plan.actions)
    assert any("COPR atim/starship is needed but not approved" in n for n in plan.notes)
    plan = StarshipModule().plan(ctx, {"starship_preset": "pastel", "starship_copr": True})
    assert ("dnf", "copr", "enable", "-y", "atim/starship") in [a.argv for a in plan.actions]


@pytest.mark.parametrize("family", ["debian"])
def test_starship_unavailable_is_reported_never_curl(make_ctx, tmp_path, family):
    ctx = context(make_ctx, tmp_path, family=family, runner=starship_runner(family))
    plan = StarshipModule().plan(ctx, {"starship_preset": "pastel"})
    assert not plan.actions
    notes = "\n".join(plan.notes)
    assert "unavailable: starship" in notes and "cannot be installed here" in notes


# ------------------------------------------------------------------ GNOME Terminal
def test_gnome_terminal_is_a_plain_package(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path)
    plan = GnomeTerminalModule().plan(ctx, {})
    assert [a.kind for a in plan.actions] == ["package"] and plan.actions[0].argv[-1] == "gnome-terminal"


# ------------------------------------------------------------------ every M5 module
MODULES = [m for m in default_registry().modules() if m.menu in ("personal", "terminal")]  # the M5 modules
OWNER_ALL = ('[shell]\nname = "zsh"\nohmyzsh = true\nstarship = true\nstarship_preset = "pastel"\n'
             '[terminal]\nkitty_theme = "dracula"\nalacritty_theme = "dracula"\n')


@pytest.mark.parametrize("module", MODULES, ids=lambda m: m.id)
def test_lifecycle_contract(module):
    for name in ("detect", "validate", "questions", "plan", "apply", "verify", "rollback"):
        assert callable(getattr(module, name))
    assert isinstance(type(module).reversible, bool) and module.title and module.features
    assert module.menu in ("personal", "terminal")
    rows = {r["id"] for r in F.load_features()}
    assert set(module.features) <= rows


@pytest.mark.parametrize("module", MODULES, ids=lambda m: m.id)
def test_dry_run_writes_nothing_and_executes_no_command(module, make_ctx, tmp_path, isolated_home, paths):
    (isolated_home / ".zshrc").write_text("# mine\n")
    (isolated_home / ".bashrc").write_text("# mine\n")
    before = snapshot(isolated_home)
    ctx = context(make_ctx, tmp_path, runner=starship_runner(), profile=OWNER_ALL, dry_run=True)
    answers = module.default_answers(ctx)
    module.detect(ctx)
    plan, result, checks = run(module, ctx, answers)
    assert ctx.runner.executed_mutating == []

    def user_files(snap):  # FAI_LinOP's own profile and log file are not the user's files
        return {k: v for k, v in snap.items() if "/.config/linop/" not in k and "/.local/state/linop/logs/" not in k}

    assert user_files(snapshot(isolated_home)) == user_files(before)
    assert not paths.runs_dir.exists() and checks == []
    assert result.status == "completed", result.messages


@pytest.mark.parametrize("module", MODULES, ids=lambda m: m.id)
def test_unknown_distribution_blocks_instead_of_crashing(module, make_ctx):
    ctx = make_ctx()
    assert any(p.blocking for p in module.validate(ctx, module.default_answers(ctx)))


def test_answers_land_in_the_m4_sections_and_stay_valid():
    sections = {m.id: m.profile_section for m in MODULES}
    assert set(sections.values()) == {"fonts", "terminal", "shell"}
    data = {"shell": {"name": "fish", "set_default": False, "ohmyzsh": True, "zsh_theme": "bira",
                      "starship": True, "starship_preset": "tokyo-night", "starship_copr": False},
            "terminal": {"kitty_theme": "nord", "alacritty_theme": "omni"}}
    assert validate_profile(data) == []
    assert validate_profile({"shell": {"zsh_theme": "nope"}}) != []


def test_terminal_and_font_modules_never_import_a_desktop():
    """D12: terminal / shell / font modules work without GNOME or Hyprland."""
    for path in M5_MODULE_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("fai_linop.desktop", "fai_linop.display")), (path, node.module)
            if isinstance(node, ast.Import):
                assert not any(a.name.startswith("fai_linop.desktop") for a in node.names), path


def test_modules_run_without_a_desktop_session(make_ctx, tmp_path):
    ctx = context(make_ctx, tmp_path)  # no session facts at all
    for module in MODULES:
        assert not [p for p in module.validate(ctx, module.default_answers(ctx)) if p.blocking], module.id


# ------------------------------------------------------------------ menu wiring
def test_personal_configuration_runs_the_m5_modules(console):
    registry = default_registry()
    personal = next(e for e in MENU if e.key == "personal")
    terminal = next(e for e in MENU if e.key == "terminal")
    ids = [m.id for m in entry_modules(personal, registry)]
    assert ids[:2] == ["fonts.manager", "terminal.terminator"] and "terminal.zsh" in ids and len(ids) == 9
    assert "fonts.manager" not in [m.id for m in entry_modules(terminal, registry)]
    render_menu(ConsoleUI(RunLog(console)), registry)
    text = output(console)
    assert "1. Personal Configuration\n" in text and "3. Terminal & Shell\n" in text
    assert "5. Gaming  (deferred)\n" in text  # both gaming modules deferred (D38 c)
    assert "7. Optimization\n" in text and "8. Debloat\n" in text and "6. Cybersecurity\n" in text


def test_module_classes_are_modules():
    assert all(isinstance(m, Module) for m in MODULES)
    assert sorted({m.id for m in MODULES}) == sorted(m.id for m in MODULES)
