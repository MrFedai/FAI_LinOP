"""Feature registry (D36, SYS-025): loader, validator, ``docs/FEATURE_REGISTRY.md`` generator, no-drop check.

``fai_linop/data/features.toml`` is the single source; the Markdown file is generated from it.
Regenerate after editing the TOML::

    python3 -m fai_linop.core.features            # writes docs/FEATURE_REGISTRY.md
    python3 -m fai_linop.core.features --check    # exit 1 when the Markdown is out of date
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = PACKAGE_DIR.parent
FEATURES_TOML = PACKAGE_DIR / "data" / "features.toml"
REGISTRY_MD = REPO_DIR / "docs" / "FEATURE_REGISTRY.md"

STATUSES = (
    "Discovered", "Planned", "Implemented", "Tested", "Verified",
    "Partially Supported", "Unsupported", "Deferred", "Removed",
)
NEEDS_REASON = ("Removed", "Deferred", "Unsupported", "Partially Supported")
NEEDS_REPLACEMENT = ("Removed", "Deferred", "Unsupported")
MILESTONES = ("M1", "M2", "M3", "M4", "M5", "M6a", "M6b", "M7", "M8a", "M8b", "M9", "M10", "M11", "M12")
CATEGORIES = ("CFG", "APP", "TRM", "DSK", "DSP", "SEC", "GAM", "OPT", "DBL", "REC", "SYS")
REQUIRED = (
    "id", "name", "status", "milestone", "arcon", "original_file", "purpose", "dependencies", "distro",
    "desktop", "hardware", "portability", "safety", "migration", "reversible", "module", "tests",
)
ID_RE = re.compile(r"^(CFG|APP|TRM|DSK|DSP|SEC|GAM|OPT|DBL|REC|SYS)-\d{3}$")

# ArCoN v2.5 inventory and v3.1.0 FEATURE_MATRIX rows that must stay referenced (D36)
ARCON_IDS = tuple(f"F{n:02d}" for n in range(1, 34))
V3_IDS = tuple(f"F{n:02d}" for n in range(1, 37)) + ("F22b",) + tuple(f"N{n}" for n in range(1, 6))

COLUMNS = (
    ("ID", "id"), ("Feature", "name"), ("Status", "status"), ("M", "milestone"), ("ArCoN ref", "arcon"),
    ("v3.1.0", "v3"), ("Original file", "original_file"), ("Purpose", "purpose"),
    ("Dependencies", "dependencies"), ("Distro", "distro"), ("Desktop", "desktop"), ("Hardware", "hardware"),
    ("Portability", "portability"), ("Safety", "safety"), ("Migration", "migration"),
    ("Reversible", "reversible"), ("Target module", "module"), ("Tests", "tests"),
)

Feature = dict[str, Any]


def load_features(path: Path = FEATURES_TOML) -> list[Feature]:
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    rows = data.get("feature", [])
    if not isinstance(rows, list):
        raise ValueError(f"{path}: [[feature]] array missing")
    return rows


def validate_features(rows: list[Feature]) -> list[str]:
    """Every problem found; an empty list means the registry is well-formed."""
    problems: list[str] = []
    seen: set[str] = set()
    for i, row in enumerate(rows):
        fid = row.get("id", f"<row {i}>")
        for key in REQUIRED:
            if not str(row.get(key, "")).strip():
                problems.append(f"{fid}: missing field '{key}'")
        if not ID_RE.match(str(fid)):
            problems.append(f"{fid}: malformed id")
        if fid in seen:
            problems.append(f"{fid}: duplicate id")
        seen.add(fid)
        status = row.get("status")
        if status not in STATUSES:
            problems.append(f"{fid}: unknown status '{status}'")
        if row.get("milestone") not in MILESTONES:
            problems.append(f"{fid}: unknown milestone '{row.get('milestone')}'")
        if status in NEEDS_REASON and not str(row.get("reason", "")).strip():
            problems.append(f"{fid}: status {status} needs a reason")
        if status in NEEDS_REPLACEMENT and not str(row.get("replacement", "")).strip():
            problems.append(f"{fid}: status {status} needs a replacement")
    return problems


def missing_ids(rows: list[Feature], required_ids: list[str] | tuple[str, ...]) -> list[str]:
    """Registry ids that disappeared (D36: a row never disappears)."""
    present = {row.get("id") for row in rows}
    return [fid for fid in required_ids if fid not in present]


def missing_references(rows: list[Feature]) -> list[str]:
    """ArCoN F01–F33 and v3.1.0 rows that no registry row references any more."""
    arcon_text = " ".join(str(r.get("arcon", "")) for r in rows)
    v3_refs = {part.strip() for r in rows for part in re.split(r"[,;/ ]+", str(r.get("v3", ""))) if part.strip()}
    lost = [f"ArCoN {fid}" for fid in ARCON_IDS if not re.search(rf"\b{fid}\b", arcon_text)]
    lost += [f"v3.1.0 {fid}" for fid in V3_IDS if fid not in v3_refs]
    return lost


def milestone_rows(rows: list[Feature], milestone: str) -> list[Feature]:
    return [r for r in rows if r.get("milestone") == milestone]


# ------------------------------------------------------------------ render
def _cell(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def _notes(row: Feature) -> str:
    parts = []
    if row.get("notes"):
        parts.append(_cell(row["notes"]))
    if row.get("reason"):
        parts.append(f"Reason: {_cell(row['reason'])}.")
    if row.get("replacement"):
        parts.append(f"Replacement: {_cell(row['replacement'])}.")
    return " ".join(parts)


def _counts(counter: Counter, order: tuple[str, ...] | None = None) -> str:
    keys = [k for k in order if k in counter] if order else sorted(counter)
    return ", ".join(f"{k} {counter[k]}" for k in keys)


def render_registry(rows: list[Feature]) -> str:
    statuses = Counter(r.get("status") for r in rows)
    categories = Counter(str(r.get("id", "")).split("-")[0] for r in rows)
    milestones = Counter(r.get("milestone") for r in rows)
    header = [c for c, _ in COLUMNS] + ["Notes"]
    lines = [
        "<!-- generated from fai_linop/data/features.toml — do not edit by hand (D36) -->",
        "# Feature registry",
        "",
        "> **Generated from `fai_linop/data/features.toml`** by `python3 -m fai_linop.core.features`. "
        "Edit the TOML, then regenerate. A row never disappears (D36).",
        "",
        f"Rows: **{len(rows)}** · statuses: {_counts(statuses)}",
        "",
        f"Per category: {_counts(categories)}",
        "",
        f"Per milestone: {_counts(milestones, MILESTONES)}",
        "",
        "Columns: the brief §3 twelve fields + id, status, milestone, ArCoN reference, v3.1.0 row, reversible. "
        "`notes` / `reason` / `replacement` are in the last column.",
        "",
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
    ]
    for row in rows:
        cells = [_cell(row.get(key, "")) for _, key in COLUMNS] + [_notes(row)]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def write_registry(rows: list[Feature], path: Path | None = None) -> bool:
    """Write the Markdown when it differs; returns True when the file changed."""
    path = path or REGISTRY_MD
    text = render_registry(rows)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.write_text(text, encoding="utf-8")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m fai_linop.core.features", description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only check that the Markdown is up to date")
    args = parser.parse_args(argv)
    rows = load_features()
    problems = validate_features(rows) + [f"lost reference: {x}" for x in missing_references(rows)]
    for p in problems:
        print(f"features.toml: {p}", file=sys.stderr)
    if problems:
        return 1
    if args.check:
        current = REGISTRY_MD.read_text(encoding="utf-8") if REGISTRY_MD.exists() else ""
        if current != render_registry(rows):
            print(f"{REGISTRY_MD} is out of date: run python3 -m fai_linop.core.features", file=sys.stderr)
            return 1
        print(f"{REGISTRY_MD}: up to date ({len(rows)} rows)")
        return 0
    changed = write_registry(rows)
    print(f"{REGISTRY_MD}: {'written' if changed else 'unchanged'} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
