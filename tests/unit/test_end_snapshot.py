"""v4.2.0 K-1 (owner 2026-12-12, D38 f): ``optimize.snapshot`` takes ONE snapshot of the finished system as the last
module; a Timeshift that is installed but not set up gets its first scripted run; no tool -> passed over with a
reason; not enough room for rsync -> no snapshot, reported; a dry run runs no command. FakeRunner + tmp_path only:
no real snapshot (rule 3)."""

from __future__ import annotations

import json

import pytest

from fai_linop.core.flow import ONLY_SNAPSHOT
from fai_linop.core.registry import DEFERRED, default_registry
from fai_linop.core.runner import Result
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED
from fai_linop.optimize.snapshot import FIRST_RUN, LABEL, NOT_INSTALLED, SnapshotModule
from fai_linop.recovery.snapshot import end_of_run_hint
from fai_linop.ui.report import STATUS_STYLE
from m5kit import run
from m9kit import bare, m9_ctx, mutating_argvs, put, root_of
from seckit import ids, notes

GB = 1024 ** 3
TS_NAME = "2026-12-12_10-00-00"


def ctx_for(make_ctx, tmp_path, *, programs=("timeshift",), fstype="ext4", used=20, free=100, dry_run=False,
            configured=False, snapper=False, config=None):
    ctx, runner = m9_ctx(make_ctx, tmp_path, programs={p: f"/usr/bin/{p}" for p in programs}, dry_run=dry_run)
    ctx.journal.run_id = "20261212-100000-abcd"
    runner.on(["findmnt", "-n", "-o", "FSTYPE", "/"], stdout=f"{fstype}\n")
    runner.on(["df", "-B1", "--output=used", "/"], stdout=f"Used\n{used * GB}\n")
    runner.on(["df", "-B1", "--output=avail"], prefix=True, stdout=f"Avail\n{free * GB}\n")
    runner.on(["timeshift"], prefix=True, stdout=f"Tagged snapshot '{TS_NAME}': ondemand\n")
    runner.on(["snapper"], prefix=True, stdout="7\n")
    root = root_of(ctx)
    if configured or config is not None:
        put(root, "/etc/timeshift/timeshift.json", json.dumps(config or {"btrfs_mode": "false"}))
    if snapper:
        put(root, "/etc/snapper/configs/root", "")
    return ctx, runner


def take(plan):
    return next(a for a in plan.actions if a.id == "snapshot.take")


# ------------------------------------------------------------------ place in the run
def test_last_module_after_cleanup_and_deferred_stay_out():
    flow = [m.id for m in default_registry().flow()]
    assert flow[-1] == "optimize.snapshot" and flow.index("optimize.cleanup") == len(flow) - 2
    assert not set(DEFERRED) & set(flow)  # D38 e: nothing deferred comes back with the new module
    assert "optimize.snapshot" in [m.id for m in default_registry().for_menu("optimize")]
    module = SnapshotModule()
    assert module.reversible is False and module.ask_prompt() == "Take a system snapshot?"
    assert "10–30 GB" in module.ask_detail()


# ------------------------------------------------------------------ tool choice
def test_timeshift_not_set_up_gets_its_first_scripted_run(make_ctx, tmp_path):
    ctx, runner = ctx_for(make_ctx, tmp_path)
    module = SnapshotModule()
    assert module.skip_reason(ctx) == ""
    plan = module.plan(ctx, {})
    step = take(plan)
    assert step.sudo and step.argv[:3] == ("timeshift", "--create", "--scripted")
    assert ("--comments", LABEL) == step.argv[3:5] and step.argv[-2:] == ("--tags", "O")
    assert FIRST_RUN in step.description and not step.reversible
    assert mutating_argvs(runner) == []  # planning changes nothing


