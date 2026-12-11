"""``display.monitors`` — best mode per monitor, the owner's layout, verify + fall back, rollback (D13).

DSP-002 maximum mode (resolution first, profile ``display.tie_break``) · DSP-003 verify + fall back ·
DSP-004 GNOME through Mutter · DSP-005 Hyprland live + generated block · DSP-006 layout in the profile (identities
recorded on the first run) · DSP-007 KDE Plasma through kscreen-doctor · DSP-008 other X11 sessions through xrandr
(no persistence on X11, said in the plan) · DSP-009 rollback re-applies the journaled previous layout.

Plan (read-only): the back-end's current state + the EDID identities (M2) + the profile layout -> one line per
monitor that changes, the recovery instructions, and — on the first run — the identities that will be recorded.
Apply: the previous layout is journaled first (Mutter: ~/.config/monitors.xml is backed up too), then
``select.apply_with_fallback`` (temporary -> read back -> fall back -> persistent).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from fai_linop.core.errors import BackupError, PlanError
from fai_linop.core.module import Action, Check, Context, Module, ModuleResult, Plan, Problem, Question
from fai_linop.core.profile import TIE_BREAK_HINTS
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED
from fai_linop.display import Backend, DisplayError, DisplayState, backends, select_backend
from fai_linop.display import hyprland as hypr
from fai_linop.display.select import (
    TIE_BREAKS,
    Choice,
    Outcome,
    apply_with_fallback,
    entry_identity,
    identity_text,
    is_active,
    layout_problems,
    restore_targets,
    select,
    snapshot,
)
from fai_linop.dotfiles.diff import SAME, FileChange, read_bytes
from fai_linop.dotfiles.substitute import MONITOR_BEGIN, MONITOR_END, Inputs, check, render_hyprland
from fai_linop.fonts.manager import StepOutcome, apply_actions, rollback_files, write_file
from fai_linop.require.resolver import home_of

MONITORS_XML = ".config/monitors.xml"  # Mutter's own file (relative to $HOME); written by Mutter, never by us
HYPRLAND_CONF = ".config/hypr/hyprland.conf"


@dataclass
class RecordAction(Action):
    """Add monitor identities to the profile ``[[display.monitors]]`` (first run, DSP-006)."""

    entries: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class DisplayAction(Action):
    """Apply the selection through the back-end (temporary -> verify -> fall back -> keep)."""

    backend: Any = None
    choices: list[Choice] = field(default_factory=list)
    outcome: Outcome | None = None


@dataclass
class BlockAction(Action):
    """Hyprland: rewrite only the generated monitor block of the live hyprland.conf (D18 #2)."""

    display: DisplayAction | None = None
    tie_break: str = "resolution"
    planned: FileChange | None = None


def system_monitors(ctx: Context) -> tuple[Any, ...]:
    return tuple(getattr(ctx.facts.get("system"), "monitors", ()) or ())


def without_block(data: bytes) -> bytes:
    """``data`` without the generated block (markers included): what the D18 #2 check compares against."""
    out, inside = [], False
    for line in data.splitlines(keepends=True):
        text = line.rstrip(b"\r\n")
        if text == MONITOR_BEGIN.encode():
            inside = True
        if not inside:
            out.append(line)
        if text == MONITOR_END.encode():
            inside = False
    return b"".join(out)


def block_change(targets: Sequence[Any], state: DisplayState | None, tie_break: str) -> FileChange | None:
    """The live hyprland.conf with its generated block replaced; None when the file has no FAI_LinOP block (then
    it was not deployed by FAI_LinOP and is not touched)."""
    target = home_of() / HYPRLAND_CONF
    old = read_bytes(target)
    if old is None or MONITOR_BEGIN.encode() not in old:
        return None
    lines = hypr.block_lines(targets, state, tie_break)
    new = render_hyprland(old, Inputs(user="", home=home_of(), monitor_block=lines))
    problems = check("hyprland", without_block(old), new)
    if problems:
        raise PlanError(f"hyprland.conf: regenerating the monitor block would change more than D18 #2: {problems[0]}")
    return FileChange("hyprland", target, new, old, f"live:~/{HYPRLAND_CONF}", "generated monitor block (D18 #2)")


class MonitorsModule(Module):
    id = "display.monitors"
    title = "Monitors"
    ask = "Set up your monitors"
    summary = "the best mode for each monitor, your layout from the profile"
    features = ("DSP-002", "DSP-003", "DSP-004", "DSP-005", "DSP-006", "DSP-007", "DSP-008", "DSP-009")
    reversible = True
    order = 520  # after the desktops: the Hyprland module deploys hyprland.conf with the block markers first
    menu = "desktop"

    def __init__(self, candidates: Sequence[Backend] | None = None) -> None:
        self._candidates = list(candidates) if candidates is not None else None

    @property
    def profile_section(self) -> str:
        return "display"

    def backends(self) -> list[Backend]:
        return self._candidates if self._candidates is not None else backends()

    def backend(self, ctx: Context) -> Backend | None:
        return select_backend(ctx.facts, self.backends())

    # ------------------------------------------------------------ lifecycle
    def detect(self, ctx: Context) -> dict[str, Any]:
        backend = self.backend(ctx)
        monitors = system_monitors(ctx)
        return {"backend": backend.name if backend else "", "monitors": [m.identity_text for m in monitors]}

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        backend = self.backend(ctx)
        if backend is None:
            session = getattr(ctx.facts.get("system"), "session", None)
            desktop = getattr(session, "desktop", "") or "none"
            return [Problem(f"no display back-end for this session (desktop: {desktop}): supported are GNOME with a "
                            "D-Bus session (Mutter), Hyprland (hyprctl), KDE Plasma with a D-Bus session "
                            "(kscreen-doctor) and other local X11 sessions (xrandr); set the monitors in this "
                            "desktop's own display settings")]
        reason = backend.available(ctx.runner)
        if reason:
            return [Problem(f"{backend.title}: {reason}")]
        if not any(getattr(m, "identity", None) for m in system_monitors(ctx)):
            return [Problem("no monitor with a readable EDID identity was detected: modes and layout are left as "
                            "they are (D13 never matches by connector name)", blocking=False)]
        return []

    def questions(self, ctx: Context) -> list[Question]:
        return [Question("tie_break", "Which comes first?", kind="choice",
                         default=ctx.profile.setting("display", "tie_break"), choices=TIE_BREAKS,
                         hints=TIE_BREAK_HINTS,
                         detail="when the highest resolution and refresh rate cannot be used together")]

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        backend = self.backend(ctx)
        if backend is None:
            raise PlanError("no display back-end for this session")
        tie_break = answers.get("tie_break") or ctx.profile.setting("display", "tie_break")
        try:
            state = backend.read(ctx.runner)
        except DisplayError as exc:
            raise PlanError(str(exc)) from None
        sel = select(state, system_monitors(ctx), ctx.profile.setting("display", "monitors"), tie_break)
        plan = Plan(self.id, notes=[f"back-end: {backend.title}; mode = maximum the compositor offers, "
                                    f"{tie_break} first (D13)", *sel.notes])
        if sel.new_entries:
            count = len(sel.new_entries)
            plan.actions.append(RecordAction(
                id="profile:monitors", kind="profile",
                description=f"Record {count} monitor identit{'y' if count == 1 else 'ies'} and their current layout "
                            "in the profile [display.monitors] (no connector, no mode)",
                details=[f"{e['name']}: {identity_text(entry_identity(e))} at {e['x']},{e['y']} scale {e['scale']:g}"
                         + (" primary" if e["primary"] else "") for e in sel.new_entries],
                entries=sel.new_entries))
        changing = sel.changing
        display: DisplayAction | None = None
        if changing:
            display = DisplayAction(
                id="display:apply", kind="display",
                description=f"Set {len(changing)} monitor(s) through {backend.title}: "
                            + "; ".join(f"{c.label} {', '.join(c.changes())}" for c in changing),
                details=[f"{c.label}: best modes {', '.join(m.text for m in c.ranked[:4])}" for c in sel.choices
                         if not c.fixed],
                backend=backend, choices=sel.choices)
            plan.actions.append(display)
            plan.notes += [f"recovery: {line}" for line in backend.recovery]
        else:
            plan.notes.append("every monitor already runs its best mode and the profile layout")
        if backend.name == "hyprland":
            change = block_change(sel.targets(), state, tie_break)
            if change is None:
                plan.notes.append(f"~/{HYPRLAND_CONF} has no FAI_LinOP monitor block (not deployed by FAI_LinOP): "
                                  "the layout is applied for this session only — enable desktop.hyprland to deploy it")
            elif change.status != SAME:
                plan.actions.append(BlockAction(
                    id="file:hyprland-monitors", kind="hypr-block",
                    description="Write the verified modes into the generated monitor block of ~/.config/hypr/"
                                "hyprland.conf (every other line unchanged, D18 #2)",
                    details=[change.summary], diff=change.diff, display=display, tie_break=tie_break,
                    planned=change))
        return plan

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        return apply_actions(ctx, self.id, plan.actions, {
            "profile": self._record, "display": self._display, "hypr-block": self._block})

    def _record(self, ctx: Context, module_id: str, action: Action) -> StepOutcome:
        assert isinstance(action, RecordAction)
        layout = list(ctx.profile.setting("display", "monitors"))
        known = {entry_identity(e) for e in layout}
        added = [e for e in action.entries if entry_identity(e) not in known]
        if added:
            ctx.profile.set("display", "monitors", layout + added)
            ctx.profile.save(dry_run=ctx.dry_run)
        ctx.journal.record(module_id, "profile:monitors", COMPLETED, kind="profile", phase="apply",
                           added=[identity_text(entry_identity(e)) for e in added], dry_run=ctx.dry_run or None)
        return StepOutcome(True)

    def _display(self, ctx: Context, module_id: str, action: Action) -> StepOutcome:
        assert isinstance(action, DisplayAction)
        backend: Backend = action.backend
        try:
            before = backend.read(ctx.runner)
        except DisplayError as exc:
            return StepOutcome(False, str(exc))
        backup = self._backup_monitors_xml(ctx) if backend.name == "mutter" else None
        ctx.journal.record(module_id, "display:previous", COMPLETED, kind="display", phase="apply",
                           backend=backend.name, previous=snapshot(before, system_monitors(ctx)),
                           monitors_xml=backup, dry_run=ctx.dry_run or None)
        try:
            outcome = apply_with_fallback(backend, ctx.runner, action.choices, dry_run=ctx.dry_run)
        except DisplayError as exc:
            return StepOutcome(False, str(exc))
        action.outcome = outcome
        for message in outcome.messages:
            (ctx.log.info if outcome.ok else ctx.log.warning)(f"{self.title}: {message}")
        ctx.journal.record(module_id, "display:result", COMPLETED if outcome.ok else FAILED, kind="display",
                           phase="apply", backend=backend.name, attempts=outcome.attempts,
                           modes={c.connector: c.mode.text if c.mode else "off" for c in action.choices},
                           persisted=outcome.persisted or None, messages=outcome.messages or None,
                           dry_run=ctx.dry_run or None)
        return StepOutcome(outcome.ok, "; ".join(outcome.messages[:3]) if not outcome.ok else "")

    def _backup_monitors_xml(self, ctx: Context) -> str | None:
        path = home_of() / MONITORS_XML
        if not path.is_file():
            return None
        try:
            record = ctx.backup.backup(path)
        except BackupError as exc:
            ctx.log.warning(f"{self.title}: ~/{MONITORS_XML} not backed up: {exc}")
            return None
        return record.copy

    def _block(self, ctx: Context, module_id: str, action: Action) -> StepOutcome:
        assert isinstance(action, BlockAction) and action.planned is not None
        change = action.planned
        display = action.display
        if display is not None:
            if display.outcome is None or not display.outcome.ok:
                return StepOutcome(False, "the live configuration did not verify: hyprland.conf not changed")
            targets = [c.target() for c in display.choices]
            final = block_change(targets, display.outcome.state, action.tie_break)
            if final is None:
                return StepOutcome(False, f"~/{HYPRLAND_CONF} lost its monitor block since the plan: not changed")
            if final.new != change.new:  # a fallback changed a mode: show the real diff before writing (D10)
                ctx.log.info(final.diff.rstrip("\n"))
                change = final
        return write_file(ctx, module_id, change)

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        checks: list[Check] = []
        for action in plan.actions:
            if isinstance(action, DisplayAction) and action.outcome is not None:
                try:
                    state = action.backend.read(ctx.runner)
                except DisplayError as exc:
                    checks.append(Check("display:read", False, str(exc)))
                    continue
                targets = [c.target() for c in action.choices]
                for t in targets:
                    checks.append(Check(f"mode:{t.connector}", is_active(state, t),
                                        t.mode.text if t.mode else "disabled"))
                problems = layout_problems(state, targets)
                checks.append(Check("layout", not problems, "; ".join(problems)))
                if action.backend.persists_itself:
                    checks.append(Check("persistent", action.outcome.persisted, f"{action.backend.title} keeps it"))
            elif isinstance(action, BlockAction) and action.planned is not None:
                text = read_bytes(action.planned.target) or b""
                checks.append(Check("file:hyprland-monitors", MONITOR_BEGIN.encode() in text,
                                    str(action.planned.target)))
            elif isinstance(action, RecordAction):
                known = {entry_identity(e) for e in ctx.profile.setting("display", "monitors")}
                checks.append(Check("profile:monitors", all(entry_identity(e) in known for e in action.entries)))
        return checks

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        """Re-apply the journaled previous layout (DSP-009); restore hyprland.conf from its backup; when Mutter is
        not reachable, put monitors.xml back (effective at the next login). Never claims more than it did."""
        result = rollback_files(ctx, self.id, entries)
        previous = next((e for e in reversed(entries) if e.get("module") == self.id and
                         e.get("action") == "display:previous" and e.get("status") == COMPLETED and
                         not e.get("dry_run")), None)
        if previous is None:
            if not result.done and not result.failed:
                result.status = SKIPPED
                result.messages.append(f"{self.id}: no applied monitor layout recorded — nothing to roll back")
            return result
        backend = next((b for b in self.backends() if b.name == previous.get("backend")), None)
        message = ""
        if backend is None:
            message = f"back-end {previous.get('backend')!r} is unknown"
        else:
            message = self._reapply(ctx, backend, previous.get("previous") or [], result)
        if message:
            result.messages.append(f"previous layout not re-applied: {message}")
            copy = previous.get("monitors_xml")
            record = ctx.backup.get(home_of() / MONITORS_XML) if copy else None
            if record is not None:
                ctx.backup.restore(record)
                result.done.append("restore:monitors.xml")
                result.messages.append("~/.config/monitors.xml restored: the previous layout returns at the next login")
            else:
                result.failed.append("display:previous")
        result.messages.append("profile [display.monitors] entries recorded by this module stay (your layout)")
        if result.failed:
            result.status = FAILED if not result.done else "partial"
        elif result.done:
            result.status = COMPLETED
        return result

    def _reapply(self, ctx: Context, backend: Backend, previous: list[dict[str, Any]], result: ModuleResult) -> str:
        try:
            state = backend.read(ctx.runner)
        except DisplayError as exc:
            return str(exc)
        targets, problems = restore_targets(previous, state, system_monitors(ctx))
        result.messages += problems
        err = backend.apply(ctx.runner, state, targets, persistent=False)
        if err:
            return err
        if not ctx.dry_run:
            after = backend.read(ctx.runner)
            inactive = [t.connector for t in targets if not is_active(after, t)]
            if inactive:
                return f"{', '.join(inactive)} did not come back to the previous mode"
            if backend.persists_itself:
                err = backend.apply(ctx.runner, after, targets, persistent=True)
                if err:
                    return err
        ctx.journal.record(self.id, "display:rollback", COMPLETED, kind="display", phase="rollback",
                           backend=backend.name, dry_run=ctx.dry_run or None)
        result.done.append("display:previous")
        return ""
