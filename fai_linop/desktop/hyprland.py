"""Hyprland adapter — optional desktop, FAI_LinOP's own configs/hypr files only (D12, D24; DSK-003…DSK-023, DSP-010).

Installs the Hyprland packages through the mapping table (official repositories, never the AUR for them, N-03) and
deploys hyprland.conf, hypridle.conf, hyprlock.conf (+ linop-colors.conf without Ax-Shell) through the dotfile
manager: diff shown, verified backup + journal before any overwrite, only the D18 substitutions —

  #2 the monitor block between the FAI_LinOP markers (``display/hyprland.py``: an existing block is kept as it is,
     the display module owns its content; a first deploy writes the identity-matched profile layout with Hyprland's
     ``highres`` / ``highrr`` keyword, nothing hard-coded),
  #3 hyprlock's colour ``source`` -> ``~/.config/hypr/linop-colors.conf`` when Ax-Shell is absent.

Owner decision Q1: hyprland.conf's Ax-Shell ``source`` line, the Arch polkit-agent path and
``workspace=2, monitor:HDMI-A-2`` stay BYTE-IDENTICAL; their effect on this machine is reported (D18 unchanged).
The per-distro polkit path and the ``$web`` command are D35 requirements (requirements.toml): reported, never edited.

Dark / light mode (DSK-031, ``theme.hyprland_dark_plan``): the ArCoN adw-gtk3 theme through the mapping table when
the distro packages it (else GTK's built-in Adwaita, reported — D35), then ``color-scheme`` and ``gtk-theme`` of
``org.gnome.desktop.interface`` through gsettings, each read first and set only when it differs (idempotent),
previous value journaled (rollback restores it). Qt follows GTK only with ``QT_QPA_PLATFORMTHEME=gtk3`` in the user's
own Hyprland config — an instruction, hyprland.conf stays untouched (D8); no Kvantum / qt5ct / theme installer.
Those gsettings keys are GNOME's own too: inside a GNOME session they belong to desktop.gnome (gno.conf), so this
module leaves them alone there and says so.
"""

from __future__ import annotations

import re
from getpass import getuser
from pathlib import Path
from typing import Any

from fai_linop.core.errors import LinopError
from fai_linop.core.module import Action, Check, Context, ModuleResult, Plan, Problem, Question
from fai_linop.core.profile import THEME_MODE_HINTS
from fai_linop.desktop import theme
from fai_linop.desktop.base import DesktopModule, running_desktop
from fai_linop.desktop.shortcuts import rollback_settings, setting_handler, verify_settings
from fai_linop.display.hyprland import offline_block
from fai_linop.dotfiles import deploy as dot_deploy
from fai_linop.dotfiles.diff import SAME, read_bytes
from fai_linop.dotfiles.substitute import MONITOR_BEGIN, MONITOR_END, Inputs, Wallpaper
from fai_linop.fonts.manager import apply_actions, file_action, package_manager, rollback_files, verify_files
from fai_linop.require.resolver import home_of

PACKAGES = ("hyprland", "hyprlock", "hypridle", "xdg-desktop-portal-hyprland", "waybar", "wofi", "kitty", "nautilus",
            "network-manager-applet", "polkit-gnome", "brightnessctl")
DOTFILES = ("configs/hypr/hyprland.conf", "configs/hypr/hyprlock.conf", "configs/hypr/hypridle.conf")
AXSHELL_LINE = "source = ~/.config/Ax-Shell/config/hypr/ax-shell.conf"
POLKIT_LINE = re.compile(r"^exec-once\s*=\s*(/\S*polkit\S*)\s*$")
WORKSPACE_LINE = re.compile(r"^workspace\s*=\s*\d+\s*,\s*monitor:(?P<connector>[^\s,]+)")


def existing_block(path: Path) -> tuple[str, ...] | None:
    """The lines inside the generated monitor block of the live file (None without a block)."""
    data = read_bytes(path)
    if data is None:
        return None
    lines = data.decode("utf-8", "surrogateescape").splitlines()
    if MONITOR_BEGIN not in lines or MONITOR_END not in lines:
        return None
    start = lines.index(MONITOR_BEGIN)
    end = lines.index(MONITOR_END, start)
    return tuple(lines[start + 1:end])


def q1_report(source: str, home: Path, root: Path, connectors: set[str]) -> list[str]:
    """Owner decision Q1: the three lines stay byte-identical; say what each does on THIS machine."""
    notes: list[str] = []
    for number, line in enumerate(source.splitlines(), 1):
        text = line.strip()
        if text == AXSHELL_LINE:
            present = (home / ".config/Ax-Shell/config/hypr/ax-shell.conf").is_file()
            notes.append(f"hyprland.conf:{number} `{text}` stays byte-identical (owner Q1): "
                         + ("Ax-Shell is installed" if present else "Ax-Shell is not installed, so Hyprland reports "
                            "a missing source file (its installer is deferred to v3.1, D24)"))
        elif (m := POLKIT_LINE.match(text)) is not None:
            present = (root / m.group(1).lstrip("/")).exists()
            notes.append(f"hyprland.conf:{number} polkit agent `{m.group(1)}` stays byte-identical (owner Q1): "
                         + ("present here" if present else "not at this path on this system — that autostart line "
                            "fails and no polkit agent is started (D35 report, D18 unchanged)"))
        elif (m := WORKSPACE_LINE.match(text)) is not None:
            conn = m.group("connector")
            notes.append(f"hyprland.conf:{number} `{text}` binds a workspace by connector name and stays "
                         f"byte-identical (owner Q1, DSP-010): "
                         + (f"{conn} is connected here" if conn in connectors else
                            f"no {conn} is connected, Hyprland ignores the rule"))
    return notes


