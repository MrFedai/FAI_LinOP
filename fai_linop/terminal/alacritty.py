"""Alacritty (F24, TRM-007, TRM-009).

v2.5 fetched themes from a moving branch with the wrong case (5 of 5 URLs were 404) and overwrote ``alacritty.toml``.
v4: the theme files come from alacritty-theme at one pinned commit (``fai_linop.terminal.SOURCES``), checked out
into FAI_LinOP's own folder, and ``alacritty.toml`` only gains / switches one ``general.import`` entry through tomlkit
(comments and order kept), with diff + backup. Nothing is downloaded outside the pinned checkout.
"""

from __future__ import annotations

from typing import Any

import tomlkit
from tomlkit.exceptions import TOMLKitError

from fai_linop.core.module import Context, Question
from fai_linop.core.profile import ALACRITTY_THEME_HINTS, ALACRITTY_THEMES
from fai_linop.dotfiles.diff import SAME, FileChange, read_bytes
from fai_linop.require.resolver import home_of
from fai_linop.terminal import StepPlan, EmulatorModule, file_action, has_files, load_sources, plan_clone
from fai_linop.terminal.kitty import THEMES_DIR

THEMES = ALACRITTY_THEMES


def with_import(text: str, theme_file: str, owned_dir: str) -> str:
    """``text`` with ``general.import`` holding ``theme_file`` once; FAI_LinOP's earlier theme imports (paths under
    ``owned_dir``) are replaced, the user's own imports stay."""
    doc = tomlkit.parse(text)
    general = doc.get("general")
    if general is None:
        general = tomlkit.table()
        doc["general"] = general
    imports = general.get("import")
    if imports is None:
        imports = tomlkit.array()
        general["import"] = imports
    for i in reversed(range(len(imports))):
        value = str(imports[i])
        if value.startswith(owned_dir) and value != theme_file:
            del imports[i]
    if theme_file not in [str(i) for i in imports]:
        imports.append(theme_file)
    return tomlkit.dumps(doc)


class AlacrittyModule(EmulatorModule):
    id = "terminal.alacritty"
    title = "Alacritty"
    choice_hint = "fastest, minimal, themes"
    emulator = "alacritty"
    features = ("TRM-007", "TRM-009")
    order = 320
    packages = ("alacritty",)
    command = "alacritty"

    @property
    def profile_section(self) -> str:
        return "terminal"

    def questions(self, ctx: Context) -> list[Question]:
        return [Question("alacritty_theme", "Which Alacritty theme?", kind="choice",
                         default=ctx.profile.setting("terminal", "alacritty_theme"), choices=THEMES,
                         hints=ALACRITTY_THEME_HINTS)]

    def steps(self, ctx: Context, answers: dict[str, Any], out: StepPlan) -> None:
        theme = str(answers.get("alacritty_theme") or "none")
        if theme == "none":
            out.notes.append("no Alacritty theme chosen: alacritty.toml is not touched")
            return
        home = home_of()
        source = load_sources().get("alacritty-theme")
        rel = source.themes.get(theme) if source else None
        if source is None or not source.is_pinned or not rel:
            out.notes.append(f"Alacritty theme {theme}: no pinned source — not applied, nothing downloaded")
            return
        dest = home / THEMES_DIR / "alacritty-theme"
        action, note = plan_clone(source, dest, has_files)
        out.add(action, note)
        if action is None and not has_files(dest):
            return
        conf = home / ".config" / "alacritty" / "alacritty.toml"
        old = read_bytes(conf)
        try:
            new = with_import((old or b"").decode("utf-8"), str(dest / rel), str(dest)).encode("utf-8")
        except (TOMLKitError, UnicodeDecodeError) as exc:
            out.notes.append(f"{conf} is not valid TOML ({exc}): not changed")
            return
        change = FileChange("alacritty.toml", conf, new, old, "live:~/.config/alacritty/alacritty.toml",
                            "terminal.alacritty (general.import)")
        if change.status != SAME:
            out.add(file_action(change, f"~/.config/alacritty/alacritty.toml: import theme {theme} "
                                        "(general.import; the rest of the file is kept)"))
