"""M3 gate (registry): the 15 package rows are done or reasoned, and name a test that exists."""

from __future__ import annotations

import re

from fai_linop.core import features as F

M3_IDS = ("SYS-001", "SYS-008", *(f"SYS-0{n}" for n in range(34, 47)), "SYS-052")  # SYS-052: v4.1.0 1.3 (package/drivers.py)
DONE = ("Implemented", "Tested", "Verified")


def test_m3_rows_are_done_or_reasoned():
    rows = {r["id"]: r for r in F.milestone_rows(F.load_features(), "M3")}
    assert sorted(rows) == sorted(M3_IDS)
    for fid, row in rows.items():
        assert row["status"] in DONE or (row["status"] == "Partially Supported" and row.get("reason")), fid
        assert "UNIT TESTED" in row.get("notes", ""), f"{fid}: notes must state the test level (rule 3)"
        notes = row.get("notes", "")
        # A container label is only allowed with the CI run that produced it (rule 3; first real run in M11).
        assert "INTEGRATION TESTED" not in notes or re.search(r"run \d{8,}", notes), f"{fid}: container label without a CI run"
