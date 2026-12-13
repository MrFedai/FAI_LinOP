"""Short questions (D37, owner 2026-12-11, v4.1.1 O2): a question line is at most 50 characters, one verb, no
brackets, no command names or decision codes; what it does is one dim line printed BEFORE the question. A question
whose answer cannot change the plan is not asked; the second confirmation names what it confirms.
FakeRunner + tmp HOME only."""

from __future__ import annotations

import functools
import io
import re

import pytest

from fai_linop.core.flow import StagedFlow, overwrite_prompt, remove_prompt
from fai_linop.core.module import Action, Module, Plan, Question
from fai_linop.core.preflight import CheckResult, Preflight
from fai_linop.core.registry import default_registry
from fai_linop.fonts.manager import FontsModule
from fai_linop.security.tools import ToolsModule, load_categories
from fai_linop.terminal import zsh as Z
from fai_linop.terminal.fish import FishModule
from fai_linop.ui import keys
from fai_linop.ui.keys import ENTER
from fai_linop.ui.menu import ConsoleUI
from helpers import output
from m5kit import USER, context, runner_for
from seckit import sec_ctx

MAX = 50
FORBIDDEN = re.compile(r"\bchsh\b|\bfirecfg\b|★|\bpresets?\b|\bD\d+\b|\bM\d+\b|\bONE-WAY\b")


def preflight(ctx):
    return Preflight(ctx.runner, ctx.log, disk=lambda: CheckResult("disk", True, "ok"),
                     network=lambda required: CheckResult("network", True, "ok"),
                     sudo=lambda runner: CheckResult("sudo", True, "ok"), speed=None)


def staged(ctx, modules, answers):
    ui = ConsoleUI(ctx.log, stream=io.StringIO(answers))
    return StagedFlow(ctx, ui, preflight(ctx)).run(modules)


def check_line(text: str, where: str) -> None:
    assert len(text) <= MAX, f"{where}: {len(text)} characters: {text!r}"
    assert "(" not in text and "[" not in text, f"{where}: brackets: {text!r}"
    assert not text.startswith("Configure "), f"{where}: {text!r}"
    assert not FORBIDDEN.search(text), f"{where}: command name / code / jargon: {text!r}"


# ------------------------------------------------------------------ every module in the flow and every Deferred one
ALL_MODULES = default_registry().all_modules()


@pytest.fixture(autouse=True)
def shells(monkeypatch, tmp_path):
    monkeypatch.setenv("LOGNAME", USER)
    etc = tmp_path / "shells"
    etc.write_text("/bin/sh\n/bin/bash\n/usr/bin/zsh\n/usr/bin/fish\n")
    monkeypatch.setattr("fai_linop.terminal.ETC_SHELLS", etc)


def test_the_registry_holds_the_flow_and_the_deferred_modules():
    ids = {m.id for m in ALL_MODULES}
    assert {"system.base", "hardware.drivers", "fonts.manager", "desktop.gnome", "desktop.kde", "desktop.xfce",
            "desktop.generic", "apps.install", "security.blackarch", "security.tools", "debloat.review",
            "debloat.gnome", "optimize.steps", "optimize.cleanup"} <= ids
    assert {m.id for m, _ in default_registry().deferred()} <= ids


@pytest.mark.parametrize("module", [m for m in ALL_MODULES if not m.choice_group], ids=lambda m: m.id)
def test_module_yes_no_is_short_with_a_detail_line(module: Module, make_ctx, tmp_path):
    ctx, _ = sec_ctx(make_ctx, tmp_path)
    prompt = module.ask_prompt(ctx)
    check_line(prompt, module.id)
    assert prompt.endswith("?") and module.ask, module.id  # every module words its own verb (no "Configure X")
    assert module.summary, f"{module.id}: no detail line"


@pytest.mark.parametrize("family", ["arch", "debian", "fedora"])
@pytest.mark.parametrize("module", ALL_MODULES, ids=lambda m: m.id)
def test_module_questions_are_short(module: Module, family, make_ctx, tmp_path):
    """Choice groups' own pick (terminal / shell) is out of scope; their members' questions are not."""
    ctx, _ = sec_ctx(make_ctx, tmp_path, family=family)
    for q in module.questions(ctx):
        check_line(q.prompt, f"{module.id}.{q.key} on {family}")


# ------------------------------------------------------------------ 401: the detail line comes first, both modes
QUESTIONS = [
    Question("ok", "Use zsh as your shell?", default=True, detail="new terminals open with zsh"),
    Question("theme", "Which Zsh theme?", kind="choice", default="b", choices=("a", "b"),
             detail="themes come with Oh-My-Zsh"),
    Question("word", "Paste the checksum", kind="text", default="", detail="sha256 from the download page"),
]


@pytest.mark.parametrize("question", QUESTIONS, ids=lambda q: q.key)
def test_detail_line_is_printed_before_the_question_numbered(make_ctx, console, question):
    ctx = make_ctx()
    ConsoleUI(ctx.log, stream=io.StringIO("\n")).ask(question, question.default)
    text = output(console)
    assert f"   {question.detail}\n" in text
    assert text.index(question.detail) < text.index(f">> {question.prompt}")