def test_first_run_that_writes_its_settings_is_journaled_with_the_name(make_ctx, tmp_path):
    ctx, runner = ctx_for(make_ctx, tmp_path)

    def setup(argv):  # Timeshift's first run writes its settings file
        put(root_of(ctx), "/etc/timeshift/timeshift.json", "{}")
        return Result(argv, 0, f"Tagged snapshot '{TS_NAME}': ondemand\n")

    runner.on(["timeshift"], prefix=True, respond=setup)
    plan, result, _ = run(SnapshotModule(), ctx)
    assert result.status == COMPLETED
    assert [a for a in mutating_argvs(runner) if a[0] == "timeshift"] == [take(plan).argv]
    entry = next(e for e in ctx.journal.entries if e.get("action") == "snapshot.take" and e["status"] == COMPLETED)
    assert (entry["tool"], entry["ref"]) == ("timeshift", TS_NAME) and TS_NAME in entry["message"]
    assert end_of_run_hint(ctx.journal.entries) == f"sudo timeshift --restore --snapshot '{TS_NAME}'   (then reboot)"


def test_set_up_timeshift_and_snapper_use_their_own_tool(make_ctx, tmp_path):
    ctx, _ = ctx_for(make_ctx, tmp_path, configured=True)
    step = take(SnapshotModule().plan(ctx, {}))
    assert step.argv[0] == "timeshift" and FIRST_RUN not in step.description
    ctx, runner = ctx_for(make_ctx, tmp_path / "snapper", programs=("snapper",), fstype="btrfs", snapper=True)
    plan, result, _ = run(SnapshotModule(), ctx)
    assert take(plan).argv[:3] == ("snapper", "-c", "root") and LABEL in take(plan).argv
    assert result.status == COMPLETED and not any(a[0] == "df" for a in map(bare, (c.argv for c in runner.calls)))


def test_rsync_timeshift_is_still_planned_at_the_end(make_ctx, tmp_path):
    """K-1 v4.4.0: only the START skips a Timeshift in rsync mode; the end-of-run snapshot keeps using it."""
    ctx, runner = ctx_for(make_ctx, tmp_path, config={"btrfs_mode": "false"})
    plan = SnapshotModule().plan(ctx, {})
    assert take(plan).argv[:2] == ("timeshift", "--create") and FIRST_RUN not in take(plan).description
    assert mutating_argvs(runner) == []


def test_no_tool_passes_the_module_over_with_a_reason(make_ctx, tmp_path):
    ctx, runner = ctx_for(make_ctx, tmp_path, programs=())
    module = SnapshotModule()
    assert module.skip_reason(ctx) == NOT_INSTALLED == "Timeshift is not installed (Applications → Essential)"
    plan = module.plan(ctx, {})
    assert plan.empty and NOT_INSTALLED in notes(plan) and mutating_argvs(runner) == []


# ------------------------------------------------------------------ space, dry run, failure
def test_not_enough_room_for_rsync_takes_no_snapshot(make_ctx, tmp_path):
    ctx, runner = ctx_for(make_ctx, tmp_path, used=40, free=10)
    plan = SnapshotModule().plan(ctx, {})
    assert plan.empty and "10.0 GB free on /" in notes(plan) and "uses 40.0 GB" in notes(plan)
    assert mutating_argvs(runner) == []


def test_set_up_device_is_measured_and_btrfs_mode_is_not(make_ctx, tmp_path):
    ctx, runner = ctx_for(make_ctx, tmp_path, used=40, free=10,
                          config={"btrfs_mode": "false", "backup_device_uuid": "abcd"})
    runner.on(["findmnt", "-n", "-o", "TARGET", "--source", "UUID=abcd"], stdout="/run/timeshift/backup\n")
    assert "10.0 GB free on /run/timeshift/backup" in notes(SnapshotModule().plan(ctx, {}))
    ctx, _ = ctx_for(make_ctx, tmp_path / "b", used=40, free=10, config={"btrfs_mode": "true"})
    assert ids(SnapshotModule().plan(ctx, {})) == ["snapshot.take"]


def test_dry_run_runs_no_command(make_ctx, tmp_path):
    ctx, runner = ctx_for(make_ctx, tmp_path, dry_run=True)
    plan, result, _ = run(SnapshotModule(), ctx)
    assert result.status == COMPLETED and take(plan).argv[0] == "timeshift"
    assert [c for c in runner.calls if c.mutating] == []  # not even a recorded dry-run call
    entry = next(e for e in ctx.journal.entries if e.get("action") == "snapshot.take" and e["status"] == COMPLETED)
    assert entry["message"] == f"would take a Timeshift snapshot ({FIRST_RUN})"
    assert end_of_run_hint(ctx.journal.entries) == ""


