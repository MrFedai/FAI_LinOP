"""M6a registry gate (D36): the 49 rows are Implemented / Tested or reasoned, claimed by registered modules, owner
decisions Q1 / Q2 recorded, CFG-016 closed — and `linop plan` shows the desktop and display modules (dry run)."""

from __future__ import annotations

import pytest

from fai_linop.cli import main
from fai_linop.core import features as F
from fai_linop.core.registry import default_registry
from fai_linop.core.runner import FakeRunner
from helpers import output
from sysroot import SysRoot, build_edid, dtd
from test_display import MutterBus
from test_gnome import Dconf

M6A_IDS = (
    "CFG-014 CFG-015 CFG-017 CFG-018 CFG-019 CFG-020 CFG-021 CFG-022 CFG-023 CFG-024 CFG-025 CFG-026 CFG-027 "
    "CFG-028 CFG-029 CFG-030 CFG-031 CFG-032 DSK-001 DSK-003 DSK-004 DSK-005 DSK-006 DSK-007 DSK-008 DSK-009 "
    "DSK-010 DSK-011 DSK-012 DSK-013 DSK-014 DSK-015 DSK-016 DSK-017 DSK-018 DSK-019 DSK-020 DSK-021 DSK-022 "
    "DSK-023 DSK-024 DSK-025 DSP-002 DSP-003 DSP-004 DSP-005 DSP-006 DSP-009 DSP-010"
).split()
DONE = ("Implemented", "Tested", "Verified")
NOT_CLAIMED = {"DSK-005", "DSK-025"}  # Deferred (D24) / Removed (D25): no module implements them


@pytest.fixture(scope="module")
def rows():
    return {r["id"]: r for r in F.load_features()}


def test_m6a_has_the_49_roadmap_rows(rows):
    assert len(M6A_IDS) == 49
    assert sorted(fid for fid, r in rows.items() if r["milestone"] == "M6a") == sorted(M6A_IDS)


@pytest.mark.parametrize("fid", M6A_IDS)
def test_m6a_row_is_done_or_reasoned(rows, fid):
    row = rows[fid]
    text = row.get("notes", "") + row.get("reason", "")
    if row["status"] in ("Deferred", "Removed", "Unsupported"):
        assert row.get("reason") and row.get("replacement"), fid
        return
    if row["status"] == "Partially Supported":
        assert row.get("reason"), fid
    else:
        assert row["status"] in DONE, f"{fid} is {row['status']}"
    assert "UNIT TESTED (M6a)" in text, fid
    if "VM / native" in row["tests"] or "native on the owner" in row["tests"]:
        assert "NOT TESTED" in text, f"{fid}: desktop / hardware behaviour must be labelled NOT TESTED (rule 3)"


def test_registered_modules_claim_the_m6a_rows(rows):
    claimed = {fid for m in default_registry().all_modules() for fid in m.features}  # deferred too (D38 e)
    assert set(M6A_IDS) - NOT_CLAIMED <= claimed
    assert claimed <= set(rows)


def test_owner_decisions_and_carried_rows(rows):
    for fid, decision in (("DSK-018", "owner q1"), ("DSP-010", "owner q1"), ("DSK-007", "owner q1"),
                          ("CFG-032", "owner q2")):
        assert decision in rows[fid]["notes"].lower(), fid
    cfg016 = rows["CFG-016"]  # Partial "-> M6a" since M5: closed by the GNOME module
    assert cfg016["status"] == "Tested" and "UNIT TESTED (M6a)" in cfg016["notes"]
    assert "UNIT TESTED (M5)" in cfg016["notes"]  # the M5 gate still finds its label
    assert rows["DSK-002"]["status"] == "Tested" and "UNIT TESTED (M6a)" in rows["DSK-002"]["notes"]
    assert rows["DSP-001"]["status"] == "Tested" and "UNIT TESTED (M2)" in rows["DSP-001"]["notes"]


# ------------------------------------------------------------------ `linop plan` (dry run) shows the modules
GNOME_WAYLAND = {"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0",
                 "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}
PROFILE = '[modules]\n"desktop.gnome" = true\n"desktop.hyprland" = true\n"display.monitors" = true\n'


def test_linop_plan_shows_gnome_without_the_deferred_modules(console, tmp_path, paths):
    """D38 e (v4.1.0): the profile still enables desktop.hyprland and display.monitors; both are deferred, so the
    plan shows GNOME only — the old keys load without error and are ignored (no mode change planned)."""
    sr = SysRoot(tmp_path / "root").os_release("arch").basics().nvme("0")
    panel = dtd(26850, 1920, 160, 1080, 31)
    sr.connector("card1-eDP-1", edid=build_edid(vendor="AUO", product=0x9A9F, serial=0, serial_text="",
                                                 name="AUO panel", dtds=[panel]))
    sr.connector("card1-HDMI-A-1", edid=build_edid(vendor="SAM", product=0x7255, serial=0, serial_text="HNAW600123",
                                                    name="Odyssey", dtds=[panel]))
    runner = FakeRunner(programs={"pacman": "/usr/bin/pacman", "dconf": "/usr/bin/dconf",
                                  "gsettings": "/usr/bin/gsettings", "systemd-detect-virt": "/usr/bin/sdv"})
    runner.on(["systemd-detect-virt"], prefix=True, stdout="none\n", returncode=1)
    bus = MutterBus.owner()
    bus.attach(runner)
    dconf = Dconf()
    dconf.attach(runner)
    paths.default_profile.parent.mkdir(parents=True, exist_ok=True)
    paths.default_profile.write_text(PROFILE)
    code = main(["plan"], console=console, runner=runner, system="Linux", euid=1000, root=sr.path, env=GNOME_WAYLAND,
                machine="x86_64")
    text = output(console)
    assert code == 0, text
    assert "GNOME settings" in text and "Load gno.conf into dconf" in text  # no repository folder (v4.1.1 406)
    assert "2560x1600@60 → 2560x1600@165" not in text and "hyprland.conf" not in text  # deferred (D38 e)
    assert runner.executed_mutating == [] and bus.applied == [] and dconf.loads == []
    assert "Dry run: nothing was changed." in text
