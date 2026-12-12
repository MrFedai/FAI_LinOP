"""Zsh + Oh-My-Zsh (F25, TRM-011…TRM-016).

v2.5 ran the upstream ``install.sh`` through ``curl | sh`` and edited ``~/.zshrc`` with ``sed -i`` without a backup
(audit: rule 2). v4: Oh-My-Zsh and the plugin / theme checkouts come from pinned commits (D24) and are labelled
ONE-WAY (D16); ``~/.zshrc`` changes only inside FAI_LinOP's marked block — every other byte is kept, the diff is
shown, a verified backup is journaled and a second run changes nothing. A plugin whose command is missing is not
enabled; FAI_LinOP adds no aliases. ``chsh`` only when the login shell is not zsh already.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fai_linop.core.module import Context, Question
from fai_linop.core.profile import ZSH_THEME_HINTS, ZSH_THEMES
from fai_linop.dotfiles.diff import SAME, read_bytes
from fai_linop.fonts.manager import zsh_font_dotfiles
from fai_linop.require.resolver import home_of
from fai_linop.terminal import (
    StepPlan,
    ShellModule,
    block_change,
    file_action,
    find_block,
    has_files,
    load_sources,
    login_questions,
    plan_chsh,
    plan_clone,
)

THEMES = ZSH_THEMES
EXTERNAL_PLUGINS = ("zsh-autosuggestions", "zsh-syntax-highlighting")  # cloned into $ZSH_CUSTOM/plugins
# Oh-My-Zsh plugins that only make sense with their program installed (the plugin is skipped otherwise).
PLUGIN_COMMANDS = {
    "git": "git", "docker": "docker", "docker-compose": "docker-compose", "kubectl": "kubectl", "helm": "helm",
    "npm": "npm", "node": "node", "pip": "pip", "python": "python3", "rust": "cargo", "golang": "go",
    "terraform": "terraform", "fzf": "fzf", "tmux": "tmux", "sudo": "sudo", "systemd": "systemctl",
}
OMZ_SOURCE = r"^[ \t]*(?:source|\.)[ \t]+\S*oh-my-zsh\.sh"
OWNER = "terminal.zsh"


def omz_complete(path: Path) -> bool:
    return (path / "oh-my-zsh.sh").is_file()


def zshrc_lines(theme: str, plugins: list[str], *, sources_omz: bool) -> list[str]:
    """Block body. When the user's own lines already source Oh-My-Zsh, the block only sets theme + plugins and is
    placed before that line; otherwise it also exports ZSH and sources oh-my-zsh.sh itself."""
    core = [f'ZSH_THEME="{theme}"', f"plugins=({' '.join(plugins)})"]
    if sources_omz:
        return core
    return ['export ZSH="$HOME/.oh-my-zsh"', *core, 'source "$ZSH/oh-my-zsh.sh"']


def outside_block(text: str) -> str:
    span = find_block(text)
    return text if span is None else text[:span[0]] + text[span[1]:]


class ZshModule(ShellModule):
    id = "terminal.zsh"
    title = "Zsh + Oh-My-Zsh"
    choice_label = "Zsh"
    choice_hint = "themes: agnoster, powerlevel10k, ..."
    features = ("TRM-011", "TRM-012", "TRM-013", "TRM-014", "TRM-015", "TRM-016")
    reversible = False  # Oh-My-Zsh / plugin checkouts are ONE-WAY (D16); ~/.zshrc and chsh are rolled back
    order = 410
    command = "zsh"

    @property
    def profile_section(self) -> str:
        return "shell"

    def questions(self, ctx: Context) -> list[Question]:
        p = ctx.profile
        return [
            *login_questions(ctx, "zsh"),
            Question("ohmyzsh", "Install Oh-My-Zsh?", default=p.setting("shell", "ohmyzsh"),
                     detail="themes and plugins for zsh; a pinned git checkout that rollback does not remove"),
            # the theme is an Oh-My-Zsh setting: no question after "no" (D37)
            Question("zsh_theme", "Which Zsh theme?", kind="choice", default=p.setting("shell", "zsh_theme"),
                     choices=THEMES, hints=ZSH_THEME_HINTS, when=lambda answers: bool(answers.get("ohmyzsh"))),
        ]

    def font_dotfiles(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        return zsh_font_dotfiles(answers)  # agnoster / powerlevel10k: Powerline + Nerd glyphs (K-2)

    def package_ids(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        ids = ["zsh"]
        if answers.get("ohmyzsh"):
            ids.append("git")
        if answers.get("name") == "zsh" and answers.get("set_default") and ctx.runner.which("chsh") is None:
            ids.append("chsh")
        return ids

    def steps(self, ctx: Context, answers: dict[str, Any], out: StepPlan) -> None:
        home = home_of()
        zshrc = home / ".zshrc"
        if not answers.get("ohmyzsh"):
            change = block_change("zshrc", zshrc, None, OWNER)
            if change.status != SAME:
                out.add(file_action(change, "Remove FAI_LinOP's Oh-My-Zsh block from ~/.zshrc (Oh-My-Zsh is off)"))
            else:
                out.notes.append("Oh-My-Zsh is off: theme and plugins are not configured, ~/.zshrc is not touched")
        else:
            self._ohmyzsh(ctx, answers, out, home, zshrc)
        out.add(plan_chsh(ctx, "zsh", answers))

    # ---------------------------------------------------------------- Oh-My-Zsh
    def _ohmyzsh(self, ctx: Context, answers: dict[str, Any], out: StepPlan, home: Path, zshrc: Path) -> None:
        sources = load_sources()
        omz = home / ".oh-my-zsh"
        custom = omz / "custom"
        action, note = plan_clone(sources.get("ohmyzsh"), omz, omz_complete, one_way=True, label="Oh-My-Zsh")
        out.add(action, note)
        if not omz_complete(omz) and action is None:
            out.notes.append("~/.zshrc is not changed: Oh-My-Zsh is not available (see above)")
            return

        theme = str(answers.get("zsh_theme") or "robbyrussell")
        if theme == "powerlevel10k":
            dest = custom / "themes" / "powerlevel10k"
            act, note = plan_clone(sources.get("powerlevel10k"), dest, has_files, one_way=True)
            out.add(act, note)
            if act is None and not has_files(dest):
                out.notes.append("powerlevel10k is not available: theme robbyrussell is used instead")
                theme = "robbyrussell"
            else:
                theme = "powerlevel10k/powerlevel10k"
        if theme in ("agnoster", "powerlevel10k/powerlevel10k"):
            out.notes.append(f"{theme.split('/')[0]} draws Powerline / Nerd glyphs: their fonts are installed here "
                             "where packaged, otherwise the fallback is reported (font lines below, D35)")

        plugins: list[str] = []
        for name in ctx.profile.setting("shell", "zsh_plugins"):
            reason = self._plugin_problem(ctx, name, omz, custom, answers)
            if name in EXTERNAL_PLUGINS and not reason:
                dest = custom / "plugins" / name
                act, note = plan_clone(sources.get(name), dest, has_files, one_way=True)
                out.add(act, note)
                if act is None and not has_files(dest):
                    reason = "not available"
            if reason:
                out.notes.append(f"zsh plugin {name}: {reason} — not enabled")
            elif name not in plugins:
                plugins.append(name)

        text = (read_bytes(zshrc) or b"").decode("utf-8", "surrogateescape")
        sources_omz = re.search(OMZ_SOURCE, outside_block(text), re.M) is not None
        change = block_change("zshrc", zshrc, zshrc_lines(theme, plugins, sources_omz=sources_omz), OWNER,
                              before=OMZ_SOURCE if sources_omz else None)
        if change.status != SAME:
            out.add(file_action(change, f"~/.zshrc: Oh-My-Zsh theme {theme}, plugins ({' '.join(plugins) or 'none'})"
                                        " in FAI_LinOP's block; lines outside it are kept byte for byte"))

    def _plugin_problem(self, ctx: Context, name: str, omz: Path, custom: Path, answers: dict[str, Any]) -> str:
        command = PLUGIN_COMMANDS.get(name)
        if command and ctx.runner.which(command) is None and not (command == "git" and answers.get("ohmyzsh")):
            return f"needs the `{command}` command, which is not installed"
        if name in EXTERNAL_PLUGINS or not omz_complete(omz):
            return ""  # bundled plugins are checked once Oh-My-Zsh is present
        if not (omz / "plugins" / name).is_dir() and not (custom / "plugins" / name).is_dir():
            return "no such Oh-My-Zsh plugin"
        return ""
