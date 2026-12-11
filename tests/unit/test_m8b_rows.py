"""M8b gate (D36): the 10 GAM rows are Tested (unit), say what was NOT tested on hardware, are claimed by the gaming
modules only and name files that exist."""

from __future__ import annotations

from pathlib import Path

import pytest

from fai_linop.core import features as F
from fai_linop.core.registry import default_registry

M8B_IDS = [f"GAM-{n:03d}" for n in range(1, 11)]
HARDWARE = ("GAM-002", "GAM-003", "GAM-004", "GAM-005", "GAM-006", "GAM-007", "GAM-008", "GAM-009")
NATIVE = ("GAM-003", "GAM-008")  # the owner's NVIDIA machine (D20)


@pytest.fixture(scope="module")
def rows():
    return F.load_features()


def test_m8b_rows_are_tested(rows):
    """D38 a + c (v4.1.0): gaming leaves the flow — every row Deferred with reason + replacement; the M8b unit-test
    label stays (the module tests still run against the classes)."""
    m8b = F.milestone_rows(rows, "M8b")
    assert sorted(r["id"] for r in m8b) == M8B_IDS
    for row in m8b:
        assert row["status"] == "Deferred", f"{row['id']} is {row['status']}"
        assert "D38" in row["reason"] and row["replacement"], row["id"]
        assert "UNIT TESTED (M8b)" in row.get("notes", ""), row["id"]
    by_id = {r["id"]: r for r in m8b}
    for fid in ("GAM-003", "GAM-004", "GAM-005", "GAM-008"):  # drivers + NVIDIA modeset
        assert by_id[fid]["replacement"] == "missing-driver module (v4.1.0 1.3)", fid


def test_m8b_rows_claim_no_more_than_was_run(rows):
    """Rule 3: unit tests only — no driver, package or GPU was touched for real."""
    by_id = {r["id"]: r for r in rows}
    for fid in HARDWARE:
        assert "NOT TESTED" in by_id[fid]["notes"], fid
    for fid in NATIVE:
        assert "NATIVE NOT TESTED" in by_id[fid]["notes"], fid


def test_gaming_modules_claim_the_m8b_rows(rows):
    claimed: dict[str, list[str]] = {}
    reg = default_registry()
    for module in reg.all_modules():  # deferred modules still claim their rows (D38 e: code kept)
        for fid in module.features:
            claimed.setdefault(fid, []).append(module.id)
    for fid in M8B_IDS:
        assert claimed.get(fid), fid
        assert all(m.startswith("gaming.") for m in claimed[fid]), fid
    assert reg.for_menu("gaming") == []  # D38 c: out of the menu
    assert sorted(m.id for m, _ in reg.deferred_for_menu("gaming")) == ["gaming.drivers", "gaming.setup"]


def test_m8b_module_files_exist(rows):
    root = Path(F.__file__).resolve().parents[1]
    for row in F.milestone_rows(rows, "M8b"):
        for part in row["module"].split(" + "):
            part = part.split(" (")[0]
            if part.endswith((".py", ".toml")):
                assert (root / part).is_file(), f"{row['id']}: {part}"
            elif part.endswith("/"):
                assert (root / part).is_dir(), f"{row['id']}: {part}"
