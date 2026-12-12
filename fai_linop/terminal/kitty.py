"""Kitty (F24, TRM-007, TRM-008).

v2.5 downloaded theme files with ``curl`` from a moving branch (4 of 5 URLs were 404 and the error page became the
config) and always wrote ``kitty.conf``. v4: a missing ``kitty.conf`` is created with the JetBrainsMono Nerd Font
default; an existing one is never replaced — only FAI_LinOP's marked block (``include`` of the theme) is added or
updated, with diff + backup. A theme comes only from a pinned commit of kitty-themes; without a pin nothing is
downloaded and the summary says so (D16, D35).
"""

from __future__ import annotations

from typing import Any

from fai_linop.core.module import Context, Question
from fai_linop.core.profile import KITTY_THEME_HINTS, KITTY_THEMES
from fai_linop.dotfiles.diff import SAME, FileChange, read_bytes
from fai_linop.require.resolver import home_of
from fai_linop.terminal import (
    StepPlan,
    EmulatorModule,
    block_change,
    file_action,
    has_files,
    load_sources,
    plan_clone,
    set_block,
)

KITTY_CONF_DEFAULT = "font_family JetBrainsMono Nerd Font\n"
THEMES = KITTY_THEMES
OWNER = "terminal.kitty"
THEMES_DIR = ".local/share/linop/themes"  # FAI_LinOP's own checkouts (relative to $HOME)


class KittyModule(EmulatorModule):
    id = "terminal.kitty"
    title = "Kitty"
    choice_hint = "GPU accelerated, themes"
    emulator = "kitty"
    features = ("TRM-007", "TRM-008")
    order = 310
    packages = ("kitty",)
    command = "kitty"

    @property
    def profile_section(self) -> str:
        return "terminal"

    def font_dotfiles(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        return ["generated:kitty.conf"]  # JetBrainsMono Nerd Font (K-2)

    def questions(self, ctx: Context) -> list[Question]:
        return [Question("kitty_theme", "Which Kitty theme?", kind="choice",
                         default=ctx.profile.setting("terminal", "kitty_theme"), choices=THEMES,
                         hints=KITTY_THEME_HINTS)]

    def steps(self, ctx: Context, answers: dict[str, Any], out: StepPlan) -> None:
        home = home_of()
        conf = home / ".config" / "kitty" / "kitty.conf"
        theme = str(answers.get("kitty_theme") or "none")
        lines = self._theme_lines(theme, home, out)
        old = read_bytes(conf)
        if old is None:  # created only when absent (v2.5 intent, never overwrite)
            new = set_block(KITTY_CONF_DEFAULT, lines, OWNER).encode("utf-8")
            change = FileChange("kitty.conf", conf, new, None, "live:~/.config/kitty/kitty.conf", f"{OWNER} (new)")
            out.add(file_action(change, "Create ~/.config/kitty/kitty.conf (JetBrainsMono Nerd Font"
                                        + (f", theme {theme})" if lines else ")")))
            return
        change = block_change("kitty.conf", conf, lines, OWNER)
        if change.status != SAME:
            what = f"include theme {theme}" if lines else "remove FAI_LinOP's theme include"
            out.add(file_action(change, f"~/.config/kitty/kitty.conf: {what} (only FAI_LinOP's block changes)"))
        else:
            out.notes.append("existing ~/.config/kitty/kitty.conf kept as it is")

    @staticmethod
    def _theme_lines(theme: str, home, out: StepPlan) -> list[str] | None:
        if theme == "none":
            return None
        source = load_sources().get("kitty-themes")
        path = source.themes.get(theme) if source else None
        if source is None or not source.is_pinned or not path:
            out.notes.append(f"Kitty theme {theme}: kitty-themes has no pinned commit / theme file "
                             "(fai_linop/terminal SOURCES) — not applied, nothing downloaded (owner sets the pin)")
            return None
        dest = home / THEMES_DIR / "kitty-themes"
        action, note = plan_clone(source, dest, has_files)
        out.add(action, note)
        if action is None and not has_files(dest):
            return None
        return [f"include {dest / path}"]