def test_detail_line_is_printed_before_the_arrow_key_list(make_ctx, console, monkeypatch):
    ctx = make_ctx()
    monkeypatch.setattr(keys, "interactive", lambda console, stream: True)
    monkeypatch.setattr(keys, "pick_one", functools.partial(keys.pick_one, keys=iter([ENTER]).__next__))
    answer = ConsoleUI(ctx.log).ask(QUESTIONS[1], "b")
    text = output(console)
    assert answer == "b"
    assert text.index("themes come with Oh-My-Zsh") < text.index(">> Which Zsh theme?")


def test_module_detail_line_before_its_yes_no(make_ctx, console):
    class Short(Module):
        id, title, ask, summary = "demo.short", "Short", "Update the system", "full upgrade, git and build tools"

        def plan(self, ctx, answers):
            return Plan(self.id)

    ctx = make_ctx()
    staged(ctx, [Short()], "n\n")
    text = output(console)
    assert "   full upgrade, git and build tools\n>> Update the system? [y/n] (n): " in text


# ------------------------------------------------------------------ 402: the second question names what it confirms
class Writer(Module):
    """Plans what ``kind`` says: a file overwrite, a new file, a package removal or a one-way step."""

    id, title, ask, summary = "demo.writer", "Writer", "Write things", "writes things"

    def __init__(self, actions):
        self.actions = actions

    def plan(self, ctx, answers):
        return Plan(self.id, list(self.actions))


def overwrite(path, aid="f"):
    return Action(aid, f"write {path}", kind="file", diff=f"--- {path}\n+++ {path}\n-a\n+b\n", argv=("true",))


def test_overwrite_of_one_file_names_it(make_ctx, console, isolated_home):
    ctx = make_ctx()  # a real run: a dry run prints "would overwrite" and asks nothing (owner K-3, v4.1.2 9)
    staged(ctx, [Writer([overwrite(f"{isolated_home}/.zshrc")])], "y\nn\n")
    text = output(console)
    assert ">> Overwrite ~/.zshrc? [y/n] (y): " in text
    assert text.index("a backup is kept; linop rollback restores it") < text.index(">> Overwrite ~/.zshrc?")
    # v4.3.2 K-1: the summary showed one line per file; the dim hint sits right above the question
    assert "~/.zshrc: 1 line changed" in text and "\n-a\n" not in text
    assert "   -v shows the full diff\n>> Overwrite ~/.zshrc?" in text


def test_overwrite_of_several_files_counts_them(make_ctx, console, isolated_home):
    ctx = make_ctx()  # real run, answered "n": nothing is applied
    files = [overwrite(f"{isolated_home}/.zshrc", "a"), overwrite("/etc/pacman.conf", "b"),
             overwrite(f"{isolated_home}/.config/kitty/kitty.conf", "c")]
    staged(ctx, [Writer(files)], "y\nn\n")
    assert ">> Overwrite 3 files? [y/n] (y): " in output(console)


def test_plan_that_overwrites_nothing_asks_no_second_question(make_ctx, console):
    ctx = make_ctx(dry_run=True)
    outcome = staged(ctx, [Writer([Action("new", "create a new file", kind="file", argv=("true",))])], "y\n")
    text = output(console)
    assert "Overwrite" not in text and "Remove" not in text and "one-way" not in text
    assert outcome.results[0].status == "completed"


def test_package_removal_names_the_package_default_no(make_ctx, console):
    ctx = make_ctx(dry_run=True)
    rm = Action("rm", "remove one package", kind="package", argv=("pkgrm", "libold"), removes=("libold",))
    outcome = staged(ctx, [Writer([rm])], "y\n\n")  # Enter = the default
    assert ">> Remove libold? [y/n] (n): " in output(console)
    assert outcome.results[0].status == "skipped"


def test_one_way_step_is_named_and_confirmed(make_ctx, console):
    ctx = make_ctx(dry_run=True)
    clone = Action("git", "clone a checkout", kind="git", one_way=True, argv=("true",))
    staged(ctx, [Writer([clone])], "y\nn\n")
    text = output(console)
    assert ">> Run the one-way step? [y/n] (y): " in text
    assert text.index("linop rollback cannot undo this") < text.index(">> Run the one-way step?")


def test_second_question_texts_stay_short():
    assert overwrite_prompt(["~/.config/a/very/long/path/that/goes/on/and/on/settings.conf"]) == \
        "Overwrite settings.conf?"
    assert overwrite_prompt(["", ""]) == "Overwrite 2 files?"
    assert remove_prompt(["a", "b"]) == "Remove 2 packages?"
    for text in (overwrite_prompt(["x" * 80]), remove_prompt(["y" * 80])):
        check_line(text, "second question")


# ------------------------------------------------------------------ 404: no login-shell question when it already is
ZSH_PROFILE = '[shell]\nname = "zsh"\nset_default = false\nohmyzsh = false\nzsh_theme = "agnoster"\n'
FISH_PROFILE = '[shell]\nname = "fish"\nset_default = false\nstarship = false\n'