def test_failed_timeshift_reports_its_stdout_error_in_red(make_ctx, tmp_path):
    ctx, runner = ctx_for(make_ctx, tmp_path)
    runner.on(["timeshift"], prefix=True, returncode=1, stdout="Mounted '/dev/sda2'\nE: Not enough disk space\n")
    _, result, _ = run(SnapshotModule(), ctx)
    assert result.status == FAILED and STATUS_STYLE[result.status] == "bold red"
    message = "; ".join(result.messages)
    assert "Not enough disk space" in message and "set up Timeshift once in its window" in message
    assert end_of_run_hint(ctx.journal.entries) == ""


def test_owner_profile_answers_yes_and_older_profiles_load():
    import tomllib
    from pathlib import Path

    from fai_linop.core.profile import validate_profile
    data = tomllib.loads((Path(__file__).resolve().parents[2] / "profiles" / "mrfedai.toml").read_text())
    assert data["modules"]["optimize.snapshot"] is True and validate_profile(data) == []


# ------------------------------------------------------------------ v4.5.0 V8: one snapshot when nothing else changes
def flow_run(make_ctx, tmp_path, kind, *others):
    """A run of ``others`` + ``optimize.snapshot`` through one of the three flows, with the real start-of-run hook."""
    import io

    from fai_linop.core.flow import BatchFlow, OverviewFlow, StagedFlow
    from fai_linop.recovery.snapshot import take_snapshot
    from fai_linop.ui.menu import ConsoleUI
    from test_overview_flow import preflight, selection

    ctx, runner = ctx_for(make_ctx, tmp_path, config={"btrfs_mode": "true"})
    ui = ConsoleUI(ctx.log, stream=io.StringIO("y\n" * 12))
    modules = [*others, SnapshotModule()]
    args = (ctx, ui, preflight(ctx))
    hook = {"snapshot": lambda c: take_snapshot(c, root=root_of(c))}
    if kind == "overview":
        OverviewFlow(*args, **hook).run(modules, selection(ctx, *[m.id for m in modules]))
    elif kind == "batch":
        for module in modules:
            ctx.profile.set("modules", module.id, True)
        BatchFlow(*args, **hook).run(modules, yes=True)
    else:
        StagedFlow(*args, **hook).run(modules)
    taken = [a for a in mutating_argvs(runner) if bare(a)[:2] == ("timeshift", "--create")]
    return taken, [e for e in ctx.journal.entries if e.get("action") == "snapshot"]


@pytest.mark.parametrize("kind", ["overview", "batch", "staged"])
def test_only_snapshot_selected_takes_one_snapshot(make_ctx, tmp_path, kind):
    taken, entries = flow_run(make_ctx, tmp_path, kind)
    assert len(taken) == 1
    assert [(e["status"], e["message"]) for e in entries] == [(SKIPPED, ONLY_SNAPSHOT)]


@pytest.mark.parametrize("kind", ["overview", "batch", "staged"])
def test_another_changing_module_keeps_both_snapshots(make_ctx, tmp_path, kind):
    from test_overview_flow import Step
    taken, entries = flow_run(make_ctx, tmp_path, kind, Step("alpha", []))
    assert len(taken) == 2 and [e["status"] for e in entries] == [COMPLETED]  # D6 unchanged


def test_a_module_that_changes_something_later_still_gets_its_own_snapshot(make_ctx, tmp_path):
    """``linop menu``: Snapshot picked first, then another module in the same run."""
    from fai_linop.core.flow import StagedFlow
    from fai_linop.core.module import Action, Plan
    from test_overview_flow import preflight
    ctx, runner = ctx_for(make_ctx, tmp_path)
    taken: list[str] = []
    flow = StagedFlow(ctx, None, preflight(ctx), snapshot=lambda c: taken.append("start") or True)
    own = Plan("optimize.snapshot", [Action("snapshot.take", "take", argv=("timeshift",))])
    other = Plan("alpha", [Action("a", "a", argv=("do", "a"))])
    for plan in (own, own):
        flow._prepare_once(plan)
    assert taken == []
    for plan in (other, other):
        flow._prepare_once(plan)
    assert taken == ["start"]
