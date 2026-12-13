"""Zsh + Oh-My-Zsh (F25, TRM-011…TRM-016).

v2.5 ran the upstream ``install.sh`` through ``curl | sh`` and edited ``~/.zshrc`` with ``sed -i`` without a backup
(audit: rule 2). v4: Oh-My-Zsh and the plugin / theme checkouts come from pinned commits (D24). ONE question picks
the theme; every theme but ``none`` comes with Oh-My-Zsh (K-3). Oh-My-Zsh is not ONE-WAY (K-6): rollback removes
the ``~/.oh-my-zsh`` this run created, never one that was there before. The default plugin checkouts inside a
``~/.oh-my-zsh`` this run creates go with it and are not ONE-WAY either; into one that was there before they stay
ONE-WAY (D16), and powerlevel10k always does (D38). ``~/.zshrc`` changes only inside FAI_LinOP's marked block —
every other byte is kept, the diff is shown, a verified backup is journaled and a second run changes nothing. A
plugin whose command is missing is not enabled; FAI_LinOP adds no aliases. ``chsh`` only when the login shell is not zsh already.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fai_linop.core.module import Context, Question
from fai_linop.core.profile import ZSH_NO_OMZ, ZSH_THEME_HINTS, ZSH_THEMES
from fai_linop.dotfiles.diff import SAME, FileChange, read_bytes
from fai_linop.fonts.manager import FontInspector, zsh_font_dotfiles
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
P10K_TEMPLATE = Path(__file__).resolve().parent.parent / "data" / "p10k.zsh"
P10K_THEME = "powerlevel10k/powerlevel10k"
P10K_WIZARD_OFF = "POWERLEVEL9K_DISABLE_CONFIGURATION_WIZARD=true"
P10K_SOURCE = "[[ -r ~/.p10k.zsh ]] && source ~/.p10k.zsh"


def omz_complete(path: Path) -> bool:
    return (path / "oh-my-zsh.sh").is_file()


def uses_ohmyzsh(answers: dict[str, Any]) -> bool:
    """The theme decides (K-3): ``none`` = plain Zsh. An explicit ``ohmyzsh = False`` (older answers) is honoured."""
    return answers.get("zsh_theme") != ZSH_NO_OMZ and answers.get("ohmyzsh") is not False


def zshrc_lines(theme: str, plugins: list[str], *, sources_omz: bool) -> list[str]:
    """Block body. When the user's own lines already source Oh-My-Zsh, the block only sets theme + plugins and is
    placed before that line; otherwise it also exports ZSH and sources oh-my-zsh.sh itself."""
    core = [f'ZSH_THEME="{theme}"', f"plugins=({' '.join(plugins)})"]
    p10k = theme == P10K_THEME  # ready ~/.p10k.zsh, no configuration wizard (K-4)
    if p10k:
        core = [P10K_WIZARD_OFF, *core]
    tail = [P10K_SOURCE] if p10k else []
    if sources_omz:
        return [*core, *tail]
    return ['export ZSH="$HOME/.oh-my-zsh"', *core, 'source "$ZSH/oh-my-zsh.sh"', *tail]


def outside_block(text: str) -> str:
    span = find_block(text)
    return text if span is None else text[:span[0]] + text[span[1]:]


class ZshModule(ShellModule):
    id = "terminal.zsh"
    title = "Zsh + Oh-My-Zsh"
    choice_label = "Zsh"
    choice_hint = "themes: agnoster, powerlevel10k, ..."
    features = ("TRM-011", "TRM-012", "TRM-013", "TRM-014", "TRM-015", "TRM-016")
    reversible = False  # powerlevel10k (+ plugins into an existing ~/.oh-my-zsh) are ONE-WAY (D16); rest rolls back
    order = 410
    command = "zsh"

    @property
    def profile_section(self) -> str:
        return "shell"

    def questions(self, ctx: Context) -> list[Question]:
        p = ctx.profile
        return [
            *login_questions(ctx, "zsh"),
            # one question (K-3): a theme comes with Oh-My-Zsh, none = plain Zsh; the profile's ohmyzsh follows it
            Question("zsh_theme", "Which Zsh theme?", kind="choice", default=p.setting("shell", "zsh_theme"),
                     choices=THEMES, hints=ZSH_THEME_HINTS, detail="a theme comes with Oh-My-Zsh and its plugins"),
        ]

    def removable_clone(self, path: Path) -> bool:
        return path == home_of() / ".oh-my-zsh"  # the only reversible checkout; the path is fixed (K-6)

    def font_dotfiles(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        return zsh_font_dotfiles(answers)  # agnoster / powerlevel10k: Powerline + Nerd glyphs (K-2)

    def package_ids(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        ids = ["zsh"]
        if uses_ohmyzsh(answers):
            ids.append("git")
        if answers.get("name") == "zsh" and answers.get("set_default") and ctx.runner.which("chsh") is None:
            ids.append("chsh")
        return ids

    def steps(self, ctx: Context, answers: dict[str, Any], out: StepPlan) -> None:
        home = home_of()
        zshrc = home / ".zshrc"
        if not uses_ohmyzsh(answers):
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
        # not ONE-WAY (K-6): planned only while ~/.oh-my-zsh is absent, so rollback removes what this run made
        action, note = plan_clone(sources.get("ohmyzsh"), omz, omz_complete, label="Oh-My-Zsh")
        out.add(action, note)
        # plugins cloned into a ~/.oh-my-zsh this run creates are removed with it: not ONE-WAY (K-6)
        plugins_one_way = action is None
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
        if theme == P10K_THEME:
            self._p10k_file(ctx, out, home)
        if theme in ("agnoster", P10K_THEME):
            out.notes.append(f"{theme.split('/')[0]} draws Powerline / Nerd glyphs: their fonts are installed here "
                             "where packaged, otherwise the fallback is reported (font lines below, D35)")

        plugins: list[str] = []
        for name in ctx.profile.setting("shell", "zsh_plugins"):
            reason = self._plugin_problem(ctx, name, omz, custom, answers)
            if name in EXTERNAL_PLUGINS and not reason:
                dest = custom / "plugins" / name
                act, note = plan_clone(sources.get(name), dest, has_files, one_way=plugins_one_way)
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

    def _p10k_file(self, ctx: Context, out: StepPlan, home: Path) -> None:
        """~/.p10k.zsh from FAI_LinOP's own template (data/p10k.zsh): the pinned clone does not exist yet at plan
        time and nothing is downloaded. An existing file (the user's own wizard output) is never touched; rollback
        removes only a file FAI_LinOP created (K-4)."""
        target = home / ".p10k.zsh"
        if target.exists():
            return
        nerd = any("nerd font" in f for f in FontInspector(ctx.runner).families()) or \
            any("nerd" in p for p in out.fonts.packages)
        mode, why = ("nerdfont-complete", "Nerd Font present") if nerd else \
            ("ascii", "no Nerd Font: icon-free mode, no missing-glyph boxes")
        text = P10K_TEMPLATE.read_text(encoding="utf-8").replace("__LINOP_MODE__", mode) \
            .replace("__LINOP_MODE_NOTE__", f"POWERLEVEL9K_MODE chosen by FAI_LinOP: {why}")
        change = FileChange("p10k.zsh", target, text.encode("utf-8"), None, "/dev/null", f"{OWNER} (template)")
        out.add(file_action(change, f"Create ~/.p10k.zsh for powerlevel10k (mode {mode}, no wizard)"))

    def _plugin_problem(self, ctx: Context, name: str, omz: Path, custom: Path, answers: dict[str, Any]) -> str:
        command = PLUGIN_COMMANDS.get(name)
        if command and ctx.runner.which(command) is None and not (command == "git" and uses_ohmyzsh(answers)):
            return f"needs the `{command}` command, which is not installed"
        if name in EXTERNAL_PLUGINS or not omz_complete(omz):
            return ""  # bundled plugins are checked once Oh-My-Zsh is present
        if not (omz / "plugins" / name).is_dir() and not (custom / "plugins" / name).is_dir():
            return "no such Oh-My-Zsh plugin"
        return ""
