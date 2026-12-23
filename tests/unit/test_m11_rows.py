"""M11 gate (D36, brief §11 "feature completeness"): final registry comparison, the M11 rows, an honest
compatibility matrix without empty cells, docs/TESTING.md with the owner's NATIVE checklist."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from fai_linop.core import features as F

REPO = Path(__file__).resolve().parents[2]
MATRIX = REPO / "docs" / "COMPATIBILITY_MATRIX.md"
TESTING = REPO / "docs" / "TESTING.md"
M11_IDS = ["SYS-048", "SYS-049"]
LABELS = ("UNIT TESTED", "INTEGRATION TESTED (container)", "VM TESTED", "NATIVE TESTED", "NOT TESTED", "N/A",
          "pending CI run")
CI_JOBS = {"Arch": "container arch", "Debian 13": "container debian-13", "Ubuntu 24.04": "container ubuntu-24.04",
           "Ubuntu 26.04": "container ubuntu-26.04", "Fedora": "container fedora"}


@pytest.fixture(scope="module")
def rows():
    return F.load_features()


# ------------------------------------------------------------------ registry (final comparison)
def test_m11_rows_are_implemented_and_say_what_is_pending(rows):
    m11 = F.milestone_rows(rows, "M11")
    assert sorted(r["id"] for r in m11) == M11_IDS
    for row in m11:
        assert row["status"] in ("Implemented", "Tested"), f"{row['id']} is {row['status']}"
        assert "M11" in row["notes"], row["id"]
    container = next(r for r in m11 if r["id"] == "SYS-048")
    # rule 3: the CI result is cited by run id, and what a container cannot show stays NOT TESTED
    assert "run 46255446750" in container["notes"] and "NOT TESTED" in container["notes"]
    assert "run 46262262007" in container["notes"]  # the re-run after the catalog fix
    assert "pending" not in container["notes"]


def test_every_arcon_and_v3_feature_is_still_referenced(rows):
    """ArCoN F01–F33 and every v3.1.0 FEATURE_MATRIX row (F01–F36, F22b, N1–N5) map to at least one registry row."""
    assert F.missing_references(rows) == []
    arcon_text = " ".join(str(r.get("arcon", "")) for r in rows)
    for fid in F.ARCON_IDS:
        assert re.search(rf"\b{fid}\b", arcon_text), f"ArCoN {fid} dropped"
    v3_refs = {part for r in rows for part in re.split(r"[,;/ ]+", str(r.get("v3", ""))) if part}
    for fid in F.V3_IDS:
        assert fid in v3_refs, f"v3.1.0 {fid} dropped"


def test_only_release_rows_are_still_open(rows):
    """After M11 only M12 (release docs) rows may still be Planned / Discovered."""
    open_rows = [(r["id"], r["milestone"]) for r in rows if r["status"] in ("Planned", "Discovered")]
    assert all(milestone == "M12" for _, milestone in open_rows), open_rows


def test_reasoned_statuses_keep_reason_and_replacement(rows):
    for row in rows:
        if row["status"] in ("Removed", "Deferred", "Unsupported"):
            assert row.get("reason") and row.get("replacement"), row["id"]
        if row["status"] == "Partially Supported":
            assert row.get("reason"), row["id"]


# ------------------------------------------------------------------ compatibility matrix
def table(text: str, first_header: str) -> tuple[list[str], list[list[str]]]:
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"| {first_header} |"))
    header = [c.strip() for c in lines[start].strip("|").split("|")]
    body = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        body.append([c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))])
    return header, body


def test_distro_matrix_has_no_empty_cell_and_only_rule3_labels():
    header, body = table(MATRIX.read_text(encoding="utf-8"), "Area | Registry rows | Arch")
    assert header[2:] == ["Arch", "Debian 13", "Ubuntu 24.04", "Ubuntu 26.04", "Fedora", "Derivatives"]
    assert len(body) >= 25
    for cells in body:
        assert len(cells) == len(header), cells[0]
        for column, cell in zip(header[2:], cells[2:]):
            assert cell, f"{cells[0]} / {column}: empty"
            assert cell.startswith(LABELS), f"{cells[0]} / {column}: '{cell}'"
            if "pending CI run" in cell:
                assert f"({CI_JOBS[column]})" in cell, f"{cells[0]} / {column}: wrong job name"


def test_container_cannot_claim_hardware_or_desktop():
    _, body = table(MATRIX.read_text(encoding="utf-8"), "Area | Registry rows | Arch")
    for cells in body:
        area = cells[0].lower()
        if any(word in area for word in ("gpu", "monitor", "gnome", "hyprland", "kde", "gaming", "hardened")):
            assert not any("pending CI run" in c or "INTEGRATION" in c for c in cells[2:]), cells[0]


def test_desktop_and_unit_tables_have_no_empty_cell():
    text = MATRIX.read_text(encoding="utf-8")
    for first in ("Area | GNOME (Wayland)", "Area | Registry rows | Level"):
        header, body = table(text, first)
        for cells in body:
            assert len(cells) == len(header) and all(cells), cells[0]
            assert cells[0] and cells[-1] != "—", cells[0]


def test_ci_run_is_not_claimed_before_it_exists():
    text = MATRIX.read_text(encoding="utf-8")
    assert "CI run: pending" in text or re.search(r"CI run:? #?\d+", text)
    assert "INTEGRATION TESTED (container)" not in "".join(
        line for line in text.splitlines() if line.startswith("| ") and "pending CI run" in line)


# ------------------------------------------------------------------ TESTING.md
def test_testing_doc_has_labels_local_commands_and_native_checklist():
    text = TESTING.read_text(encoding="utf-8")
    for label in ("UNIT TESTED", "INTEGRATION TESTED (container)", "VM TESTED", "NATIVE TESTED", "NOT TESTED"):
        assert f"**{label}**" in text, label
    for image in ("archlinux:latest", "debian:13", "ubuntu:24.04", "ubuntu:26.04", "fedora:latest"):
        assert image in text, image
    assert "podman" in text and "uv run pytest" in text and "container_check.py" in text
    native = text[text.index("## 3. NATIVE checklist"):text.index("## 4. VM checklist")]
    for needle in ("plan", "prefer-dark", "adw-gtk3-dark", "dotfiles diff", "check --report", "runs", "rollback",
                   "dconf-dump.ini", "no network", "--dry-run reset", "docs/PROGRESS.md", "Expected"):
        assert needle in native, needle


def test_the_required_native_steps_are_one_pass_without_deferred_or_arch_steps():
    """V24 (owner machine: Ubuntu 26.04): at most 15 numbered steps, the report first and last, none Deferred."""
    text = TESTING.read_text(encoding="utf-8")
    native = text[text.index("## 3. NATIVE checklist"):text.index("### Extra checks")]
    steps = [line for line in native.splitlines() if re.match(r"\| N\d+ \|", line)]
    assert [s.split("|")[1].strip() for s in steps] == [f"N{i}" for i in range(1, len(steps) + 1)]
    assert 10 <= len(steps) <= 15
    assert "check --report" in steps[0] and "check --report" in steps[-1]
    for word in ("Deferred", "Arch", "pacman", "Windows", "monitors.xml", "nvidia", "reboot", "gaming"):
        assert not [s for s in steps if word.lower() in s.lower()], word
    assert "postponed (owner 2026-12-23)" in text[text.index("## 4. VM checklist"):].lower()


def test_testing_doc_has_vm_checklist_for_kde_and_xfce():
    text = TESTING.read_text(encoding="utf-8")
    vm = text[text.index("## 4. VM checklist — KDE Plasma / XFCE session (D40)"):]
    for needle in ("desktop.kde", "desktop.xfce", "Expected", "rollback", "docs/PROGRESS.md"):
        assert needle in vm, needle