def shell_ctx(make_ctx, tmp_path, shell, login, profile):
    runner = runner_for(installed=(shell,), programs={shell: f"/usr/bin/{shell}"}, login=login)
    return context(make_ctx, tmp_path, runner=runner, profile=profile, dry_run=True)


# the shell's next question: Zsh's theme pick (Enter keeps the default, K-3), Fish's Starship yes / no
NEXT = {"zsh": "", "fish": "n"}


@pytest.mark.parametrize(("module", "profile"), [(Z.ZshModule(), ZSH_PROFILE), (FishModule(), FISH_PROFILE)],
                         ids=["zsh", "fish"])
def test_login_shell_already_chosen_asks_nothing_and_keeps_the_profile(make_ctx, tmp_path, console, module, profile):
    shell = module.command
    ctx = shell_ctx(make_ctx, tmp_path, shell, f"/usr/bin/{shell}", profile)
    assert "set_default" not in [q.key for q in module.questions(ctx)]
    staged(ctx, [module], f"1\n{NEXT[shell]}\n")  # pick the shell, then its next question
    text = output(console)
    assert f"Use {shell} as your shell?" not in text
    assert not any(a.kind == "chsh" for a in module.plan(ctx, module.default_answers(ctx)).actions)
    assert not [c for c in ctx.runner.calls if "chsh" in c.argv]
    assert ctx.profile.setting("shell", "set_default") is False  # untouched, not removed


@pytest.mark.parametrize(("module", "profile"), [(Z.ZshModule(), ZSH_PROFILE), (FishModule(), FISH_PROFILE)],
                         ids=["zsh", "fish"])
def test_login_shell_bash_asks_and_plans_chsh(make_ctx, tmp_path, console, module, profile):
    shell = module.command
    ctx = shell_ctx(make_ctx, tmp_path, shell, "/bin/bash", profile)
    staged(ctx, [module], f"1\ny\n{NEXT[shell]}\n")  # pick the shell, yes to the login shell, the next question
    text = output(console)
    assert f"   new terminals open with {shell}\n>> Use {shell} as your shell? [y/n] (n): " in text
    assert ctx.profile.setting("shell", "set_default") is True
    answers = {**module.default_answers(ctx), "name": shell}
    assert any(a.kind == "chsh" for a in module.plan(ctx, answers).actions)


# ------------------------------------------------------------------ 407: questions whose answer cannot matter
def test_one_zsh_theme_question_and_an_older_no_reads_as_none(make_ctx, tmp_path, console):
    """K-3: no "Install Oh-My-Zsh?"; an older profile's ohmyzsh = false is the theme none, the file keeps its keys."""
    ctx = shell_ctx(make_ctx, tmp_path, "zsh", "/usr/bin/zsh", ZSH_PROFILE)
    staged(ctx, [Z.ZshModule()], "1\n\n")
    text = output(console)
    assert "Install Oh-My-Zsh?" not in text and ">> Which Zsh theme?" in text
    assert ctx.profile.setting("shell", "zsh_theme") == "none" and ctx.profile.get("shell", "ohmyzsh") is False
    assert 'zsh_theme = "agnoster"' in ctx.profile.dumps() and "ohmyzsh = false" in ctx.profile.dumps()


def test_third_party_question_only_when_the_selection_needs_one(make_ctx, tmp_path):
    ctx, _ = sec_ctx(make_ctx, tmp_path)
    module = ToolsModule()
    question = next(q for q in module.questions(ctx) if q.key == "third_party")
    cats = load_categories()
    assert not question.wanted({"categories": []})
    assert not question.wanted({"categories": ["defence", "audit"]})  # all from the Arch repositories
    assert question.wanted({"categories": ["web"]})  # burpsuite comes from the AUR
    for key in cats:
        assert question.wanted({"categories": [key]}) is bool(module.third_party(ctx, cats, {"categories": [key]}))


def test_fonts_with_nothing_to_do_ask_nothing(make_ctx, tmp_path, console, monkeypatch):
    ctx = context(make_ctx, tmp_path, dry_run=True)
    monkeypatch.setattr(FontsModule, "plan", lambda self, ctx, answers: Plan(self.id, notes=["all present"]))
    outcome = staged(ctx, [FontsModule()], "")  # no answer is read: an empty stream would end the run
    text = output(console)
    assert "✓ Fonts — nothing to do" in text and "Set up fonts?" not in text  # the row form (v4.3.2 K-3)
    assert outcome.results[0].status == "completed"


def test_fonts_with_work_still_ask(make_ctx, tmp_path, console, monkeypatch):
    ctx = context(make_ctx, tmp_path, dry_run=True)
    work = Plan("fonts.manager", [Action("fc-cache", "Refresh the font cache", argv=("fc-cache", "-f"))])
    monkeypatch.setattr(FontsModule, "plan", lambda self, ctx, answers: work)
    staged(ctx, [FontsModule()], "n\n")
    text = output(console)
    assert ">> Set up fonts?" in text and "nothing to do" not in text
