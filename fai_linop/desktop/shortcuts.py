"""Portable shortcut model (D34f, DSK-029), conflict detection (DSK-030) and the setting steps that the generated
desktops (KDE Plasma, XFCE) share.

The model lives in ``data/shortcuts.toml``: one ``Binding`` per action with a portable chord, extracted from the
owner's two native files — ``configs/gno.conf`` (GNOME is primary, D12) and ``configs/hypr/hyprland.conf``. Both
files are only READ here (D8); GNOME and Hyprland keep using them. A profile overrides one binding by id with
``[[shortcuts.binding]]`` (``keys`` / ``command``); KDE / XFCE are generated from the merged model.

Portable chord: modifiers in the order ``Super, Ctrl, Alt, Shift`` and then the key, joined by ``+``
(``Alt+Shift+Tab``, ``Super+1``, ``XF86AudioMute``); a lone modifier (``Super``) is a modifier-only shortcut.
Converters translate it from / to GNOME accelerators (``<Shift><Alt>Tab``), Hyprland bind lines
(``ALT SHIFT, TAB``), Qt / KDE key sequences (``Alt+Shift+Tab``, ``Volume Up``) and GTK / XFCE accelerators
(``<Alt><Shift>Tab``); every comparison is made on the portable form.

Conflict policy (DSK-030): the current bindings are read first. A chord that another action already uses is a
conflict; it is reported and that binding is skipped unless the user answered yes to "replace conflicting
shortcuts". Bindings are ADDED to an action (its existing chords stay), so a user's own chord for the same
action is never removed.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, ClassVar

from fai_linop.core.module import Action, Check, Context, Module, ModuleResult, Plan, Problem, Question
from fai_linop.core.profile import THEME_MODE_HINTS
from fai_linop.core.runner import failure_reason
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED
from fai_linop.fonts.manager import GNO_CONF as GNO_FONTS  # requirements.toml dotfile value (GNO_CONF below is a path)
from fai_linop.fonts.manager import StepOutcome, apply_actions, font_steps, package_manager, rollback_files, verify_files

DATA = Path(__file__).resolve().parent.parent / "data" / "shortcuts.toml"
CONFIGS = Path(__file__).resolve().parents[2] / "configs"
GNO_CONF = CONFIGS / "gno.conf"
HYPRLAND_CONF = CONFIGS / "hypr" / "hyprland.conf"

MODIFIERS = ("Super", "Ctrl", "Alt", "Shift")  # portable order
ROLES = ("browser", "file-manager")

# key name (casefolded) -> portable key name
_KEY_NAMES = {
    "return": "Return", "enter": "Return", "tab": "Tab", "iso_left_tab": "Tab", "left": "Left", "right": "Right",
    "up": "Up", "down": "Down", "space": "Space", "escape": "Escape", "esc": "Escape", "print": "Print",
    "minus": "Minus", "equal": "Equal", "delete": "Delete", "del": "Delete", "home": "Home", "end": "End",
    "backspace": "Backspace", "-": "Minus", "=": "Equal",
}
# portable key -> Qt key name (KDE)
_QT_KEYS = {
    "XF86AudioRaiseVolume": "Volume Up", "XF86AudioLowerVolume": "Volume Down", "XF86AudioMute": "Volume Mute",
    "XF86AudioMicMute": "Microphone Mute", "XF86MonBrightnessUp": "Monitor Brightness Up",
    "XF86MonBrightnessDown": "Monitor Brightness Down", "XF86AudioPlay": "Media Play",
    "XF86AudioNext": "Media Next", "XF86AudioPrev": "Media Previous", "Minus": "-", "Equal": "=",
    "Escape": "Esc", "Delete": "Del",
}
_QT_BACK = {v.casefold(): k for k, v in _QT_KEYS.items()}
_GNOME_MODS = {"alt": "Alt", "shift": "Shift", "control": "Ctrl", "ctrl": "Ctrl", "primary": "Ctrl",
               "super": "Super", "meta": "Super", "mod4": "Super", "mod1": "Alt"}
_HYPR_MODS = {"alt": "Alt", "mod1": "Alt", "shift": "Shift", "ctrl": "Ctrl", "control": "Ctrl", "super": "Super",
              "win": "Super", "logo": "Super", "mod4": "Super", "meta": "Super"}
_QT_MODS = {"meta": "Super", "ctrl": "Ctrl", "alt": "Alt", "shift": "Shift"}


# ===================================================================== chords
@dataclass(frozen=True)
class Chord:
    mods: frozenset[str]
    key: str  # "" = modifier-only (the single modifier is in ``mods``)

    @property
    def text(self) -> str:
        parts = [m for m in MODIFIERS if m in self.mods]
        return "+".join(parts + ([self.key] if self.key else []))


def key_name(raw: str) -> str:
    """Portable key name: one letter / digit upper case, known names normalised, XF86 keysyms kept."""
    raw = raw.strip()
    if len(raw) == 1:
        return raw.upper() if raw.isalpha() else _KEY_NAMES.get(raw, raw)
    if raw.lower().startswith("xf86"):
        return "XF86" + raw[4:]
    if re.fullmatch(r"[Ff]\d{1,2}", raw):
        return raw.upper()
    return _KEY_NAMES.get(raw.casefold(), raw[:1].upper() + raw[1:])


def parse_chord(text: str) -> Chord:
    """Parse a portable chord. Raises ValueError for an empty or unknown modifier."""
    parts = [p.strip() for p in text.split("+")]
    if not text.strip() or any(not p for p in parts):
        raise ValueError(f"invalid chord {text!r}")
    *mods, key = parts
    for mod in mods:
        if mod not in MODIFIERS:
            raise ValueError(f"invalid modifier {mod!r} in chord {text!r} (expected {', '.join(MODIFIERS)})")
    if key in MODIFIERS and not mods:
        return Chord(frozenset([key]), "")
    return Chord(frozenset(mods), key_name(key))


def normal(text: str) -> str:
    """Canonical portable text of a chord ('' for an invalid one)."""
    try:
        return parse_chord(text).text
    except ValueError:
        return ""


def from_gnome(accel: str) -> str:
    """``<Shift><Alt>Tab`` -> ``Alt+Shift+Tab``; '' for an empty / disabled accelerator."""
    mods = {_GNOME_MODS.get(m.casefold(), m) for m in re.findall(r"<([^>]+)>", accel)}
    key = re.sub(r"<[^>]+>", "", accel).strip()
    if not key and not mods:
        return ""
    return Chord(frozenset(mods), key_name(key) if key else "").text


def from_hyprland(mods: str, key: str) -> str:
    """``ALT SHIFT`` + ``RETURN`` -> ``Alt+Shift+Return``; an empty key is a modifier-only bind."""
    found = {_HYPR_MODS.get(m.casefold(), m) for m in re.split(r"[\s_]+", mods.strip()) if m}
    return Chord(frozenset(found), key_name(key) if key.strip() else "").text


def to_kde(chord: str) -> str:
    """Portable -> Qt key sequence (``Meta+1``, ``Volume Up``); modifier-only ``Super`` -> ``Meta``."""
    c = parse_chord(chord)
    mods = ["Meta" if m == "Super" else m for m in ("Super", "Ctrl", "Alt", "Shift") if m in c.mods]
    key = _QT_KEYS.get(c.key, c.key)
    return "+".join(mods + ([key] if key else []))


def from_kde(seq: str) -> str:
    """One Qt key sequence -> portable ('' for ``none`` / empty / unparsable)."""
    seq = seq.strip()
    if not seq or seq.casefold() == "none":
        return ""
    parts = seq.split("+")
    if seq.endswith("++"):  # "Ctrl++": the key is "+"
        parts = parts[:-2] + ["+"]
    *mods, key = parts
    found = {_QT_MODS.get(m.casefold(), "") for m in mods}
    if "" in found:
        return ""
    if key.casefold() in _QT_MODS and not mods:
        return Chord(frozenset([_QT_MODS[key.casefold()]]), "").text
    return Chord(frozenset(found), _QT_BACK.get(key.casefold(), key_name(key))).text


def to_xfce(chord: str) -> str:
    """Portable -> GTK accelerator as xfce4-keyboard-shortcuts stores it (``<Alt><Shift>Tab``, ``<Super>1``,
    ``<Alt>w``); modifier-only ``Super`` -> ``Super_L``."""
    c = parse_chord(chord)
    if not c.key:
        (mod,) = c.mods
        return {"Super": "Super_L", "Ctrl": "Control_L", "Alt": "Alt_L", "Shift": "Shift_L"}[mod]
    tags = {"Super": "<Super>", "Ctrl": "<Primary>", "Alt": "<Alt>", "Shift": "<Shift>"}
    key = c.key.lower() if len(c.key) == 1 else {"Minus": "minus", "Equal": "equal"}.get(c.key, c.key)
    return "".join(tags[m] for m in ("Super", "Ctrl", "Alt", "Shift") if m in c.mods) + key


def from_xfce(accel: str) -> str:
    """GTK accelerator -> portable (``Super_L`` alone -> ``Super``)."""
    key = re.sub(r"<[^>]+>", "", accel).strip()
    mods = {_GNOME_MODS.get(m.casefold(), m) for m in re.findall(r"<([^>]+)>", accel)}
    lone = re.fullmatch(r"(Super|Control|Alt|Shift|Meta)_[LR]", key)
    if lone and not mods:
        name = lone.group(1)
        return Chord(frozenset([_GNOME_MODS.get(name.casefold(), name)]), "").text
    if not key:
        return ""
    return Chord(frozenset(mods), key_name(key)).text


# ===================================================================== the model
@dataclass(frozen=True)
class KdeTarget:
    group: str
    key: str
    default: str
    name: str


@dataclass(frozen=True)
class Binding:
    id: str
    keys: str
    group: str = ""
    command: str = ""
    role: str = ""
    description: str = ""
    gnome: str = ""
    gnome_keys: str = ""
    hyprland: str = ""
    hyprland_keys: str = ""
    origin: str = ""
    kde: KdeTarget | None = None
    xfce: str = ""
    overridden: bool = False  # keys / command come from the profile

    @property
    def launcher(self) -> bool:
        return bool(self.command or self.role)

    @property
    def xfce_kind(self) -> str:
        return self.xfce.partition(":")[0]

    @property
    def xfce_value(self) -> str:
        return self.xfce.partition(":")[2]

    @property
    def label(self) -> str:
        return self.description or self.id.replace("-", " ")


def load_model(path: Path = DATA) -> list[Binding]:
    """The default model from data/shortcuts.toml. Raises ValueError for a malformed entry."""
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    out: list[Binding] = []
    seen: set[str] = set()
    for raw in data.get("binding", []):
        kde = raw.get("kde")
        binding = Binding(
            id=str(raw["id"]), keys=str(raw["keys"]), group=str(raw.get("group", "")),
            command=str(raw.get("command", "")), role=str(raw.get("role", "")),
            description=str(raw.get("description", "")), gnome=str(raw.get("gnome", "")),
            gnome_keys=str(raw.get("gnome_keys", "")), hyprland=str(raw.get("hyprland", "")),
            hyprland_keys=str(raw.get("hyprland_keys", "")), origin=str(raw.get("origin", "")),
            kde=KdeTarget(str(kde["group"]), str(kde["key"]), str(kde.get("default", "none")), str(kde["name"]))
            if kde else None,
            xfce=str(raw.get("xfce", "")),
        )
        problems = model_problems(binding)
        if binding.id in seen:
            problems.append("listed twice")
        if problems:
            raise ValueError(f"{path.name}: binding {binding.id!r}: " + "; ".join(problems))
        seen.add(binding.id)
        out.append(binding)
    return out


def model_problems(b: Binding) -> list[str]:
    problems = []
    if normal(b.keys) != b.keys:
        problems.append(f"keys {b.keys!r} is not a canonical portable chord ({normal(b.keys) or 'invalid'})")
    if b.role and b.role not in ROLES:
        problems.append(f"role {b.role!r} (expected {', '.join(ROLES)})")
    if b.xfce and b.xfce_kind not in ("xfwm4", "command", "native", "none"):
        problems.append(f"xfce {b.xfce!r} (expected xfwm4: / command: / native: / none:)")
    if not (b.gnome or b.hyprland or b.origin):
        problems.append("needs a gnome / hyprland source or an origin")
    return problems


def model_for_profile(profile: Any, base: Sequence[Binding] | None = None) -> tuple[list[Binding], list[str]]:
    """The default model with the profile's ``[[shortcuts.binding]]`` overrides (by id). Returns (bindings, notes);
    an override with an unknown id or an invalid chord is reported, never guessed."""
    model = list(load_model() if base is None else base)
    index = {b.id: i for i, b in enumerate(model)}
    notes: list[str] = []
    for entry in profile.setting("shortcuts", "binding") or []:
        bid, keys = str(entry.get("id", "")), str(entry.get("keys", ""))
        if bid not in index:
            notes.append(f"shortcuts.binding {bid!r}: not an action of the portable model — ignored")
            continue
        if not normal(keys):
            notes.append(f"shortcuts.binding {bid!r}: invalid chord {keys!r} — the default is kept")
            continue
        old = model[index[bid]]
        model[index[bid]] = replace(old, keys=normal(keys), command=str(entry.get("command") or old.command),
                                    description=str(entry.get("description") or old.description), overridden=True)
    return model, notes


# ===================================================================== native files (read only, D8)
def _sections(text: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = re.fullmatch(r"\[(.+)\]", stripped)
        if m:
            current = out.setdefault(m.group(1), {})
        elif current is not None and "=" in stripped:
            key, _, value = stripped.partition("=")
            current[key.strip()] = value.strip()
    return out


def gnome_bindings(text: str) -> dict[str, list[str]]:
    """``{"<dconf path>:<key>": [portable chords]}`` of every accelerator in a dconf keyfile (gno.conf)."""
    out: dict[str, list[str]] = {}
    for path, keys in _sections(text).items():
        for key, value in keys.items():
            accels = re.findall(r"'([^']*)'", value)
            chords = [c for c in (from_gnome(a) for a in accels if _is_accel(a)) if c]
            if chords:
                out[f"{path}:{key}"] = chords
    return out


def _is_accel(value: str) -> bool:
    return value.startswith("<") or value.startswith("XF86")


def gnome_value(text: str, ref: str) -> str:
    """The raw string value of ``<path>:<key>`` in a dconf keyfile ('' when absent)."""
    path, _, key = ref.rpartition(":")
    value = _sections(text).get(path, {}).get(key, "")
    m = re.fullmatch(r"'(.*)'", value)
    return m.group(1) if m else value


@dataclass(frozen=True)
class HyprBind:
    chord: str
    action: str  # "dispatcher" or "dispatcher, args" (variables unresolved)
    kind: str  # bind | binde | bindel | bindl | bindm | …


def hyprland_variables(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = re.match(r"^\s*\$(\w+)\s*=\s*(.*?)\s*(?:#.*)?$", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def hyprland_bindings(text: str) -> list[HyprBind]:
    """Every keyboard bind line of a hyprland.conf (mouse binds are left out), ``$vars`` resolved in the mods."""
    variables = hyprland_variables(text)
    out: list[HyprBind] = []
    for line in text.splitlines():
        m = re.match(r"^\s*(bind[a-z]*)\s*=\s*(.*)$", line)
        if not m:
            continue
        body = re.sub(r"\s+#.*$", "", m.group(2))
        parts = [p.strip() for p in body.split(",")]
        if len(parts) < 3:
            continue
        mods = re.sub(r"\$(\w+)", lambda v: variables.get(v.group(1), v.group(0)), parts[0])
        key = parts[1]
        if key.startswith("mouse"):
            continue
        dispatcher, args = parts[2], ", ".join(p for p in parts[3:]).strip().rstrip(",").strip()
        action = dispatcher if not args else f"{dispatcher}, {args}"
        out.append(HyprBind(from_hyprland(mods, key), action, m.group(1)))
    return out


# ===================================================================== conflicts (DSK-030)
@dataclass(frozen=True)
class Conflict:
    binding: str  # model binding id
    chord: str  # portable
    owner: str  # the other action that holds the chord (desktop-specific reference)

    @property
    def text(self) -> str:
        return f"{self.chord} is already used by {self.owner}"


def chord_owners(current: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    """Invert ``{action ref: chords}`` into ``{chord: [action refs]}`` (portable chords)."""
    owners: dict[str, list[str]] = {}
    for ref, chords in current.items():
        for chord in chords:
            if chord:
                owners.setdefault(chord, []).append(ref)
    return owners


def conflicts_for(binding: Binding, target: str, owners: Mapping[str, Sequence[str]]) -> list[Conflict]:
    """Other actions that already use the binding's chord (``target`` = this binding's own action ref)."""
    return [Conflict(binding.id, binding.keys, ref) for ref in owners.get(binding.keys, ()) if ref != target]


CONFLICT_QUESTION = "Replace shortcuts you already use?"
CONFLICT_DETAIL = "when a key is already taken; no = keep yours and skip that one"


def conflict_note(conflict: Conflict) -> str:
    return (f"shortcut {conflict.binding}: {conflict.text} — kept, binding skipped "
            "(answer yes to 'replace conflicting shortcuts' to change it)")


# ===================================================================== setting steps (KDE / XFCE)
@dataclass
class SettingAction(Action):
    """One desktop setting: ``argv`` sets it; ``restore`` (read before, at plan time) puts the previous value back.
    ``restore=()`` means "nothing to restore" (then the action is not reversible)."""

    restore: tuple[str, ...] = ()
    previous: str | None = None
    target: str = ""  # human reference: "kglobalshortcutsrc [kwin] Window Close", "xsettings /Net/ThemeName"
    check: tuple[str, ...] = ()  # read-only command whose stdout must equal ``expect`` after apply (verify)
    expect: str = ""


def setting_action(aid: str, description: str, argv: Sequence[str], restore: Sequence[str], *,
                   previous: str | None, target: str, details: Sequence[str] = (), check: Sequence[str] = (),
                   expect: str = "") -> SettingAction:
    shown = "unset" if previous is None else repr(previous)
    return SettingAction(id=aid, description=description, kind="setting", argv=tuple(argv),
                         reversible=bool(restore), details=[f"{target}: was {shown}", *details],
                         restore=tuple(restore), previous=previous, target=target, check=tuple(check),
                         expect=expect)


def verify_settings(ctx: Context, actions: Iterable[Action]) -> list[Check]:
    """Read every applied setting back: the check command must print exactly the expected value."""
    checks: list[Check] = []
    for action in actions:
        if isinstance(action, SettingAction) and action.check:
            res = ctx.runner.run(action.check, mutating=False)
            got = res.stdout.strip() if res.ok else ""
            checks.append(Check(action.id, res.ok and got == action.expect,
                                f"{action.target}: {got!r} (expected {action.expect!r})"))
    return checks


def setting_handler(ctx: Context, module_id: str, action: Action) -> StepOutcome:
    """Run the set command; journal the restore command so rollback can put the old value back."""
    assert isinstance(action, SettingAction)
    res = ctx.runner.run(action.argv)
    if res.ok:
        ctx.journal.record(module_id, f"{action.id}:previous", COMPLETED, kind="setting", phase="apply",
                           target=action.target, previous=action.previous, restore=list(action.restore) or None,
                           dry_run=ctx.dry_run or None)
    return StepOutcome(res.ok, "" if res.ok else f"{action.argv[0]} failed ({failure_reason(res)})")


def rollback_settings(ctx: Context, module_id: str, entries: Iterable[dict[str, Any]],
                      result: ModuleResult | None = None) -> ModuleResult:
    """Undo this module's settings, newest first, with the restore commands journaled by ``setting_handler``."""
    result = result or ModuleResult(module_id)
    for entry in reversed(list(entries)):
        if entry.get("module") not in (module_id, None) or entry.get("kind") != "setting":
            continue
        if entry.get("status") != COMPLETED or entry.get("dry_run") or not str(entry.get("action", "")).endswith(
                ":previous"):
            continue
        restore = entry.get("restore")
        step = f"restore:{entry.get('target', entry.get('action'))}"
        if not restore:
            result.messages.append(f"{entry.get('target')}: nothing recorded to restore")
            continue
        res = ctx.runner.run([str(a) for a in restore])
        (result.done if res.ok else result.failed).append(step)
    if result.failed:
        result.status = FAILED if not result.done else "partial"
    else:
        result.status = COMPLETED if result.done else SKIPPED
    return result


