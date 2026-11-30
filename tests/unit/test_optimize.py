"""M9 optimisation (OPT-001…OPT-010): leveled catalogue with the four explanations, optimisation steps per distro,
read-only reports, cleanup without broad commands, dry run, idempotency, rollback. FakeRunner + tmp_path only."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from fai_linop.core.flow import StagedFlow
from fai_linop.core.preflight import CheckResult, Preflight
from fai_linop.core.runner import Result
from fai_linop.core.state import COMPLETED
from fai_linop.debloat.protected import PROCESSES
from fai_linop.optimize import catalog
from fai_linop.optimize.cleanup import KEEP, CleanupModule
from fai_linop.optimize.reports import memory_report
from fai_linop.optimize.steps import JOURNALD_CONTENT, JOURNALD_DROPIN, ZRAM_DROPIN, ZRAM_UNIT, StepsModule, autoenable
from fai_linop.ui.menu import ConsoleUI
from helpers import output
from m5kit import run
from m9kit import assert_no_broad, bare, m9_ctx, mutating_argvs, put, root_of, unit_states
from seckit import ids, notes

OWNER = Path(__file__).resolve().parents[2] / "profiles" / "mrfedai.toml"
STEP_ITEMS = ["trim", "journald", "power", "zram", "bluetooth", "ananicy", "update", "boot", "network", "disk", "memory"]


def steps():
    return StepsModule()


def only(*keys, module=None):
    items = STEP_ITEMS if module is None else [i.id for i in catalog.items_for(module)]
    return {k: k in keys for k in items}


# ------------------------------------------------------------------ catalogue (OPT-009)
def test_every_item_explains_what_why_risk_reversible_and_has_a_level():
    items = catalog.load()
    assert catalog.LEVELS == ("safe", "recommended", "advanced", "experimental")
    assert sorted(i.id for i in catalog.items_for("optimize.steps")) == sorted(STEP_ITEMS)
    assert [i.id for i in catalog.items_for("optimize.cleanup")] == ["orphans", "cache", "temp"]
    for item in items.values():
        for field in catalog.EXPLAIN:
            assert getattr(item, field).strip(), f"{item.id}.{field}"
        assert item.level in catalog.LEVELS
        assert item.reversible.startswith(catalog.REVERSIBLE)
        assert item.features and all(f.startswith("OPT-") for f in item.features)
        assert item.prompt.startswith(f"[{item.level.capitalize()}] ")
        if item.default:
            assert item.level in ("safe", "recommended"), item.id


def test_catalogue_validation_names_each_problem():
    good = {"module": "optimize.steps", "level": "safe", "default": True, "title": "t", "question": "q",
            "what": "w", "why": "y", "risk": "r", "reversible": "yes", "features": ["OPT-001"]}
    assert catalog.problems({"item": {"a": good}}) == []
    bad = {"item": {
        "nowhy": {**good, "why": ""},
        "level": {**good, "level": "turbo"},
        "loud": {**good, "level": "advanced", "default": True},
        "rev": {**good, "reversible": "maybe"},
    }}
    text = "\n".join(catalog.problems(bad))
    assert "item.nowhy.why: required text missing" in text
    assert "item.level.level: 'turbo'" in text
    assert "item.loud.default: only safe / recommended" in text
    assert "item.rev.reversible: must start with" in text
    with pytest.raises(catalog.CatalogError):
        catalog.parse(bad)


def test_owner_profile_defaults_are_safe_and_recommended_only(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path, profile=OWNER.read_text(encoding="utf-8"))
    on = [k for k, v in steps().default_answers(ctx).items() if v]
    assert on == ["trim", "journald", "power", "zram", "bluetooth", "boot", "disk", "memory"]
    levels = {i.id: i.level for i in catalog.load().values()}
    assert all(levels[k] in ("safe", "recommended") for k in on)
    assert "ananicy" not in on and "update" not in on
    assert CleanupModule().default_answers(ctx) == {"orphans": True, "cache": True, "temp": True}
    ctx2, _ = m9_ctx(make_ctx, tmp_path / "keep", profile="[cleanup]\norphans = false\ncache = \"keep\"\n")
    assert CleanupModule().default_answers(ctx2) == {"orphans": False, "cache": False, "temp": True}


# ------------------------------------------------------------------ TRIM (OPT-001)
def test_trim_enables_the_timer_once(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    unit_states(runner, files=("fstrim.timer",))
    plan = steps().plan(ctx, only("trim"))
    assert ids(plan) == ["trim.enable"]
    assert plan.actions[0].argv == ("systemctl", "enable", "--now", "fstrim.timer")
    assert plan.actions[0].undo == (("systemctl", "disable", "--now", "fstrim.timer"),)
    unit_states(runner, files=("fstrim.timer",), enabled=("fstrim.timer",), active=("fstrim.timer",))
    again = steps().plan(ctx, only("trim"))
    assert again.empty and "already enabled" in notes(again)


def test_trim_skips_rotational_disks_and_missing_timer(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, rotational=True)
    assert "rotational" in notes(steps().plan(ctx, only("trim")))
    ctx2, runner2 = m9_ctx(make_ctx, tmp_path / "b")
    unit_states(runner2)
    assert "unsupported here" in notes(steps().plan(ctx2, only("trim")))


# ------------------------------------------------------------------ journald (OPT-010)
def test_journald_dropin_written_with_backup_and_rolled_back(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    plan, result, _ = run(steps(), ctx, only("journald"))
    assert ids(plan) == ["journald.file", "journald.restart"] and result.status == COMPLETED
    target = str(root_of(ctx) / JOURNALD_DROPIN.lstrip("/"))
    done = mutating_argvs(runner)
    assert done[0][:4] == ("install", "-D", "-m", "0644") and done[0][-1] == target
    assert done[1] == ("systemctl", "restart", "systemd-journald")
    before = len(runner.calls)
    back = steps().rollback(ctx, ctx.journal.entries)
    undone = [bare(c.argv) for c in runner.calls[before:] if c.mutating]
    assert undone == [("rm", "-f", target), ("systemctl", "restart", "systemd-journald")]
    assert back.status == COMPLETED
    put(root_of(ctx), JOURNALD_DROPIN, JOURNALD_CONTENT)
    again = steps().plan(ctx, only("journald"))
    assert again.empty and "already in place" in notes(again)


# ------------------------------------------------------------------ power (OPT-010) per distro
@pytest.mark.parametrize("family,package,unit,install", [
    ("arch", "power-profiles-daemon", "power-profiles-daemon.service", "pacman.install"),
    ("debian", "power-profiles-daemon", "power-profiles-daemon.service", "apt.install"),
    ("fedora", "tuned", "tuned.service", "dnf.install"),
])
def test_power_profile_tool_per_distro(make_ctx, tmp_path, family, package, unit, install):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family=family)
    plan = steps().plan(ctx, only("power"))
    assert ids(plan) == [install, "power.enable"]
    assert plan.actions[0].argv[-1] == package
    assert plan.actions[1].argv == ("systemctl", "enable", "--now", unit)
    assert not mutating_argvs(runner)


def test_power_is_left_alone_next_to_tlp(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    unit_states(runner, active=("tlp.service",))
    plan = steps().plan(ctx, only("power"))
    assert plan.empty and "tlp.service already manages power" in notes(plan)


# ------------------------------------------------------------------ ananicy-cpp (OPT-005)
def test_ananicy_on_arch_and_unsupported_elsewhere(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path)
    plan = steps().plan(ctx, only("ananicy"))
    assert ids(plan) == ["pacman.install", "ananicy.enable"]
    for family in ("debian", "fedora"):
        other, runner = m9_ctx(make_ctx, tmp_path / family, family=family)
        p = steps().plan(other, only("ananicy"))
        assert p.empty and f"ananicy-cpp: unsupported on {family}" in notes(p)


# ------------------------------------------------------------------ ZRAM (OPT-003)
@pytest.mark.parametrize("family,package", [("arch", "zram-generator"), ("debian", "systemd-zram-generator"),
                                            ("fedora", "zram-generator")])
def test_zram_installs_generator_writes_linop_file_and_rolls_back(make_ctx, tmp_path, family, package):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family=family)
    plan, result, _ = run(steps(), ctx, only("zram"))
    assert [a.id.split(".")[-1] for a in plan.actions] == ["install", "file", "reload", "start"]
    assert plan.actions[0].argv[-1] == package
    assert "min(ram, 8192)" in plan.actions[1].content and plan.actions[1].path.endswith(ZRAM_DROPIN)
    before = len(runner.calls)
    back = steps().rollback(ctx, ctx.journal.entries)
    undone = [bare(c.argv) for c in runner.calls[before:] if c.mutating]
    assert undone[0][:2] == ("rm", "-f") and undone[1:] == [("systemctl", "stop", ZRAM_UNIT),
                                                             ("systemctl", "daemon-reload")]
    assert any("not rolled back (D6)" in m for m in back.messages)


def test_zram_already_active_plans_nothing(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    runner.on(["swapon", "--show=NAME", "--noheadings"], stdout="/dev/zram0\n")
    plan = steps().plan(ctx, only("zram"))
    assert plan.empty and "configured outside FAI_LinOP" in notes(plan)


# ------------------------------------------------------------------ Bluetooth (OPT-002)
@pytest.mark.parametrize("before,after", [
    ("[General]\n[Policy]\n#AutoEnable=true\n", "[General]\n[Policy]\nAutoEnable=true\n"),
    ("[Policy]\nAutoEnable=false\n", "[Policy]\nAutoEnable=true\n"),
    ("[Policy]\nReconnectAttempts=7\n", "[Policy]\nAutoEnable=true\nReconnectAttempts=7\n"),
    ("[General]\nName=x", "[General]\nName=x\n\n[Policy]\nAutoEnable=true\n"),
    ("[General]\n#AutoEnable=true\n[Policy]\n", "[General]\n#AutoEnable=true\n[Policy]\nAutoEnable=true\n"),
])
def test_autoenable_edits_only_the_policy_key(before, after):
    assert autoenable(before) == after
    assert autoenable(after) == after


def test_bluetooth_needs_an_adapter_and_backs_up_main_conf(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    put(root_of(ctx), "/etc/bluetooth/main.conf", "[Policy]\n#AutoEnable=true\n")
    assert "no adapter found" in notes(steps().plan(ctx, only("bluetooth")))
    (root_of(ctx) / "sys/class/bluetooth/hci0").mkdir(parents=True)
    plan, result, _ = run(steps(), ctx, only("bluetooth"))
    assert ids(plan) == ["bluetooth.file", "bluetooth.enable"] and "+AutoEnable=true" in plan.actions[0].diff
    entry = next(e for e in ctx.journal.entries if e["action"] == "bluetooth.file" and e["status"] == COMPLETED)
    assert entry["backup"]["original"].endswith("etc/bluetooth/main.conf") and entry["backup"]["sha256"]
    before = len(runner.calls)
    steps().rollback(ctx, ctx.journal.entries)
    undone = [bare(c.argv) for c in runner.calls[before:] if c.mutating]
    assert undone[0][0] == "install" and undone[0][-1].endswith("etc/bluetooth/main.conf")
    assert undone[1] == ("systemctl", "disable", "--now", "bluetooth.service")


# ------------------------------------------------------------------ update + reports
def test_update_is_plain_upgrade_lines(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path)
    plan = steps().plan(ctx, only("update"))
    assert ids(plan) == ["pacman.upgrade"] and not plan.actions[0].reversible
    assert "not rolled back (D6)" in notes(plan)


def test_reports_are_read_only_and_summarise(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, programs={"smartctl": "/usr/bin/smartctl"})
    runner.on(["systemd-analyze", "time", "--no-pager"],
              stdout="Startup finished in 3.1s (kernel) + 9.2s (userspace) = 12.3s\n")
    runner.on(["systemd-analyze", "blame", "--no-pager"], stdout="5.0s slow.service\n1.0s fast.service\n")
    runner.on(["ip", "-brief", "address"], stdout="lo UNKNOWN 127.0.0.1/8\nenp3s0 UP 10.0.0.2/24\n")
    runner.on(["ip", "route", "show", "default"], stdout="default via 10.0.0.1 dev enp3s0\n")
    runner.on(["getent", "hosts", "example.org"], stdout="93.184.215.14 example.org\n")
    runner.on(["lsblk", "-dn", "-o", "NAME,TYPE"], stdout="nvme0n1 disk\nzram0 disk\nloop0 loop\n")
    runner.on(["smartctl", "-H", "/dev/nvme0n1"], stdout="SMART overall-health self-assessment test result: PASSED\n")
    put(root_of(ctx), "/proc/meminfo", "MemTotal: 16384000 kB\nMemAvailable: 8192000 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n")
    plan, result, _ = run(steps(), ctx, only("boot", "network", "disk", "memory"))
    assert ids(plan) == ["report.boot", "report.network", "report.disk", "report.memory"]
    assert not plan.mutating and not mutating_argvs(runner)
    found = {e["action"]: e["findings"] for e in ctx.journal.entries if e.get("status") == COMPLETED}
    assert found["report.boot"].startswith("boot 12.3s; 0 failed unit(s); slowest: slow.service 5.0s")
    assert found["report.network"] == "1 interface(s) up, default route: yes, DNS: ok"
    assert found["report.disk"].startswith("nvme0n1: PASSED")
    assert found["report.memory"].startswith("RAM 16000 MiB, available 8000 MiB")


def test_disk_report_without_smartctl_is_reported(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path)
    plan = steps().plan(ctx, only("disk"))
    assert plan.empty and "smartctl not installed" in notes(plan)


def test_memory_report_without_meminfo(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path)
    assert memory_report(ctx)[0].startswith("/proc/meminfo not readable")


# ------------------------------------------------------------------ cleanup (OPT-004, 006, 007, 008)
def test_orphans_are_listed_protected_filtered_and_removed_by_name(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    runner.on(["pacman", "-Qdtq"], stdout="libfoo\nold-tool\nglibc\n")
    plan = CleanupModule().plan(ctx, only("orphans", module="optimize.cleanup"))
    assert ids(plan) == ["cleanup.orphans"]
    assert plan.actions[0].argv == ("pacman", "-Rs", "--noconfirm", "libfoo", "old-tool")
    text = notes(plan)
    assert "orphans found (3): libfoo old-tool glibc" in text and "protected, not removed: glibc" in text
    assert "libfoo, old-tool" in plan.actions[0].description
    assert not mutating_argvs(runner)


def test_debian_orphans_are_simulated_then_named(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian")
    runner.on(["apt-get", "-s", "autoremove"], stdout="Remv libold1 [1.0]\n")
    runner.on(["apt-get", "-s", "remove"], prefix=True, stdout="Remv libold1 [1.0]\n")
    plan = CleanupModule().plan(ctx, only("orphans", module="optimize.cleanup"))
    assert plan.actions[0].argv == ("env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "remove", "-y", "libold1")


AUTOREMOVE = "Remv libreoffice-calc [1:24.2]\nRemv rhythmbox [3.4]\nRemv fonts-noto-cjk [1:20230817]\n"


def staged(ctx, module, script: str):
    preflight = Preflight(ctx.runner, ctx.log, disk=lambda: CheckResult("disk", True, "ok"),
                          network=lambda required: CheckResult("network", True, "ok"),
                          sudo=lambda runner: CheckResult("sudo", True, "ok"), speed=None)
    return StagedFlow(ctx, ConsoleUI(ctx.log, stream=io.StringIO(script)), preflight).run([module])


def removals(runner):
    return [a for a in mutating_argvs(runner) if "remove" in a]


@pytest.mark.parametrize(("fifth", "removed"), [(None, False), ("y", True), ("", False)])
def test_staged_cleanup_asks_before_removing_orphans(make_ctx, tmp_path, console, fifth, removed):
    """v4.0.1 1.1: apt autoremove candidates (a metapackage gone -> apps / fonts) are never removed unasked."""
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian")
    runner.on(["apt-get", "-s", "autoremove"], stdout=AUTOREMOVE)
    runner.on(["apt-get", "-s", "remove"], prefix=True, stdout=AUTOREMOVE)
    script = "y\ny\nn\nn\n" + ("" if fifth is None else f"{fifth}\n")  # configure, orphans, cache, temp, remove?
    if fifth is None:  # end of input at the removal question: nothing was removed before it
        with pytest.raises(EOFError):
            staged(ctx, CleanupModule(), script)
    else:
        staged(ctx, CleanupModule(), script)
    assert "Remove the 3 package(s) listed above? (not rolled back, D6)" in output(console)
    assert bool(removals(runner)) is removed
    if removed:
        assert removals(runner) == [("env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "remove", "-y",
                                     "libreoffice-calc", "rhythmbox", "fonts-noto-cjk")]


def test_no_orphans_no_step(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    plan = CleanupModule().plan(ctx, only("orphans", module="optimize.cleanup"))
    assert plan.empty and "none found" in notes(plan)


def test_cache_keeps_recent_versions_never_scc(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, programs={"paccache": "/usr/bin/paccache"})
    runner.on(["paccache", "-dk", str(KEEP)], stdout="==> finished dry run: 4 candidates (disk space saved: 300 MiB)\n")
    plan = CleanupModule().plan(ctx, only("cache", module="optimize.cleanup"))
    assert ids(plan) == ["cleanup.cache"] and plan.actions[0].argv == ("paccache", "-rk3")
    runner.on(["paccache", "-dk", str(KEEP)], stdout="==> no candidate packages found for pruning\n")
    again = CleanupModule().plan(ctx, only("cache", module="optimize.cleanup"))
    assert again.empty and "nothing to clean" in notes(again)
    bare_ctx, _ = m9_ctx(make_ctx, tmp_path / "nocontrib")
    plan2 = CleanupModule().plan(bare_ctx, only("cache", module="optimize.cleanup"))
    assert ids(plan2) == ["pacman.install", "cleanup.cache"] and plan2.actions[0].argv[-1] == "pacman-contrib"
    for family, argv in (("debian", ("apt-get", "autoclean")), ("fedora", ("dnf", "clean", "packages"))):
        other, _ = m9_ctx(make_ctx, tmp_path / family, family=family)
        assert CleanupModule().plan(other, only("cache", module="optimize.cleanup")).actions[0].argv == argv


def test_leftovers_are_staging_folders_of_earlier_runs_only(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path)
    old = ctx.paths.runs_dir / "20261101-000000" / "staging"
    old.mkdir(parents=True)
    (ctx.paths.runs_dir / "20261101-000000" / "backup").mkdir()
    (ctx.paths.run_dir(ctx.journal.run_id) / "staging").mkdir(parents=True)
    plan = CleanupModule().plan(ctx, only("temp", module="optimize.cleanup"))
    assert plan.actions[0].argv == ("rm", "-rf", "--", str(old))
    run(CleanupModule(), ctx, only("temp", module="optimize.cleanup"))
    assert mutating_argvs(runner) == [("rm", "-rf", "--", str(old))]


# ------------------------------------------------------------------ cross-cutting
@pytest.mark.parametrize("family", ["arch", "debian", "fedora"])
def test_no_broad_destructive_command_in_any_plan(make_ctx, tmp_path, family):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family=family, programs={"paccache": "/usr/bin/paccache",
                                                                       "smartctl": "/usr/bin/smartctl"})
    unit_states(runner, files=("fstrim.timer",))
    runner.on(["pacman", "-Qdtq"], stdout="libfoo\n")
    runner.on(["apt-get", "-s", "autoremove"], stdout="Remv libfoo [1]\n")
    runner.on(["apt-get", "-s", "remove"], prefix=True, stdout="Remv libfoo [1]\n")
    runner.on(["dnf", "repoquery", "-q", "--unneeded"], prefix=True, stdout="libfoo\n")
    runner.on(["env", "LC_ALL=C", "dnf", "remove", "--assumeno"], prefix=True, returncode=1,
              stdout="Removing:\n libfoo x86_64 1 fedora 1 M\n\nTransaction Summary\n")
    (root_of(ctx) / "sys/class/bluetooth/hci0").mkdir(parents=True)
    put(root_of(ctx), "/etc/bluetooth/main.conf", "[Policy]\n")
    plans = [steps().plan(ctx, {k: True for k in STEP_ITEMS}),
             CleanupModule().plan(ctx, {"orphans": True, "cache": True, "temp": True})]
    argvs = [a.argv for p in plans for a in p.actions if a.argv]
    argvs += [u for p in plans for a in p.actions for u in getattr(a, "undo", ())]
    assert argvs and not mutating_argvs(runner)
    assert_no_broad(argvs)


def test_dry_run_changes_nothing_and_rerun_is_idempotent(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, dry_run=True)
    unit_states(runner, files=("fstrim.timer",))
    plan, result, checks = run(steps(), ctx, only("trim", "journald", "zram"))
    assert result.status == COMPLETED and checks == []
    assert not [c for c in runner.calls if c.mutating and c.executed]
    assert not (root_of(ctx) / JOURNALD_DROPIN.lstrip("/")).exists()
    # the system after a real run: timer enabled, both files in place, zram active -> nothing planned
    real, runner2 = m9_ctx(make_ctx, tmp_path / "after", installed={"zram-generator"})
    unit_states(runner2, files=("fstrim.timer",), enabled=("fstrim.timer",), active=("fstrim.timer",))
    runner2.on(["swapon", "--show=NAME", "--noheadings"], stdout="/dev/zram0\n")
    put(root_of(real), JOURNALD_DROPIN, JOURNALD_CONTENT)
    assert steps().plan(real, only("trim", "journald", "zram")).empty


def test_optimize_modules_need_no_desktop_session(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path, desktop="")
    ctx.facts[PROCESSES] = []
    for module in (steps(), CleanupModule()):
        assert not [p for p in module.validate(ctx, module.default_answers(ctx)) if p.blocking]


def test_power_rerun_plans_nothing_and_enabled_but_stopped_is_started(make_ctx, tmp_path):
    unit = "power-profiles-daemon.service"
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"power-profiles-daemon"})
    unit_states(runner, enabled=(unit,), active=(unit,))
    plan = steps().plan(ctx, only("power"))
    assert plan.empty and "already enabled and running" in notes(plan)
    unit_states(runner, enabled=(unit,))
    plan = steps().plan(ctx, only("power"))
    assert ids(plan) == ["power.start"] and plan.actions[0].undo == (("systemctl", "stop", unit),)
    runner.on(["systemctl", "is-active", "tlp.service"], respond=lambda argv: Result(argv, 0, "inactive\n"))
