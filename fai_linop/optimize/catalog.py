"""Optimisation catalogue reader (OPT-009): ``data/optimizations.toml``, levels Safe / Recommended / Advanced /
Experimental; every item explains what it does, why, its risk and whether it can be reversed (brief phase 9)."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from fai_linop.core.errors import LinopError

OPTIMIZATIONS_TOML = Path(__file__).resolve().parent.parent / "data" / "optimizations.toml"
LEVELS = ("safe", "recommended", "advanced", "experimental")
DEFAULT_LEVELS = ("safe", "recommended")  # only these may be on by default (D26 owner profile)
EXPLAIN = ("what", "why", "risk", "reversible")
REVERSIBLE = ("yes", "partial", "no", "read-only")
MODULES = ("optimize.steps", "optimize.cleanup")
SHORT_MAX = 70


class CatalogError(LinopError):
    """data/optimizations.toml is malformed."""


@dataclass(frozen=True)
class Item:
    id: str
    module: str
    level: str
    default: bool
    title: str
    question: str
    what: str
    why: str
    risk: str
    reversible: str
    short: str  # what it does and why, on the plan line
    features: tuple[str, ...] = ()
    note: str = ""  # [item.*] detail: what it does, shown dim before the question

    @property
    def prompt(self) -> str:
        """The short question (D37: one verb, no brackets); the level moved to ``detail``."""
        return self.question

    @property
    def detail(self) -> str:
        return f"{self.level}: {self.note}" if self.note else self.level

    def explain(self) -> list[str]:
        """The four explanation lines (plan details, shown with -v)."""
        return [f"what: {self.what}", f"why: {self.why}", f"risk: {self.risk}", f"reversible: {self.reversible}",
                f"level: {self.level}"]


def problems(data: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    items = data.get("item")
    if not isinstance(items, dict) or not items:
        return ["no [item.*] tables"]
    for iid, raw in items.items():
        where = f"item.{iid}"
        if not isinstance(raw, dict):
            out.append(f"{where}: not a table")
            continue
        for key in ("title", "question", "short", *EXPLAIN):
            if not isinstance(raw.get(key), str) or not raw[key].strip():
                out.append(f"{where}.{key}: required text missing")
        if isinstance(raw.get("short"), str) and len(raw["short"]) > SHORT_MAX:
            out.append(f"{where}.short: longer than {SHORT_MAX} characters")
        if raw.get("level") not in LEVELS:
            out.append(f"{where}.level: {raw.get('level')!r} is not one of {', '.join(LEVELS)}")
        if raw.get("module") not in MODULES:
            out.append(f"{where}.module: {raw.get('module')!r} is not one of {', '.join(MODULES)}")
        if not isinstance(raw.get("default"), bool):
            out.append(f"{where}.default: true or false required")
        elif raw["default"] and raw.get("level") not in DEFAULT_LEVELS:
            out.append(f"{where}.default: only safe / recommended items may be on by default")
        rev = raw.get("reversible")
        if isinstance(rev, str) and not rev.startswith(REVERSIBLE):
            out.append(f"{where}.reversible: must start with one of {', '.join(REVERSIBLE)}")
        feats = raw.get("features", [])
        if not isinstance(feats, list) or not all(isinstance(f, str) for f in feats):
            out.append(f"{where}.features: a list of registry ids required")
    return out


def parse(data: Mapping[str, Any]) -> dict[str, Item]:
    found = problems(data)
    if found:
        raise CatalogError("data/optimizations.toml: " + "; ".join(found))
    return {iid: Item(iid, raw["module"], raw["level"], raw["default"], raw["title"], raw["question"], raw["what"],
                      raw["why"], raw["risk"], raw["reversible"], raw["short"], tuple(raw.get("features", ())),
                      str(raw.get("detail", "")))
            for iid, raw in data["item"].items()}


@lru_cache(maxsize=1)
def load(path: Path = OPTIMIZATIONS_TOML) -> dict[str, Item]:
    with path.open("rb") as fh:
        return parse(tomllib.load(fh))


def items_for(module_id: str) -> list[Item]:
    return [item for item in load().values() if item.module == module_id]