def plan_dark(ctx: Context, mode: str) -> tuple[list[Action], list[str]]:
    """(actions, notes) of the Hyprland dark / light mode: adw-gtk3 package when packaged, then the gsettings steps
    of ``theme.hyprland_dark_plan`` (only those that differ). Nothing inside a GNOME session (see the docstring)."""
    if mode == "keep":
        return [], []
    if running_desktop(ctx) == "gnome":
        return [], [f"GTK {mode} mode for Hyprland: not set from a GNOME session — the org.gnome.desktop.interface "
                    "keys are GNOME's own (desktop.gnome, gno.conf) and Hyprland reads the same keys; run "
                    "desktop.hyprland inside Hyprland to change them there"]
    try:
        adw, packages, notes = theme.adw_status(ctx, package_manager(ctx))
    except LinopError as exc:
        adw, packages, notes = False, [], [f"adw-gtk3 theme: {exc} — GTK's built-in Adwaita is used"]
    steps, more = theme.hyprland_dark_plan(ctx, mode, adw_available=adw)
    return [*packages, *steps], [*notes, *more]


class HyprlandModule(DesktopModule):
    id = "desktop.hyprland"
    title = "Hyprland"
    ask = "Set up Hyprland"
    summary = "your Hyprland config files and colour mode"
    features = (
        "DSK-003", "DSK-004", "DSK-006", "DSK-007", "DSK-008", "DSK-009", "DSK-010", "DSK-011", "DSK-012", "DSK-013",
        "DSK-014", "DSK-015", "DSK-016", "DSK-017", "DSK-018", "DSK-019", "DSK-020", "DSK-021", "DSK-022", "DSK-023",
        "DSK-031", "DSP-010",
    )
    reversible = True  # files restored from their backups; packages are not rolled back (D6)
    order = 510
    dotfiles = DOTFILES

    def detect(self, ctx: Context) -> dict[str, Any]:
        return {"hyprctl": ctx.runner.which("hyprctl") is not None}

    def questions(self, ctx: Context) -> list[Question]:
        return [Question("theme", "Which colour mode?", kind="choice", default=ctx.profile.setting("theme", "mode"),
                         choices=theme.MODES, hints=THEME_MODE_HINTS,
                         detail="for GTK / libadwaita apps under Hyprland; keep leaves it as it is")]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        problems = super().validate(ctx, answers)
        if problems:
            return problems
        pm = package_manager(ctx)
        hypr = pm.resolve(["hyprland"])[0]
        if hypr.method in ("unavailable", "unknown") and ctx.runner.which("Hyprland") is None:
            problems.append(Problem(f"Hyprland is not packaged for {pm.column}: {hypr.reason or 'no mapping'} "
                                    "(optional desktop, D12)"))
        return problems

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        self.report(plan, self.requirements(ctx))
        pkg = package_manager(ctx).plan_install(PACKAGES, module_id=self.id)
        plan.actions += pkg.actions
        plan.notes += pkg.notes
        plan.notes.append("dolphin (v2.5 package list) is not installed: the config launches nautilus and dolphin has "
                          "no mapping in data/packages.toml")

        home = home_of()
        monitors = tuple(getattr(ctx.facts.get("system"), "monitors", ()) or ())
        live_conf = home / ".config/hypr/hyprland.conf"
        block = existing_block(live_conf)
        if block is None:
            block = offline_block(ctx.profile.setting("display", "monitors"), monitors,
                                  ctx.profile.setting("display", "tie_break"))
        else:
            plan.notes.append("hyprland.conf monitor block: kept as it is (display.monitors owns its content)")
        axshell = dot_deploy.axshell_installed(home)
        inputs = Inputs(user=getuser(), home=home, wallpaper=Wallpaper(), monitor_block=block, axshell=axshell)
        names = ["hyprland", "hypridle", "hyprlock"] + ([] if axshell else ["linop-colors"])
        deploy = dot_deploy.plan_deploy(names, inputs, home=home)
        for change in deploy.changes:
            if change.status != SAME:
                plan.actions.append(file_action(change, f"Deploy {change.name} to ~/{change.target.relative_to(home)}"))
        source = (dot_deploy.REPO_ROOT / "configs/hypr/hyprland.conf").read_text(encoding="utf-8")
        plan.notes += q1_report(source, home, self.root, {getattr(m, "connector", "") for m in monitors})
        dark, notes = plan_dark(ctx, theme.theme_mode(answers, ctx))
        plan.actions += dark
        plan.notes += notes
        return plan

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        result = apply_actions(ctx, self.id, plan.actions, {"setting": setting_handler})
        if any(a.kind == "package" for a in plan.actions if a.id in result.done):
            result.messages.append("package installs are not rolled back automatically (D6)")
        return result

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        checks = verify_files(plan) + verify_settings(ctx, plan.actions)
        if any(a.kind == "package" for a in plan.actions):
            checks.append(Check("command:hyprctl", ctx.runner.which("hyprctl") is not None))
        return checks

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        result = rollback_files(ctx, self.id, entries)
        result = rollback_settings(ctx, self.id, entries, result)
        result.messages.append("package installs are not rolled back (D6)")
        return result
