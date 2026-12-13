"""The recommended settings set (D39 / D26): one definition in ``data/recommended.toml``.

``recommended_selection`` gives the module ticks, ``recommended_state`` compares a profile with the set and
``apply_recommended`` writes the set into a profile object (module ticks and the listed answers only; saving is
the caller's job). ``fresh_profile`` is the scratch profile the overview screen reads every module's own answers
from (K-8, v4.4.0): the saved profile without those modules' sections, plus the set. Deferred modules (D38 e) and
modules not asked in the flow never take part.

The overview screen opens with this set on EVERY run (K-2, K-8, v4.4.0): its ticks and the modules' own answers
never come from the saved profile, which is still read by ``linop apply`` / ``linop plan`` and as the defaults of
``linop -m`` / ``linop menu``, and is written only when the screen starts.
"""

from __future__ import annotations

import tomllib
from collections.abc import Collection, Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import tomlkit

from fai_linop.core.profile import MODULES, Profile
from fai_linop.core.registry import DEFERRED
from fai_linop.optimize.catalog import items_for

RECOMMENDED_TOML = Path(__file__).resolve().parent.parent / "data" / "recommended.toml"
STEPS_MODULE = "optimize.steps"
# Modules the flow does not ask (K-2, K-8): kept out of the comparison, never written.
NOT_ASKED = frozenset({"fonts.manager", "debloat.review"})
# Answer sections of the set. debloat.gnome is not one (K-8, v4.4.0): the module is off in the set, its list opens
# with the catalogue's recommended entries (debloat/gnome.py default_selection) and never changes the ★ state.
_ANSWER_SECTIONS = ("terminal", "shell", "packages")
_UNSET = object()


@lru_cache(maxsize=1)
def load(path: Path = RECOMMENDED_TOML) -> dict[str, Any]:
    with path.open("rb") as fh:
        return tomllib.load(fh)


def _skipped(module_id: str) -> bool:
    return module_id in DEFERRED or module_id in NOT_ASKED


def recommended_selection(desktop: str | None, applicable: Collection[str] | None = None) -> dict[str, bool]:
    """Module id -> on / off. ``desktop`` is the running desktop's module id or None; a module outside
    ``applicable`` (when given) is not in the result."""
    spec = load()["modules"]
    chosen: dict[str, bool] = {m: True for m in spec["on"]}
    chosen.update({m: False for m in spec["off"]})
    chosen.update({m: m == desktop for m in spec["desktops"]})
    return {m: on for m, on in chosen.items()
            if not _skipped(m) and (applicable is None or m in applicable)}


def _answers() -> dict[str, dict[str, Any]]:
    data = load()
    answers = {name: dict(data[name]) for name in _ANSWER_SECTIONS}
    # Safe + Recommended step defaults come from the catalogue, never copied here.
    answers[STEPS_MODULE] = {item.id: item.default for item in items_for(STEPS_MODULE)}
    return answers


def recommended_state(profile: Profile, desktop: str | None,
                      applicable: Collection[str] | None = None) -> Literal["match", "differs"]:
    """``match`` when the module ticks and the set's answers equal the set; another answer (a module's own
    question, the debloat list) does not count."""
    for module_id, on in recommended_selection(desktop, applicable).items():
        if profile.module_enabled(module_id) != on:
            return "differs"
    schema_defaults = {"extra": [], "remove": []}
    for section, values in _answers().items():
        for key, value in values.items():
            # an unsaved step answer follows the module default; an unsaved empty list is the empty list
            fallback = value if section == STEPS_MODULE else schema_defaults.get(key, _UNSET)
            if profile.get(section, key, fallback) != value:
                return "differs"
    return "match"


def apply_recommended(profile: Profile, desktop: str | None, applicable: Collection[str] | None = None) -> None:
    """Write the module ticks and the recommended answers; nothing else, nothing to disk."""
    for module_id, on in recommended_selection(desktop, applicable).items():
        profile.set(MODULES, module_id, on)
    for section, values in _answers().items():
        profile.update(section, values)


def fresh_profile(profile: Profile, sections: Iterable[str], desktop: str | None,
                  applicable: Collection[str] | None = None) -> Profile:
    """A scratch copy of ``profile`` without the tables ``sections`` (the modules' own answer sections), with the
    set applied: a module's question defaults read from it are the set's / the catalogue's, never a saved answer
    (K-8). Every other table (wallpaper, theme, approved repos, …) stays, so defaults that follow those settings
    still do. Never saved; ``profile`` is not changed."""
    doc = tomlkit.parse(profile.dumps())
    for name in sections:
        doc.pop(name, None)
    scratch = Profile(profile.path, tomlkit.dumps(doc))
    apply_recommended(scratch, desktop, applicable)
    return scratch