@dataclass
class BindingPlan:
    """What a generated desktop plans for the shortcuts: actions, notes, and conflicts kept for the report."""

    actions: list[Action] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)


# ===================================================================== base of the generated desktops
def session_of(ctx: Context) -> Any:
    """The detected Session (M2) or None."""
    return getattr(ctx.facts.get("system"), "session", None)


class GeneratedDesktop(Module):
    """KDE Plasma / XFCE: settings generated from the portable model and the ArCoN theme. Runs only inside that
    desktop's own session (its settings daemons answer there); everywhere else it is "unsupported here"."""

    desktop: ClassVar[str] = ""  # session desktop key (detect/session.py)
    tool: ClassVar[str] = ""  # the settings command that must exist
    menu = "desktop"
    reversible = True  # every setting journals its previous value; package installs are never rolled back (D6)

    def questions(self, ctx: Context) -> list[Question]:
        return [
            Question("theme", "Which colour mode?", kind="choice",
                     default=ctx.profile.setting("theme", "mode"), choices=("dark", "light", "keep"),
                     hints=THEME_MODE_HINTS, detail=f"for {self.title}; keep leaves it as it is"),
            Question("shortcuts", "Add your shortcuts?", default=ctx.profile.setting("shortcuts", "apply"),
                     detail=f"Alt+W, Alt+Return, ... the same keys as on GNOME, for {self.title}"),
            Question("replace_conflicts", CONFLICT_QUESTION, default=False, detail=CONFLICT_DETAIL,
                     when=lambda answers: bool(answers.get("shortcuts"))),  # no shortcuts, no conflicts (D37)
        ]

    def skip_reason(self, ctx: Context) -> str:
        session = session_of(ctx)
        if (getattr(session, "desktop", "") or "") == self.desktop:
            return ""
        return f"this session is {getattr(session, 'desktop_name', '') or 'not a desktop'}, not {self.title}"

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        session = session_of(ctx)
        found = getattr(session, "desktop", "") or ""
        if found != self.desktop:
            name = getattr(session, "desktop_name", "") or "none"
            return [Problem(f"needs a running {self.title} session (found: {name}); log in to {self.title} and run "
                            "`linop` there")]
        if ctx.runner.which(self.tool) is None:
            return [Problem(f"{self.tool} not found: {self.title} is not (fully) installed")]
        return []

    def plan_fonts(self, ctx: Context, plan: Plan) -> None:
        """The ArCoN look sets gno.conf's fonts (desktop/theme.py), so this module installs them itself where packaged
        and writes FAI_LinOP's fontconfig fallback for the rest (K-2, D34e). Called last: the fonts' install goes in
        front of the settings, the fontconfig file and ``fc-cache`` at the end."""
        fonts = font_steps(ctx, [GNO_FONTS])
        if fonts.packages:
            pkg = package_manager(ctx).plan_install(fonts.packages, module_id=self.id)
            taken = {a.id for a in plan.actions}
            plan.actions[:0] = [replace(a, id=f"{a.id}:fonts") if a.id in taken else a for a in pkg.actions]
            plan.notes += pkg.notes
        plan.notes += fonts.notes
        plan.actions += fonts.finish(plan.actions)

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        result = apply_actions(ctx, self.id, plan.actions, {"setting": setting_handler})
        if any(a.kind == "package" for a in plan.actions if a.id in result.done):
            result.messages.append("package installs are not rolled back automatically (D6)")
        return result

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        return verify_files(plan) + verify_settings(ctx, plan.actions)

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        result = rollback_files(ctx, self.id, entries)
        result = rollback_settings(ctx, self.id, entries, result)
        result.messages.append("package installs are not rolled back (D6)")
        return result
