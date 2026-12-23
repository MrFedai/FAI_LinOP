"""`linop clean` (v4.1.2 #202, K-202 / K-202b): keep the newest 20 runs and the ones rollback / resume need.

tmp_path only: the state folder is a fake one, nothing real is touched.
"""

from __future__ import annotations

import io
import json

from fai_linop.core.errors import ExitCode
from fai_linop.recovery.clean import KEEP, find_stale, hint, run_clean
from fai_linop.ui.menu import ConsoleUI
from helpers import output


def make_run(paths, number: int, *, interrupted: bool = False, changed: bool = False) -> str:
    run_id = f"202601{number:02d}-120000-{number:04x}"
    entries = [{"ts": f"2026-01-{number:02d}T12:00:00", "run": run_id, "module": "", "action": "run",
                "status": "started", "flow": "staged"}]
    if changed:
        entries.append({"ts": "t", "run": run_id, "module": "demo.x", "action": "step", "status": "completed",
                        "phase": "apply"})
    if not interrupted:
        entries.append({"ts": "t", "run": run_id, "module": "", "action": "run", "status": "completed"})
    journal = paths.journal_file(run_id)
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    (paths.backup_dir(run_id)).mkdir(exist_ok=True)
    (paths.backup_dir(run_id) / "copy").write_bytes(b"x" * 1000)
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    paths.log_file(run_id).write_text("{}\n")
    return run_id


def runs_left(paths) -> list[str]:
    return sorted(d.name for d in paths.runs_dir.iterdir() if d.name != "test-run")


def test_25_runs_leave_20_and_keep_the_interrupted_one(make_ctx, paths, console):
    ids = [make_run(paths, n, interrupted=(n == 2)) for n in range(1, 26)]
    ctx = make_ctx()
    code = run_clean(ctx, ConsoleUI(ctx.log, stream=io.StringIO("y\n")))
    left = runs_left(paths)
    assert code == ExitCode.OK
    assert ids[1] in left  # the interrupted run (resume) stays although it is old
    assert set(ids[5:]) <= set(left)  # the newest 20
    assert ids[0] not in left and ids[2] not in left and not paths.log_file(ids[0]).exists()
    assert len(left) == 21  # 20 newest + the interrupted one (the newest rollbackable run is among the newest 20)
    text = output(console)
    assert ids[0] in text and "Old runs" in text and ids[1] not in text  # the list names what goes, only that


def test_the_newest_rollbackable_run_is_never_deleted(make_ctx, paths):
    ids = [make_run(paths, n, changed=(n == 1)) for n in range(1, 26)]
    ctx = make_ctx()
    names = [s.id for s in find_stale(paths, ctx.journal.run_id)]
    assert ids[0] not in names and ids[1] in names


def test_an_unfinished_rollback_is_kept_with_what_it_says(make_ctx, paths):
    """v4.5.0 V6: deleting it would lose what is left to undo and the protection of files changed since."""
    ids = [make_run(paths, n, changed=(n == 1)) for n in range(1, 26)]
    entries = [
        {"ts": "t", "module": "", "action": "run", "status": "started", "flow": "rollback", "target": ids[0]},
        {"ts": "t", "module": "demo.x", "action": "module", "status": "failed", "phase": "rollback"},
        {"ts": "t", "module": "", "action": "run", "status": "failed"}]
    paths.journal_file(ids[2]).write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    names = [s.id for s in find_stale(paths, make_ctx().journal.run_id)]
    assert ids[0] not in names and ids[2] not in names and ids[1] in names


def test_answering_no_deletes_nothing(make_ctx, paths):
    for n in range(1, 26):
        make_run(paths, n)
    ctx = make_ctx()
    before = runs_left(paths)
    for answer in ("n\n", "\n"):  # the default is no
        run_clean(ctx, ConsoleUI(ctx.log, stream=io.StringIO(answer)))
    assert runs_left(paths) == before


def test_dry_run_only_lists(make_ctx, paths, console):
    for n in range(1, 26):
        make_run(paths, n)
    ctx = make_ctx(dry_run=True)
    before = runs_left(paths)
    run_clean(ctx, ConsoleUI(ctx.log, stream=io.StringIO("y\n")))
    assert runs_left(paths) == before and "Dry run" in output(console)


def test_nothing_to_clean_within_the_limit(make_ctx, paths, console):
    for n in range(1, KEEP + 1):
        make_run(paths, n)
    ctx = make_ctx()
    assert run_clean(ctx, ConsoleUI(ctx.log, stream=io.StringIO(""))) == ExitCode.OK
    assert "Nothing to clean" in output(console) and len(runs_left(paths)) == KEEP


def test_the_dim_hint_shows_with_21_runs_and_not_with_20(make_ctx, paths, console):
    for n in range(1, KEEP + 1):
        make_run(paths, n)
    ctx = make_ctx()
    hint(ctx)
    assert "linop clean" not in output(console)
    make_run(paths, KEEP + 1)
    hint(ctx)
    assert "linop clean frees" in output(console) and " MB" in output(console)
