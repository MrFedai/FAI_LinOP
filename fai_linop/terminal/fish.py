"""Fish + Starship prompt (F25, TRM-017).

v2.5 installed Starship with ``curl | sh`` outside Arch and appended to ``config.fish``. v4: fish from the
distribution, the Starship init in FAI_LinOP's marked block of ``~/.config/fish/config.fish`` (guarded by
``type -q starship``), diff + backup; ``chsh`` only when fish is chosen and not already the login shell.
"""

from __future__ import annotations

from typing import Any

from fai_linop.core.module import Context, Question
from fai_linop.dotfiles.diff import SAME
from fai_linop.require.resolver import home_of
from fai_linop.terminal import StepPlan, ShellModule, block_change, file_action, login_questions, plan_chsh
from fai_linop.terminal.bash import starship_note, starship_question

OWNER = "terminal.fish"
STARSHIP_INIT = ["if type -q starship", "    starship init fish | source", "end"]


class FishModule(ShellModule):
    id = "terminal.fish"
    title = "Fish + Starship"
    choice_label = "Fish"
    choice_hint = "suggestions built in, Starship presets"
    features = ("TRM-017",)
    order = 420
    packages = ("fish",)
    command = "fish"

    @property
    def profile_section(self) -> str:
        return "shell"

    def questions(self, ctx: Context) -> list[Question]:
        return [*login_questions(ctx, "fish"), starship_question(ctx, "config.fish")]

    def package_ids(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        ids = ["fish"]
        if answers.get("name") == "fish" and answers.get("set_default") and ctx.runner.which("chsh") is None:
            ids.append("chsh")
        return ids

    def steps(self, ctx: Context, answers: dict[str, Any], out: StepPlan) -> None:
        lines = STARSHIP_INIT if answers.get("starship") else None
        change = block_change("config.fish", home_of() / ".config" / "fish" / "config.fish", lines, OWNER)
        if change.status != SAME:
            what = "start Starship" if lines else "remove FAI_LinOP's Starship block"
            out.add(file_action(change, f"~/.config/fish/config.fish: {what} (only FAI_LinOP's block changes)"))
        if lines:
            out.add(None, starship_note(ctx))
        out.add(plan_chsh(ctx, "fish", answers))
