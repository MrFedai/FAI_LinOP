"""M9 gate (D36): the 14 OPT / DBL rows are Tested (unit) — except OPT-006, Removed by D38 f —, say what was NOT
tested on a real system, are claimed by the optimize / debloat modules only and name files that exist."""

from __future__ import annotations

from pathlib import Path

import pytest

from fai_linop.core import features as F
from fai_linop.core.registry import default_registry
from fai_linop.optimize.catalog import load

M9_IDS = sorted([f"OPT-{n:03d}" for n in range(1, 11)] + [f"DBL-{n:03d}" for n in range(1, 5)])
LIVE = [i for i in M9_IDS if i != "OPT-009"]  # the catalogue row is data only
REMOVED = ["OPT-006"]  # orphan removal (D38 f)


@pytest.fixture(scope="module")
def rows():
    return F.load_features()


def test_m9_rows_are_tested(rows):
    m9 = F.milestone_rows(rows, "M9")
    assert sorted(r["id"] for r in m9) == M9_IDS
    for row in m9:
        expected = "Removed" if row["id"] in REMOVED else "Tested"
        assert row["status"] == expected, f"{row['id']} is {row['status']}"
        assert "UNIT TESTED (M9)" in row.get("notes", ""), row["id"]


def test_m9_rows_claim_no_more_than_was_run(rows):
    """Rule 3: unit tests only — nothing was removed, enabled or written on a real system."""
    by_id = {r["id"]: r for r in rows}
    for fid in LIVE:
        assert "NOT TESTED" in by_id[fid]["notes"], fid


def test_m9_modules_claim_the_rows(rows):
    claimed: dict[str, list[str]] = {}
    for module in default_registry().modules():
        for fid in module.features:
            claimed.setdefault(fid, []).append(module.id)
    for fid in set(M9_IDS) - set(REMOVED):
        assert claimed.get(fid), fid
        assert all(m.startswith(("optimize.", "debloat.")) for m in claimed[fid]), fid
    registry = default_registry()
    assert sorted(m.id for m in registry.for_menu("optimize")) == ["optimize.cleanup", "optimize.snapshot",
                                                                   "optimize.steps"]  # snapshot: K-1 (REC-017)
    assert sorted(m.id for m in registry.for_menu("debloat")) == ["debloat.gnome", "debloat.review"]


def test_catalogue_items_name_m9_rows(rows):
    m9 = set(M9_IDS)
    delivered = {f for item in load().values() for f in item.features}
    assert delivered <= m9
    assert {"OPT-001", "OPT-002", "OPT-003", "OPT-004", "OPT-005", "OPT-007", "OPT-008", "OPT-010"} <= delivered
    assert not delivered & set(REMOVED)


def test_m9_module_files_exist(rows):
    root = Path(F.__file__).resolve().parents[1]
    for row in F.milestone_rows(rows, "M9"):
        for part in row["module"].split(" + "):
            part = part.split(" (")[0]
            if part.endswith((".py", ".toml")):
                assert (root / part).is_file(), f"{row['id']}: {part}"
            elif part.endswith("/"):
                assert (root / part).is_dir(), f"{row['id']}: {part}"
