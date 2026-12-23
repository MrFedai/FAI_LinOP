"""Starship prompt + presets (F25, TRM-019; install part of TRM-017 / TRM-018).

Starship comes from the distribution only: Arch package; Fedora only from the COPR ``atim/starship``, which is a
third-party repository and is enabled ONLY when the user answers yes to that question (never by itself, SYS-041);
Debian / Ubuntu have no package -> reported, never ``curl | sh`` (rule 2).

The preset (``starship preset <name>``, bundled in the binary, no download) goes to ``~/.config/starship.toml``.
A starship.toml the user edited is kept (v2.5 overwrote it): FAI_LinOP replaces only a file whose hash matches the
one it wrote last (``<state>/starship-preset.sha256``). Overwrites show their diff and keep a verified backup (D10).
When Starship is installed by this same run, the preset is generated right after the install (new file only).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fai_linop.core.module import Action, Check, Context, Plan, Question
from fai_linop.core.profile import STARSHIP_PRESET_HINTS, STARSHIP_PRESETS
from fai_linop.core.runner import failure_reason
from fai_linop.dotfiles.diff import SAME, UPDATE, FileChange, read_bytes
from fai_linop.fonts.manager import (StepOutcome, apply_actions, distribution, package_manager, starship_font_dotfiles,
                                     write_file)
from fai_linop.require.resolver import home_of
from fai_linop.terminal import StepPlan, TerminalModule, chsh_handler, clone_handler

PRESETS = STARSHIP_PRESETS
COPR = "copr:atim/starship"
TARGET = ".config/starship.toml"
STATE = "starship-preset.sha256"


@dataclass
class PresetAction(Action):
    preset: str = ""
    change: FileChange | None = None  # None = generated at apply time (Starship installed by this run)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class StarshipModule(TerminalModule):
    id = "terminal.starship"
    title = "Starship prompt"
    ask = "Use the Starship prompt"
    summary = "colourful prompt for Fish / Bash, in a style you pick"
    features = ("TRM-019",)
    order = 435  # after the shell pick: asked only when Fish or Bash was chosen
    packages = ("starship",)
    command = "starship"

    @property
    def profile_section(self) -> str:
        return "shell"

    def skip_reason(self, ctx: Context) -> str:
        picked = ctx.facts.get("choice:shell")
        if picked is None or picked in ("terminal.fish", "terminal.bash"):
            return ""
        return "for Fish / Bash only (Zsh uses its own theme)" if picked else "no shell chosen"

    def questions(self, ctx: Context) -> list[Question]:
        p = ctx.profile
        qs = [Question("starship_preset", "Which prompt style?", kind="choice",
                       default=p.setting("shell", "starship_preset"), choices=PRESETS, hints=STARSHIP_PRESET_HINTS,
                       detail="a Starship preset, written to ~/.config/starship.toml")]
        dist = distribution(ctx)
        if dist is not None and dist.family == "fedora" and ctx.runner.which("starship") is None:
            qs.append(Question("starship_copr", "Enable the Starship repository?",
                               default=p.setting("shell", "starship_copr"),
                               detail="Fedora has Starship only in the third-party COPR atim/starship"))
        return qs

    def approved_repos(self, ctx: Context, answers: dict[str, Any]) -> tuple[str, ...]:
        return (COPR,) if answers.get("starship_copr") else ()

    def package_ids(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        return [] if ctx.runner.which("starship") else ["starship"]

    def font_dotfiles(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        """A preset with icons needs a Nerd Font (K-2) — only when Starship is here or this run installs it (no
        preset is written otherwise, so no font is installed for it)."""
        if ctx.runner.which("starship") is None:
            found = package_manager(ctx).resolve(["starship"])[0]
            if found.method in ("unavailable", "unknown") or (found.method == "copr" and not answers.get("starship_copr")):
                return []
        return starship_font_dotfiles(answers.get("starship_preset"))

    def steps(self, ctx: Context, answers: dict[str, Any], out: StepPlan) -> None:
        preset = str(answers.get("starship_preset") or "none")
        if preset == "none":
            out.notes.append("no Starship preset chosen: ~/.config/starship.toml is not touched")
            return
        target = home_of() / TARGET
        old = read_bytes(target)
        if old is not None and not self._owned(ctx, old):
            out.notes.append("~/.config/starship.toml was edited outside FAI_LinOP: kept (preset not applied)")
            return
        if ctx.runner.which("starship") is None:
            # the same install step may carry only this module's fonts: it must install starship itself
            installing = any(a.kind == "package" and any("starship" in str(part) for part in a.argv)
                             for a in out.actions)
            if not installing:
                out.notes.append(f"preset {preset} not written: starship is not installed and cannot be installed here")
            elif old is not None:
                out.notes.append(f"preset {preset}: written on the next run, once starship is installed")
            else:
                out.add(PresetAction("preset", f"Write Starship preset {preset} to ~/{TARGET} (new file, after the "
                                     "install)", kind="starship-preset", preset=preset))
            return
        res = ctx.runner.run(["starship", "preset", preset], mutating=False)
        if not res.ok or not res.stdout:
            out.notes.append(f"`starship preset {preset}` failed ({failure_reason(res)}): preset not written")
            return
        change = FileChange("starship.toml", target, res.stdout.encode("utf-8"), old, f"live:~/{TARGET}",
                            f"starship preset {preset}")
        if change.status != SAME:
            out.add(PresetAction("preset", f"Write Starship preset {preset} to ~/{TARGET}", kind="starship-preset",
                                 details=[change.summary], diff=change.diff if change.status == UPDATE else None,
                                 preset=preset, change=change))

    def _owned(self, ctx: Context, data: bytes) -> bool:
        try:
            last = (ctx.paths.state_dir / STATE).read_text(encoding="utf-8").strip()
        except OSError:
            return False
        return last == _sha(data)

    # ------------------------------------------------------------------ apply
    def apply(self, ctx: Context, plan: Plan):
        handlers = {"git": clone_handler, "chsh": chsh_handler, "starship-preset": self._write_preset}
        result = apply_actions(ctx, self.id, plan.actions, handlers)
        if any(a.kind == "package" for a in plan.actions if a.id in result.done):
            result.messages.append("package installs are not rolled back automatically (D6)")
        return result

    def _write_preset(self, ctx: Context, module_id: str, action: Action) -> StepOutcome:
        assert isinstance(action, PresetAction)
        change = action.change
        if change is None:
            if ctx.dry_run:
                return StepOutcome(True, "dry run: the preset would be generated after the install")
            res = ctx.runner.run(["starship", "preset", action.preset], mutating=False)
            if not res.ok or not res.stdout:
                return StepOutcome(False, f"starship preset {action.preset} failed ({failure_reason(res)})")
            target = home_of() / TARGET
            if target.exists():
                return StepOutcome(False, f"{target} appeared meanwhile: not overwritten, run again")
            change = FileChange("starship.toml", target, res.stdout.encode("utf-8"), None, f"live:~/{TARGET}",
                                f"starship preset {action.preset}")
        outcome = write_file(ctx, module_id, change)
        if outcome.ok and not ctx.dry_run:
            state = ctx.paths.state_dir / STATE
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_text(_sha(change.new) + "\n", encoding="utf-8")
        return outcome

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        checks = super().verify(ctx, plan)
        if ctx.dry_run:
            return checks
        for action in plan.actions:
            if isinstance(action, PresetAction):
                data = read_bytes(home_of() / TARGET)
                checks.append(Check("starship-preset", data is not None and self._owned(ctx, data),
                                    str(home_of() / TARGET)))
        return checks

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]):
        result = super().rollback(ctx, entries)
        if any(d.startswith("restore:starship") for d in result.done) and not ctx.dry_run:
            Path(ctx.paths.state_dir / STATE).unlink(missing_ok=True)
        return result
