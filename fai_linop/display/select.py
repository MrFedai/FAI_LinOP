"""Mode selection, layout and the apply → verify → fall back loop (D13, DSP-002, DSP-003, DSP-006, DSP-009).

D13 rules implemented here:
  * monitors are matched by EDID identity (vendor / product / serial from ``detect.monitor``); the connector is only
    the live link of that identity in this session and is never stored;
  * the mode is the MAXIMUM the compositor offers for the output: ``resolution`` first (pixels, then refresh) by
    default, ``refresh`` first when the profile says so (``display.tie_break``); interlaced modes only when nothing
    else exists. No refresh rate or resolution is written down anywhere: it always comes from the compositor;
  * after applying, every output is read back; an output whose mode did not become active (cable / port bandwidth)
    falls back to the NEXT mode of its ranking and the whole configuration is tried again, until it verifies or
    nothing is left — each fallback is reported;
  * the layout (position, scale, primary, transform, enabled) is the owner's setting from the profile; a monitor the
    profile does not know yet keeps its current place and is recorded into the profile (never guessed).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from fai_linop.core.runner import CommandRunner
from fai_linop.display import Backend, DisplayState, Identity, Output, OutputMode, Target

TIE_BREAKS = ("resolution", "refresh")
MAX_ATTEMPTS = 8  # apply rounds before giving up (each round lowers at least one output by one mode)


# ===================================================================== ranking (DSP-002)
def rank_modes(modes: Iterable[OutputMode], tie_break: str = "resolution") -> list[OutputMode]:
    """Best first. ``resolution``: pixels, width, refresh; ``refresh``: refresh, pixels, width. Duplicates (same
    size, refresh within 0.5 Hz) collapse to the first; interlaced modes only when there is nothing else."""
    if tie_break not in TIE_BREAKS:
        raise ValueError(f"display.tie_break {tie_break!r} (expected one of {', '.join(TIE_BREAKS)})")
    pool = list(modes)
    usable = [m for m in pool if not m.interlaced] or pool

    def key(m: OutputMode) -> tuple[float, ...]:
        if tie_break == "refresh":
            return (round(m.refresh, 2), m.pixels, m.width, m.preferred)
        return (m.pixels, m.width, round(m.refresh, 2), m.preferred)

    ranked: list[OutputMode] = []
    for mode in sorted(usable, key=key, reverse=True):
        if not any(mode.same(r) for r in ranked):
            ranked.append(mode)
    return ranked


def nearest_scale(scale: float, supported: Sequence[float]) -> float:
    """The supported scale closest to ``scale`` (Mutter rejects any other); ``scale`` itself when no list."""
    if not supported:
        return scale
    return min(supported, key=lambda s: (abs(s - scale), s))


# ===================================================================== one output's decision
@dataclass
class Choice:
    connector: str
    identity: Identity | None
    label: str
    ranked: list[OutputMode]
    current: OutputMode | None
    enabled: bool = True
    x: int = 0
    y: int = 0
    scale: float = 1.0
    transform: int = 0
    primary: bool = False
    fixed: bool = False  # no usable identity: kept exactly as it is (D13: never guessed)
    known: bool = False  # the profile already lists this identity
    index: int = 0
    was: Output | None = None
    fallbacks: list[str] = field(default_factory=list)

    @property
    def mode(self) -> OutputMode | None:
        if not self.enabled:
            return None
        if self.fixed or not self.ranked:
            return self.current
        return self.ranked[self.index]

    def can_advance(self) -> bool:
        return self.enabled and not self.fixed and self.index + 1 < len(self.ranked)

    def advance(self, reason: str) -> bool:
        if not self.can_advance():
            return False
        old = self.ranked[self.index]
        self.index += 1
        self.fallbacks.append(f"{self.label}: {old.text} {reason} — falling back to {self.ranked[self.index].text}")
        return True

    def target(self) -> Target:
        mode = self.mode
        scale = nearest_scale(self.scale, mode.scales) if mode is not None else self.scale
        return Target(self.connector, mode, self.x, self.y, scale, self.transform, self.primary and mode is not None)

    @property
    def bandwidth(self) -> float:
        mode = self.mode
        return mode.pixels * mode.refresh if mode is not None else 0.0

    def changes(self) -> list[str]:
        """What differs from the live state (empty = nothing to do for this output)."""
        was = self.was
        t = self.target()
        if was is None:
            return []
        out: list[str] = []
        if t.mode is None:
            return ["disable"] if was.enabled else []
        if not was.enabled:
            out.append("enable")
        if not t.mode.same(was.current):
            out.append(f"mode {was.current.text if was.current else '?'} → {t.mode.text}")
        if (t.x, t.y) != (was.x, was.y):
            out.append(f"position {was.x},{was.y} → {t.x},{t.y}")
        if abs(t.scale - was.scale) > 0.001:
            out.append(f"scale {was.scale:g} → {t.scale:g}")
        if t.transform != was.transform:
            out.append(f"transform {was.transform} → {t.transform}")
        if was.primary is not None and t.primary != was.primary:
            out.append("primary" if t.primary else "not primary")
        return out


def identity_text(ident: Identity) -> str:
    vendor, product, serial = ident
    return f"{vendor} {product:04x}" + (f" #{serial}" if serial else "")


def entry_identity(entry: Mapping[str, Any]) -> Identity:
    return (str(entry.get("vendor", "")), int(entry.get("product", 0) or 0), str(entry.get("serial", "")))


# ===================================================================== desired configuration (DSP-006)
@dataclass
class Selection:
    choices: list[Choice] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    new_entries: list[dict[str, Any]] = field(default_factory=list)  # identities to record into the profile

    @property
    def changing(self) -> list[Choice]:
        return [c for c in self.choices if c.changes()]

    def targets(self) -> list[Target]:
        return [c.target() for c in self.choices]


def select(state: DisplayState, monitors: Sequence[Any], layout: Sequence[Mapping[str, Any]],
           tie_break: str = "resolution") -> Selection:
    """Choices for every connected output. ``monitors`` = M2 ``detect.monitor.Monitor`` (connector + identity);
    ``layout`` = profile ``display.monitors``."""
    sel = Selection()
    by_connector = {m.connector: m for m in monitors}
    by_monitor_identity = {m.identity: m for m in monitors if getattr(m, "identity", None) is not None}
    by_identity = {entry_identity(e): e for e in layout}
    seen: set[Identity] = set()
    for out in state.outputs:
        ident: Identity | None
        if out.identity is not None:  # the back-end read the EDID itself (X11 names differ from the kernel's)
            mon, ident = by_monitor_identity.get(out.identity), out.identity
        else:
            mon = by_connector.get(out.connector)
            ident = getattr(mon, "identity", None) if mon is not None else None
        name = getattr(getattr(mon, "edid", None), "name", "") if mon is not None else ""
        if ident is not None and out.vendor and out.vendor.upper() != ident[0]:
            sel.notes.append(f"{out.connector}: the compositor reports vendor {out.vendor} but the EDID says "
                             f"{ident[0]} — identity not trusted, output left as it is")
            ident = None
        if ident is not None and ident in seen:
            sel.notes.append(f"{out.connector}: identity {identity_text(ident)} appears twice (no serial) — "
                             "the second one is left as it is")
            ident = None
        label = f"{name or (identity_text(ident) if ident else 'unknown monitor')} ({out.connector})"
        choice = Choice(out.connector, ident, label, rank_modes(out.modes, tie_break), out.current,
                        enabled=out.enabled, x=out.x, y=out.y, scale=out.scale, transform=out.transform,
                        primary=bool(out.primary), was=out)
        if ident is None:
            choice.fixed = True
            sel.notes.append(f"{label}: no usable EDID identity — mode and place left as they are (D13 never guesses)")
        else:
            seen.add(ident)
            entry = by_identity.get(ident)
            if entry is not None:
                choice.known = True
                choice.enabled = bool(entry.get("enabled", True))
                choice.x, choice.y = int(entry.get("x", 0)), int(entry.get("y", 0))
                choice.scale = float(entry.get("scale", 1.0))
                choice.transform = int(entry.get("transform", 0))
                choice.primary = bool(entry.get("primary", False))
            if not choice.ranked:
                choice.fixed = True
                sel.notes.append(f"{label}: the compositor lists no modes — left as it is")
        sel.choices.append(choice)
    for ident, entry in by_identity.items():
        if ident not in seen:
            sel.notes.append(f"{entry.get('name') or identity_text(ident)}: in the profile but not connected")
    _place_new(sel.choices)
    _one_primary(sel.choices)
    for c in sel.choices:
        target = c.target()
        if target.mode is not None and abs(target.scale - c.scale) > 0.001:
            sel.notes.append(f"{c.label}: scale {c.scale:g} is not offered with {target.mode.text}, "
                             f"{target.scale:g} is used")
        if c.identity is not None and not c.known:
            sel.new_entries.append(profile_entry(c, target))
    return sel


def logical_size(mode: OutputMode | None, scale: float, transform: int = 0) -> tuple[int, int]:
    if mode is None:
        return 0, 0
    w, h = round(mode.width / scale), round(mode.height / scale)
    return (h, w) if transform % 2 else (w, h)


def _place_new(choices: list[Choice]) -> None:
    """A monitor the profile does not know keeps its current place when its logical size stays the same; when the
    chosen mode changes the size it is put right of the others (a gap or overlap would be refused)."""
    for c in choices:
        if c.known or c.fixed or c.mode is None or c.was is None:
            continue
        if logical_size(c.mode, c.scale, c.transform) == logical_size(c.was.current, c.was.scale, c.was.transform):
            continue
        others = [o for o in choices if o is not c and o.mode is not None]
        c.x = max((o.x + logical_size(o.mode, o.scale, o.transform)[0] for o in others), default=0)
        c.y = 0


def _one_primary(choices: list[Choice]) -> None:
    enabled = [c for c in choices if c.mode is not None]
    primaries = [c for c in enabled if c.primary]
    keep = primaries[0] if primaries else (enabled[0] if enabled else None)
    for c in choices:
        c.primary = c is keep


def profile_entry(choice: Choice, target: Target) -> dict[str, Any]:
    """A ``[[display.monitors]]`` entry: identity + layout, never a connector or a mode (D13)."""
    assert choice.identity is not None
    vendor, product, serial = choice.identity
    return {"vendor": vendor, "product": product, "serial": serial, "name": choice.label.rsplit(" (", 1)[0],
            "x": target.x, "y": target.y, "scale": round(target.scale, 4), "primary": target.primary,
            "transform": target.transform, "enabled": target.mode is not None}


# ===================================================================== verify (DSP-003)
def is_active(state: DisplayState, target: Target) -> bool:
    out = state.output(target.connector)
    if target.mode is None:
        return out is None or not out.enabled
    return out is not None and out.enabled and target.mode.same(out.current)


def layout_problems(state: DisplayState, targets: Sequence[Target]) -> list[str]:
    problems: list[str] = []
    for t in targets:
        out = state.output(t.connector)
        if t.mode is None or out is None:
            continue
        if (out.x, out.y) != (t.x, t.y) or abs(out.scale - t.scale) > 0.01:
            problems.append(f"{t.connector}: at {out.x},{out.y} scale {out.scale:g}, expected {t.x},{t.y} "
                            f"scale {t.scale:g}")
    return problems


@dataclass
class Outcome:
    ok: bool
    state: DisplayState | None = None
    messages: list[str] = field(default_factory=list)
    attempts: int = 0
    persisted: bool = False


def apply_with_fallback(backend: Backend, runner: CommandRunner, choices: Sequence[Choice], *,
                        dry_run: bool = False, attempts: int = MAX_ATTEMPTS) -> Outcome:
    """Try (temporary) → read back → fall back where a mode is not active → … → keep (persistent) once verified."""
    outcome = Outcome(False)
    if dry_run:  # mutating calls are only recorded: one round, nothing to verify
        state = backend.read(runner)
        err = backend.apply(runner, state, [c.target() for c in choices], persistent=False)
        outcome.ok, outcome.attempts = not err, 1
        outcome.messages.append(err or "dry run: configuration not applied, nothing verified")
        return outcome
    for round_no in range(1, attempts + 1):
        outcome.attempts = round_no
        state = backend.read(runner)
        targets = [c.target() for c in choices]
        err = backend.apply(runner, state, targets, persistent=False)
        after = state if err else backend.read(runner)
        inactive = [] if err else [c for c, t in zip(choices, targets) if not is_active(after, t)]
        if not err and not inactive:
            outcome.ok, outcome.state = True, after
            break
        if inactive:
            lowered = [c for c in inactive if c.advance("did not become active (cable / port bandwidth?)")]
        else:
            movable = sorted((c for c in choices if c.can_advance()), key=lambda c: c.bandwidth, reverse=True)
            lowered = [c for c in movable[:1] if c.advance(f"was refused by the compositor ({err.strip()[:160]})")]
        if not lowered:
            what = err.strip() or ", ".join(c.label for c in inactive) + " did not verify"
            outcome.messages.append(f"no working configuration found: {what} — nothing was kept")
            outcome.state = after
            break
    else:
        outcome.messages.append(f"gave up after {attempts} attempts — nothing was kept")
    for c in choices:
        outcome.messages += c.fallbacks
    if outcome.ok and backend.persists_itself:
        state = backend.read(runner)
        err = backend.apply(runner, state, [c.target() for c in choices], persistent=True)
        if err:
            outcome.ok = False
            outcome.messages.append(f"verified but could not be kept: {err.strip()[:200]} (active until logout)")
        else:
            outcome.persisted = True
            outcome.state = backend.read(runner)
    return outcome


# ===================================================================== previous layout (DSP-009)
def snapshot(state: DisplayState, monitors: Sequence[Any]) -> list[dict[str, Any]]:
    """The layout before the change, keyed by identity (journaled; rollback re-applies it)."""
    by_connector = {m.connector: m for m in monitors}
    out: list[dict[str, Any]] = []
    for o in state.outputs:
        ident = o.identity or getattr(by_connector.get(o.connector), "identity", None)
        mode = o.current
        out.append({
            "connector": o.connector, "identity": list(ident) if ident else None, "enabled": o.enabled,
            "width": mode.width if mode else 0, "height": mode.height if mode else 0,
            "refresh": mode.refresh if mode else 0.0, "x": o.x, "y": o.y, "scale": o.scale,
            "transform": o.transform, "primary": o.primary,
        })
    return out


def restore_targets(previous: Sequence[Mapping[str, Any]], state: DisplayState,
                    monitors: Sequence[Any]) -> tuple[list[Target], list[str]]:
    """Targets that bring back ``previous`` on today's connectors (matched by identity; the old connector only
    when the snapshot had no identity). Returns (targets, problems)."""
    problems: list[str] = []
    connector_of = {m.identity: m.connector for m in monitors if getattr(m, "identity", None) is not None}
    connector_of.update({o.identity: o.connector for o in state.outputs if o.identity is not None})
    wanted: dict[str, Mapping[str, Any]] = {}
    for item in previous:
        raw = item.get("identity")
        ident: Identity | None = (str(raw[0]), int(raw[1]), str(raw[2])) if raw else None
        connector = connector_of.get(ident) if ident else str(item.get("connector", ""))
        if not connector or state.output(connector) is None:
            who = identity_text(ident) if ident else str(item.get("connector"))
            problems.append(f"{who}: not connected now — its previous layout cannot be re-applied")
            continue
        wanted[connector] = item
    targets: list[Target] = []
    for out in state.outputs:
        item = wanted.get(out.connector)
        if item is None:  # not in the snapshot: keep it as it is now
            targets.append(Target(out.connector, out.current if out.enabled else None, out.x, out.y, out.scale,
                                  out.transform, bool(out.primary)))
            continue
        mode = None
        if item.get("enabled"):
            want = OutputMode("", int(item["width"]), int(item["height"]), float(item["refresh"]))
            mode = next((m for m in out.modes if m.same(want)), None)
            if mode is None:
                problems.append(f"{out.connector}: the previous mode {want.text} is not offered any more")
                mode = out.current
        targets.append(Target(out.connector, mode, int(item["x"]), int(item["y"]), float(item["scale"]),
                              int(item["transform"]), bool(item["primary"])))
    return targets, problems
