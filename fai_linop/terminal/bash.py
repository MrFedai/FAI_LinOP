"""Bash + Starship prompt (F25, TRM-018).

v2.5 appended ``eval "$(starship init bash)"`` to ``~/.bashrc`` without a backup and installed Starship with
``curl | sh`` outside Arch. v4: the init line sits in FAI_LinOP's marked block, guarded by ``command -v starship``
(no error while Starship is missing), with diff + backup; Starship itself comes from the Starship module (package or
report, never ``curl | sh``). Bash is part of every base system, so nothing is installed for it.
"""

from __future__ import annotations

from typing import Any

from fai_linop.core.module import Context, Question
from fai_linop.dotfiles.diff import SAME
from fai_linop.require.resolver import home_of
from fai_linop.terminal import StepPlan, ShellModule, block_change, file_action, login_questions, plan_chsh

OWNER = "terminal.bash"
STARSHIP_INIT = ["if command -v starship >/dev/null 2>&1; then", '    eval "$(starship init bash)"', "fi"]


def starship_question(ctx: Context, rc: str) -> Question:
    return Question("starship", f"Start Starship in {rc}?", default=ctx.profile.setting("shell", "starship"),
                    detail="a colourful prompt; it starts only when starship is installed")


def starship_note(ctx: Context) -> str:
    if ctx.runner.which("starship") is None and not ctx.profile.module_enabled("terminal.starship"):
        return "starship is not installed: the init line waits for it (enable the Starship module to install it)"
    return ""


class BashModule(ShellModule):
    id = "terminal.bash"
    title = "Bash + Starship"
    choice_label = "Bash"
    choice_hint = "Starship presets"
    features = ("TRM-018",)
    order = 430
    command = "bash"

    @property
    def profile_section(self) -> str:
        return "shell"

    def questions(self, ctx: Context) -> list[Question]:
        return [*login_questions(ctx, "bash"), starship_question(ctx, "~/.bashrc")]

    def package_ids(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        if answers.get("name") == "bash" and answers.get("set_default") and ctx.runner.which("chsh") is None:
            return ["chsh"]
        return []

    def steps(self, ctx: Context, answers: dict[str, Any], out: StepPlan) -> None:
        lines = STARSHIP_INIT if answers.get("starship") else None
        change = block_change("bashrc", home_of() / ".bashrc", lines, OWNER)
        if change.status != SAME:
            what = "start Starship" if lines else "remove FAI_LinOP's Starship block"
            out.add(file_action(change, f"~/.bashrc: {what} (only FAI_LinOP's block changes)"))
        if lines:
            out.add(None, starship_note(ctx))
        out.add(plan_chsh(ctx, "bash", answers))
