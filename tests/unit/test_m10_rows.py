"""M10 gate (D36): the 13 REC rows of M10 are Tested (unit), say what was NOT tested on a real system, are claimed by
the recovery code and name files that exist; `linop runs / rollback / resume / reset` exist (D21)."""

from __future__ import annotations

from pathlib import Path

import pytest

from fai_linop.cli import build_parser
from fai_linop.core import features as F
from fai_linop.package.mapping import Catalog
from fai_linop.recovery.reset import ResetModule

# REC-016: `linop clean` (v4.1.2); REC-017: end-of-run snapshot optimize.snapshot (v4.2.0 K-1)
M10_IDS = sorted([f"REC-{n:03d}" for n in range(1, 10)] + [f"REC-{n:03d}" for n in range(12, 18)])


@pytest.fixture(scope="module")
def rows():
    return F.load_features()


def test_m10_rows_are_tested(rows):
    m10 = F.milestone_rows(rows, "M10")
    assert sorted(r["id"] for r in m10) == M10_IDS
    for row in m10:
        assert row["status"] == "Tested", f"{row['id']} is {row['status']}"
        assert "UNIT TESTED (M10)" in row.get("notes", ""), row["id"]


def test_m10_rows_claim_no_more_than_was_run(rows):
    """Rule 3: unit tests only — no snapshot, restore, rollback or reset ran on a real system."""
    for row in F.milestone_rows(rows, "M10"):
        assert "NOT TESTED" in row["notes"], row["id"]


def test_snapshot_hook_row_no_longer_partial(rows):
    row = next(r for r in rows if r["id"] == "SYS-033")
    assert row["status"] == "Tested" and "UNIT TESTED (M10)" in row["notes"] and not row.get("reason")


def test_reset_module_claims_the_reset_rows():
    assert set(ResetModule.features) == {f"REC-{n:03d}" for n in range(1, 9)}
    assert ResetModule.reversible is False  # removed packages are never reinstalled (D6)


def test_timeshift_is_mapped_in_the_recovery_group():
    pkg = Catalog.load().packages["timeshift"]
    assert "recovery" in pkg.groups


@pytest.mark.parametrize("argv", [["runs"], ["rollback"], ["rollback", "20261129-120000-abcd", "-y"],
                                  ["resume"], ["reset", "--confirm", "CLEAN"]])
def test_recovery_commands_parse(argv):
    args = build_parser().parse_args(argv)
    assert args.command == argv[0]


def test_m10_module_files_exist(rows):
    root = Path(F.__file__).resolve().parents[1]
    for row in F.milestone_rows(rows, "M10"):
        for part in row["module"].split(" + "):
            part = part.split(" (")[0]
            if part.endswith((".py", ".toml")):
                assert (root / part).is_file(), f"{row['id']}: {part}"
            elif part.endswith("/"):
                assert (root / part).is_dir(), f"{row['id']}: {part}"
