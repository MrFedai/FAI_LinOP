"""M6b gate (D36): the nine M6b rows are Tested or a reasoned Partial, their modules exist and claim them."""

from __future__ import annotations

import pytest

from fai_linop.core import features as F
from fai_linop.core.registry import default_registry

M6B_IDS = "DSK-026 DSK-027 DSK-028 DSK-029 DSK-030 DSK-031 DSP-007 DSP-008".split()
DONE = ("Implemented", "Tested", "Verified")


@pytest.fixture(scope="module")
def rows():
    return F.load_features()


def test_m6b_rows_are_done_or_reasoned_partial(rows):
    m6b = F.milestone_rows(rows, "M6b")
    assert sorted(r["id"] for r in m6b) == sorted(M6B_IDS)
    for row in m6b:
        text = row.get("notes", "") + row.get("reason", "")
        assert "UNIT TESTED (M6b)" in text, row["id"]
        if row["id"] in D38_DEFERRED:
            assert row["status"] == "Deferred" and "D38" in row["reason"], row["id"]
            assert row["replacement"] == "GNOME Settings", row["id"]
        elif row["status"] == "Partially Supported":
            assert row.get("reason"), row["id"]
        else:
            assert row["status"] in DONE, f"{row['id']} is {row['status']}"


D38_DEFERRED = ("DSP-007", "DSP-008")  # kscreen / xrandr back-ends of display.monitors (D38 e, v4.1.0)
WIRED = ("DSK-026", "DSK-027", "DSK-031", "DSP-007", "DSP-008")  # closed by the M6 wiring follow-up (#28)


def test_desktop_rows_claim_no_more_than_was_run(rows):
    """Rule 3: the rows closed by the M6 wiring are Tested at UNIT level only and say NOT TESTED for the live
    session; no reason of the old "wired after M6a" kind is left."""
    by_id = {r["id"]: r for r in rows}
    for fid in WIRED:
        row = by_id[fid]
        assert row["status"] == ("Deferred" if fid in D38_DEFERRED else "Tested"), fid
        assert "UNIT TESTED (M6" in row["notes"] and "NOT TESTED" in row["notes"], fid
        assert "after the M6a merge" not in row["notes"] + row.get("reason", ""), fid


def test_m6b_modules_claim_their_rows(rows):
    claimed = {fid for m in default_registry().all_modules() for fid in m.features}  # deferred too (D38 e)
    assert {"DSK-026", "DSK-027", "DSK-028", "DSK-029", "DSK-030", "DSK-031", "DSP-007", "DSP-008"} <= claimed
    assert claimed <= {r["id"] for r in rows}


PROFILE = '[modules]\n"desktop.kde" = true\n"desktop.xfce" = true\n"desktop.generic" = true\n'


def test_linop_plan_shows_the_new_modules(console, paths):
    """`linop plan` (dry run) on a GNOME session: KDE / XFCE say why they do not run here; nothing executes."""
    from fai_linop.cli import main
    from fai_linop.core.runner import FakeRunner
    from helpers import output

    paths.config_dir.mkdir(parents=True)
    paths.default_profile.write_text(PROFILE)
    runner = FakeRunner()
    env = {"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}
    assert main(["plan"], console=console, runner=runner, env=env, system="Linux", euid=1000) == 0
    text = output(console)
    assert "KDE Plasma: skipped — this session is GNOME, not KDE Plasma" in text  # batch asks skip_reason (v4.1.2 4)
    assert "Xfce: skipped — this session is GNOME, not Xfce" in text
    assert "has its own module (desktop.gnome)" in text
    assert runner.executed_mutating == []


def test_linop_plan_on_an_unknown_desktop_prints_manual_steps(console, paths):
    from fai_linop.cli import main
    from fai_linop.core.runner import FakeRunner
    from helpers import output

    paths.config_dir.mkdir(parents=True)
    paths.default_profile.write_text(PROFILE)
    runner = FakeRunner()
    assert main(["plan"], console=console, runner=runner, env={"XDG_CURRENT_DESKTOP": "X-Cinnamon"}, system="Linux",
                euid=1000) == 0
    text = output(console)
    assert "Shortcut Alt+W: close window" in text and "System Settings → Keyboard → Shortcuts" in text
    assert runner.executed_mutating == []


def test_m6b_module_files_exist(rows):
    from pathlib import Path

    root = Path(F.__file__).resolve().parents[1]
    for row in F.milestone_rows(rows, "M6b"):
        assert (root / row["module"]).is_file(), row["module"]
