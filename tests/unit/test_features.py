"""Feature registry (D36, SYS-025): no row ever drops, M1 rows done, Markdown generated and in sync."""

from __future__ import annotations

from pathlib import Path

import pytest

from fai_linop.core import features as F

REPO = Path(__file__).resolve().parents[2]
M0_IDS_FILE = REPO / "tests" / "data" / "feature_ids_m0.txt"
M1_IDS = (
    "SYS-002 SYS-003 SYS-004 SYS-013 SYS-015 SYS-016 SYS-017 SYS-018 SYS-020 SYS-021 SYS-022 SYS-023 SYS-024 "
    "SYS-025 SYS-026 SYS-027 SYS-028 SYS-029 SYS-030 SYS-031 SYS-032 SYS-033 REC-010 REC-011 "
    "SYS-053 SYS-054 "  # v4.3.0 D39: overview flow + recommended set (core / CLI)
    "SYS-055 SYS-056"  # firmware / boot / raw-disk lock (owner 2026-12-22)
).split()
DONE = ("Implemented", "Tested", "Verified")


def m0_ids() -> list[str]:
    ids: list[str] = []
    for line in M0_IDS_FILE.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            ids.extend(line.split())
    return ids


@pytest.fixture(scope="module")
def rows():
    return F.load_features()


def test_pinned_m0_ids_are_224_unique():
    ids = m0_ids()
    assert len(ids) == 224 and len(set(ids)) == 224


def test_no_row_dropped(rows):
    assert F.missing_ids(rows, m0_ids()) == []
    assert len(rows) >= 224


def test_registry_well_formed(rows):
    assert F.validate_features(rows) == []


def test_arcon_and_v3_references_kept(rows):
    assert F.missing_references(rows) == []


def test_m1_rows_are_done_or_reasoned_partial(rows):
    m1 = F.milestone_rows(rows, "M1")
    assert sorted(r["id"] for r in m1) == sorted(M1_IDS)
    for row in m1:
        if row["status"] == "Partially Supported":
            assert row.get("reason"), row["id"]
        else:
            assert row["status"] in DONE, f"{row['id']} is {row['status']}"


M2_IDS = "SYS-005 SYS-006 SYS-007 SYS-009 SYS-010 SYS-011 SYS-012 SYS-014 SYS-019 DSP-001".split()


def test_m2_rows_are_done_or_reasoned_partial(rows):
    m2 = F.milestone_rows(rows, "M2")
    assert sorted(r["id"] for r in m2) == sorted(M2_IDS)
    for row in m2:
        if row["status"] == "Partially Supported":
            assert row.get("reason"), row["id"]
        else:
            assert row["status"] in DONE, f"{row['id']} is {row['status']}"
            assert "UNIT TESTED (M2)" in row.get("notes", ""), row["id"]


M4_IDS = ("CFG-001 CFG-002 CFG-003 CFG-004 CFG-005 CFG-006 CFG-007 CFG-008 CFG-009 CFG-010 CFG-011 CFG-012 "
          "CFG-013 DSK-002").split()


def test_m4_rows_are_done_or_reasoned_partial(rows):
    m4 = F.milestone_rows(rows, "M4")
    assert sorted(r["id"] for r in m4) == sorted(M4_IDS)
    for row in m4:
        text = row.get("notes", "") + row.get("reason", "")
        assert "UNIT TESTED (M4)" in text, row["id"]
        if row["status"] == "Partially Supported":
            assert row.get("reason"), row["id"]
        else:
            assert row["status"] in DONE, f"{row['id']} is {row['status']}"


M5_IDS = ("CFG-016 TRM-001 TRM-002 TRM-003 TRM-004 TRM-005 TRM-006 TRM-007 TRM-008 TRM-009 TRM-010 TRM-011 "
          "TRM-012 TRM-013 TRM-014 TRM-015 TRM-016 TRM-017 TRM-018 TRM-019 TRM-020 TRM-021 TRM-022").split()


def test_m5_rows_are_done_or_reasoned_partial(rows):
    m5 = F.milestone_rows(rows, "M5")
    assert sorted(r["id"] for r in m5) == sorted(M5_IDS)
    for row in m5:
        text = row.get("notes", "") + row.get("reason", "")
        assert "UNIT TESTED (M5)" in text, row["id"]
        if row["status"] == "Partially Supported":
            assert row.get("reason"), row["id"]
        else:
            assert row["status"] in DONE, f"{row['id']} is {row['status']}"


def test_m5_modules_implement_their_rows(rows):
    """Every M5 row (except the GNOME dconf half of CFG-016, M6a) is claimed by a registered module."""
    from fai_linop.core.registry import default_registry

    claimed = {fid for m in default_registry().modules() for fid in m.features}
    assert set(M5_IDS) <= claimed
    assert claimed <= {r["id"] for r in rows}


def test_registry_markdown_is_generated_and_in_sync(rows):
    current = F.REGISTRY_MD.read_text(encoding="utf-8")
    assert current == F.render_registry(rows), "run: python3 -m fai_linop.core.features"
    table_rows = [line for line in current.splitlines() if line.startswith("| ") and line[2:5] in F.CATEGORIES]
    assert len(table_rows) == len(rows)


def test_render_escapes_and_puts_reason_in_notes():
    row = {k: "x" for k in F.REQUIRED} | {
        "id": "APP-999", "name": "a | b", "status": "Removed", "milestone": "M7", "notes": "n",
        "reason": "gone", "replacement": "APP-001",
    }
    text = F.render_registry([row])
    line = text.splitlines()[-1]
    assert "a \\| b" in line and line.endswith("| n Reason: gone. Replacement: APP-001. |")
    assert "Rows: **1** · statuses: Removed 1" in text and "Per milestone: M7 1" in text


def test_validate_catches_problems():
    good = {k: "x" for k in F.REQUIRED} | {"id": "SYS-900", "status": "Planned", "milestone": "M1"}
    bad = [
        good,
        dict(good),  # duplicate id
        good | {"id": "XYZ-1", "status": "Done", "milestone": "M99"},
        good | {"id": "SYS-901", "status": "Deferred"},  # no reason / replacement
        good | {"id": "SYS-902", "status": "Partially Supported"},  # no reason
        {k: v for k, v in good.items() if k != "purpose"} | {"id": "SYS-903"},
    ]
    problems = "\n".join(F.validate_features(bad))
    for expected in ("duplicate id", "malformed id", "unknown status", "unknown milestone",
                     "SYS-901: status Deferred needs a reason", "SYS-901: status Deferred needs a replacement",
                     "SYS-902: status Partially Supported needs a reason", "SYS-903: missing field 'purpose'"):
        assert expected in problems


def test_missing_ids_and_references_detect_loss(rows):
    without = [r for r in rows if r["id"] != "SYS-002"]
    assert F.missing_ids(without, m0_ids()) == ["SYS-002"]
    assert "ArCoN F02" in F.missing_references([r for r in rows if "F02" not in r.get("arcon", "")])


def test_generator_main_writes_and_checks(tmp_path, monkeypatch, capsys):
    target = tmp_path / "FEATURE_REGISTRY.md"
    monkeypatch.setattr(F, "REGISTRY_MD", target)
    assert F.main(["--check"]) == 1
    assert F.main([]) == 0 and target.exists()
    assert F.main(["--check"]) == 0
    assert F.main([]) == 0 and "unchanged" in capsys.readouterr().out
