"""M7 gate (D36): the 19 APP rows — 13 Tested (APP-004 closed in M8a), APP-008…013 still Removed with a reason;
the apps module claims them and the files they name exist."""

from __future__ import annotations

from pathlib import Path

import pytest

from fai_linop.core import features as F
from fai_linop.core.registry import default_registry

M7_IDS = [f"APP-{n:03d}" for n in range(1, 20)]
REMOVED = [f"APP-{n:03d}" for n in range(8, 14)]
DONE = ("Implemented", "Tested", "Verified")


@pytest.fixture(scope="module")
def rows():
    return F.load_features()


def test_m7_rows_are_done_or_reasoned_partial(rows):
    m7 = F.milestone_rows(rows, "M7")
    assert sorted(r["id"] for r in m7) == M7_IDS
    for row in m7:
        if row["id"] in REMOVED:
            assert row["status"] == "Removed" and row.get("reason") and row.get("replacement"), row["id"]
            continue
        assert "UNIT TESTED (M7)" in row.get("notes", ""), row["id"]
        if row["status"] == "Partially Supported":
            assert row.get("reason"), row["id"]
        else:
            assert row["status"] in DONE, f"{row['id']} is {row['status']}"


def test_m7_rows_claim_no_more_than_was_run(rows):
    """Rule 3: unit tests only — nothing installs a real package, so the group / install rows say NOT TESTED."""
    by_id = {r["id"]: r for r in rows}
    for fid in ("APP-001", "APP-002", "APP-003", "APP-004", "APP-005", "APP-006", "APP-007", "APP-015", "APP-019"):
        assert "NOT TESTED" in by_id[fid]["notes"], fid
    # M8a closed the BlackArch-full skip (test_m8a_rows.py checks the M8a note)
    assert by_id["APP-004"]["status"] == "Tested" and "UNIT TESTED (M8a)" in by_id["APP-004"]["notes"]


def test_apps_module_claims_the_m7_rows(rows):
    claimed = {fid for m in default_registry().modules() for fid in m.features}
    assert set(M7_IDS) - set(REMOVED) <= claimed
    assert not claimed & set(REMOVED)
    assert claimed <= {r["id"] for r in rows}


def test_m7_module_files_exist(rows):
    root = Path(F.__file__).resolve().parents[1]
    for row in F.milestone_rows(rows, "M7"):
        for part in row["module"].split(" + "):
            if part.endswith((".py", ".toml")):
                assert (root / part).is_file(), f"{row['id']}: {part}"
            elif part.endswith("/"):
                assert (root / part).is_dir(), f"{row['id']}: {part}"
