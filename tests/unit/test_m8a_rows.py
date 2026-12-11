"""M8a gate (D36): the 20 SEC rows are Tested (unit) or Deferred with a reason (D38 e / h), say what was NOT tested live, are claimed by the security
modules and name files that exist; APP-004 is closed (the BlackArch-full skip)."""

from __future__ import annotations

from pathlib import Path

import pytest

from fai_linop.core import features as F
from fai_linop.core.registry import default_registry

M8A_IDS = [f"SEC-{n:03d}" for n in range(1, 21)]
LIVE_NOT_TESTED = ("SEC-012", "SEC-013", "SEC-014", "SEC-015", "SEC-016", "SEC-017", "SEC-018")


@pytest.fixture(scope="module")
def rows():
    return F.load_features()


D38_DEFERRED = [f"SEC-{n:03d}" for n in range(3, 14)]  # firewall, scan, hardening, ssh, hardened (D38 e)


def test_m8a_rows_are_tested(rows):
    m8a = F.milestone_rows(rows, "M8a")
    assert sorted(r["id"] for r in m8a) == M8A_IDS
    for row in m8a:
        if row["id"] in D38_DEFERRED:
            assert row["status"] == "Deferred", f"{row['id']} is {row['status']}"
            assert "D38" in row["reason"] and row["replacement"] == "manual", row["id"]
        elif row["id"] == "SEC-019":  # D38 h (v4.1.1): the categories live on in the application list
            assert row["status"] == "Deferred" and "D38 h" in row["reason"]
            assert "Cybersecurity" in row["replacement"]
        else:
            assert row["status"] == "Tested", f"{row['id']} is {row['status']}"
        assert "UNIT TESTED (M8a)" in row.get("notes", ""), row["id"]


def test_m8a_rows_claim_no_more_than_was_run(rows):
    """Rule 3: unit tests only — BlackArch, USBGuard, OpenSnitch and every system change say NOT TESTED."""
    by_id = {r["id"]: r for r in rows}
    for fid in LIVE_NOT_TESTED + ("SEC-001", "SEC-003", "SEC-009", "SEC-010", "SEC-011"):
        assert "NOT TESTED" in by_id[fid]["notes"], fid
    assert by_id["APP-004"]["status"] == "Tested" and not by_id["APP-004"].get("reason")
    assert "UNIT TESTED (M8a)" in by_id["APP-004"]["notes"]


def test_security_modules_claim_the_m8a_rows(rows):
    claimed: dict[str, list[str]] = {}
    for module in default_registry().all_modules():  # deferred modules still claim their rows (D38 e)
        for fid in module.features:
            claimed.setdefault(fid, []).append(module.id)
    for fid in M8A_IDS:
        assert claimed.get(fid), fid
        assert all(m.startswith("security.") for m in claimed[fid]), fid
    assert claimed["APP-004"] == ["apps.install"]


def test_m8a_module_files_exist(rows):
    root = Path(F.__file__).resolve().parents[1]
    for row in F.milestone_rows(rows, "M8a"):
        for part in row["module"].split(" + "):
            part = part.split(" (")[0]
            if part.endswith((".py", ".toml")):
                assert (root / part).is_file(), f"{row['id']}: {part}"
            elif part.endswith("/"):
                assert (root / part).is_dir(), f"{row['id']}: {part}"
