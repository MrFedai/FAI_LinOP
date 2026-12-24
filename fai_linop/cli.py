"""`linop` command line (D1, D21, D30, D34b/c): argparse + rich.

    linop [--dry-run]     overview screen: tick modules, one summary, one confirmation (D39)
    linop -m NAME         one module only (`-m list`: names / numbers), e.g. `linop -m gnome --dry-run`
    linop menu            numbered main menu: pick one section
    linop plan            dry run of the saved profile: what would change, nothing written
    linop apply [--yes]   batch flow from the saved profile, one confirmation
    linop check           read-only compatibility report (= --check), incl. the D35 dependency preview
    linop dotfiles deploy|diff|capture [NAME ...]   dotfile manager (D10, D11); --dry-run writes nothing
    linop runs            journaled runs: id, date, modules, status (M10)
    linop rollback [RUN]  undo a run from its journal + verified backups (D6); packages are never claimed undone
    linop resume [RUN]    continue an interrupted run from its journal (`linop apply` does it by itself)
    linop reset [--confirm CLEAN]   Smart Factory Reset (D19): explicit plan, backup first, typed confirmation
    linop --version
"""

from __future__ import annotations

import argparse
import getpass
import os
import platform
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TextIO

from rich.console import Console
from rich.table import Table

from fai_linop import DISPLAY_NAME, __version__
from fai_linop.core.backup import BackupStore
from fai_linop.core.errors import ExitCode, LinopError
from fai_linop.core.flow import BatchFlow, OverviewFlow, StagedFlow
from fai_linop.core.journal import Journal
from fai_linop.core.log import FULL_DIFF_HINT, RunLog
from fai_linop.core.module import Context, Module
from fai_linop.core.paths import root_facts
from fai_linop.core.preflight import Preflight, ensure_linux, network_hosts, refuse_root
from fai_linop.core.profile import Profile
from fai_linop.core.registry import Registry, default_registry
from fai_linop.core.runner import CommandRunner, RealRunner, os_reason
from fai_linop.core.state import Paths, RunLock, new_run_id
from fai_linop.detect.system import SystemInfo, detect_system
from fai_linop.dotfiles import capture as dot_capture
from fai_linop.dotfiles import deploy as dot_deploy
from fai_linop.dotfiles.diff import home_path
from fai_linop.package.mapping import Catalog
from fai_linop.recovery import commands as recovery
from fai_linop.recovery.clean import hint as clean_hint
from fai_linop.recovery.clean import run_clean
from fai_linop.recovery.reset import WORD as RESET_WORD
from fai_linop.recovery.snapshot import take_snapshot
from fai_linop.require.resolver import FONT_CHAINS, Resolver, SystemProbe, dotfiles_for_profile, home_of, summary
from fai_linop.security.dashboard import show_dashboard, show_summary
from fai_linop.security.tools import load_categories
from fai_linop.ui.evidence import report_text, write_report
from fai_linop.ui.menu import ConsoleUI, run_menu
from fai_linop.ui.overview import overview
from fai_linop.ui.report import Reporter

# Commands whose run is journaled (D6: always). "install" = the bare `linop` and `linop -m`: without it `linop runs`,
# rollback and resume do not know those runs (native test 2026-12-24, v1.0.0).
MUTATING_COMMANDS = ("install", "menu", "apply", "dotfiles", "rollback", "resume", "reset")
REPO_ROOT = dot_deploy.REPO_ROOT  # configs/ live here (D11); unit tests point capture at a tmp_path copy
SYSTEM_ROOT = Path("/")  # detection reads /etc, /proc, /sys under this root (unit tests point it at tmp_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linop",
        description=f"{DISPLAY_NAME} — cross-distribution Linux configuration and installation framework.",
    )
    parser.add_argument("--version", action="version", version=f"{DISPLAY_NAME} {__version__}")
    parser.add_argument("--dry-run", action="store_true",
                        help="walk the modules and show what would change, write nothing (`linop plan` = saved profile)")
    parser.add_argument("--check", action="store_true", help="read-only compatibility report (same as `linop check`)")
    parser.add_argument("-v", "--verbose", action="store_true", help="details: package names, full tables")
    parser.add_argument("--profile", type=Path, help="profile TOML (default: ~/.config/linop/profile.toml)")
    parser.add_argument("-m", "--module", metavar="NAME",
                        help="run only this module (id, short name or number; `-m list` shows them), e.g. -m gnome")
    # `-v` also after the command (`linop check -v`); SUPPRESS keeps a global `-v` when it is not repeated
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="store_true", default=argparse.SUPPRESS,
                        help="details: package names, full tables")
    sub = parser.add_subparsers(dest="command", metavar="command")
    sub.add_parser("install", parents=[common],
                   help="overview screen: tick modules, one summary, one confirmation (default, D39)")
    sub.add_parser("menu", parents=[common], help="numbered main menu: pick one section")
    sub.add_parser("plan", parents=[common], help="dry run of the saved profile")
    apply = sub.add_parser("apply", parents=[common], help="apply the saved profile (one confirmation)")
    apply.add_argument("-y", "--yes", action="store_true", help="do not ask for the confirmation")
    check = sub.add_parser("check", parents=[common], help="read-only compatibility report")
    check.add_argument("--report", action="store_true", help="also save a text report without personal data "
                       "(~/.local/state/linop/reports; with --dry-run it is only printed)")
    dot = sub.add_parser("dotfiles", parents=[common], help="dotfile manager: deploy, diff, capture (D10, D11)")
    actions = dot.add_subparsers(dest="dotfiles_action", metavar="action", required=True)
    names_help = f"dotfiles ({', '.join(dot_deploy.FILE_DOTFILES)}); default: the ones your profile selects"
    for action, text in (
        ("deploy", "repo -> home: D18 substitutions, diff shown, backup + journal before any overwrite"),
        ("diff", "show repo (rendered) vs live differences, read-only"),
        ("capture", "live -> repo configs/ after a diff and one confirmation (never automatic, D11)"),
    ):
        p = actions.add_parser(action, parents=[common], help=text)
        p.add_argument("names", nargs="*", metavar="NAME", help=names_help)
        if action != "diff":
            p.add_argument("-y", "--yes", action="store_true", help="do not ask for the confirmation")
    sub.add_parser("runs", parents=[common], help="list journaled runs: id, date, modules, status")
    for name, text in (("rollback", "undo a run (default: the newest that changed something) from its journal"),
                       ("resume", "continue an interrupted run (default: the newest, when it was interrupted)")):
        p = sub.add_parser(name, parents=[common], help=text)
        p.add_argument("run_id", nargs="?", metavar="RUN", help="run id (see `linop runs`)")
        p.add_argument("-y", "--yes", action="store_true", help="do not ask for the confirmation")
    clean = sub.add_parser("clean", parents=[common], help="delete old runs (the 20 newest and any run rollback / "
                           "resume needs stay): lists them, one [y/N]")
    clean.add_argument("-y", "--yes", action="store_true", help="do not ask for the confirmation")
    reset = sub.add_parser("reset", parents=[common], help="Smart Factory Reset (D19): backup first, typed confirmation")
    reset.add_argument("--confirm", metavar="WORD", help=f"the typed confirmation without a terminal: {RESET_WORD}")
    return parser


def resolve_command(args: argparse.Namespace) -> tuple[str, bool]:
    """(command, dry_run). ``--check`` wins; no command = ``install`` (the overview screen, D39; no menu first);
    ``--dry-run`` keeps the overview screen and turns ``apply`` into ``plan``."""
    command = args.command or "install"
    if args.check or command == "check":
        return "check", True
    if command == "plan" or (args.dry_run and args.command == "apply"):
        return "plan", True
    return command, bool(args.dry_run)


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner | None = None,
    registry: Registry | None = None,
    console: Console | None = None,
    stdin: TextIO | None = None,
    env: Mapping[str, str] | None = None,
    system: str | None = None,
    euid: int | None = None,
    preflight: Preflight | None = None,
    root: Path | None = None,
    machine: str | None = None,
) -> int:
    """Entry point of `linop` and `python3 main.py`. Keyword arguments are injection points for tests."""
    console = console or Console(highlight=False)
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:  # --help / --version / usage error
        return int(exc.code or 0) if not isinstance(exc.code, str) else ExitCode.USAGE

    try:
        ensure_linux(system)  # D31
        refuse_root(euid)  # D15
    except LinopError as exc:
        console.print(f"[bold red]{exc}[/]")
        return int(exc.exit_code)

    command, dry_run = resolve_command(args)
    paths = Paths.from_env(env)
    paths.secure()  # journals, logs, backups: owner-only, also those older versions left 0755 (v4.1.1 301)
    run_id = new_run_id()
    log = RunLog(console, paths.log_file(run_id), verbose=args.verbose, run_id=run_id)
    log.record("info", "start", argv=list(argv if argv is not None else sys.argv[1:]), command=command,
               dry_run=dry_run, version=__version__)
    if runner is None:
        runner = RealRunner(dry_run=dry_run, log=log)
    else:
        runner.dry_run, runner.log = dry_run, log
    registry = registry if registry is not None else default_registry()
    deferred = pick_deferred(registry, args.module) if command == "install" and args.module else None
    if deferred is not None:  # D38 e: only the reason — no profile, no detection, no command runs
        log.warning(f"{deferred[0].title} ({deferred[0].id}): deferred (D38): {deferred[1]}")
        log.close()
        return int(ExitCode.OK)
    journal = Journal(
        paths.journal_file(run_id) if command in MUTATING_COMMANDS else None,
        run_id=run_id, dry_run=dry_run, masker=log.masker,
    )
    try:
        profile = Profile.load(args.profile or paths.default_profile)
        # deferred modules (D38 e) count as known: their saved answers are read, ignored and kept
        problems = profile.validate(known_modules=[m.id for m in registry.all_modules()],
                                    known_packages=Catalog.load().packages)
        if problems:
            for p in problems:
                log.error(f"profile {profile.path}: {p}")
            return int(ExitCode.FAILURE)
        # read-only detection (M2): header, `check`, and facts for the modules' validate()
        info = detect_system(runner, root=root if root is not None else SYSTEM_ROOT,
                             env=env if env is not None else os.environ, machine=machine)
        ctx = Context(
            runner=runner, profile=profile, journal=journal, log=log, paths=paths,
            backup=BackupStore(paths.backup_dir(run_id), runner, dry_run=dry_run),
            facts={"system": info, **root_facts(root)}, dry_run=dry_run, verbose=args.verbose,
        )
        ui = ConsoleUI(log, stream=stdin)
        preflight = preflight or Preflight(
            runner, log, hosts=network_hosts(info.distribution.package_id, info.distribution.family))
        if command == "check":
            code = run_check(ctx, registry)
            return save_report(ctx, registry, write=not args.dry_run) if getattr(args, "report", False) else code
        if command == "dotfiles":
            return run_dotfiles(ctx, args, ui)
        if command == "runs":
            return recovery.show_runs(ctx)
        if command == "rollback":
            return recovery.run_rollback(ctx, registry, ui, args.run_id, yes=args.yes)
        if command == "resume":
            return recovery.run_resume(ctx, registry, ui, preflight, args.run_id, yes=args.yes)
        if command == "clean":
            with RunLock(paths.lock_file):
                return run_clean(ctx, ui, yes=args.yes)
        if command == "reset":
            interactive = stdin is not None or sys.stdin.isatty()
            return recovery.run_reset(ctx, ui, confirm=args.confirm, interactive=interactive)
        if info.virtualisation.live and command not in ("menu", "install"):  # the system header warns itself
            log.warning("Live system detected: every change is lost at the next reboot.")  # SYS-005
        if not len(registry):
            log.warning("No modules are available in this build yet (core foundation only).")
        if command == "plan":
            outcome = BatchFlow(ctx, ui, preflight).run(registry.flow())
            return int(outcome.exit_code)
        if command == "apply":
            clean_hint(ctx)
            point = recovery.interrupted_point(ctx)  # REC-009: a re-run continues an interrupted run
            if point is not None:
                log.warning(f"Resuming: {point.describe()}")
            with RunLock(paths.lock_file):
                outcome = BatchFlow(ctx, ui, preflight, snapshot=take_snapshot, resume=point).run(
                    registry.flow(), yes=args.yes)
            return int(outcome.exit_code)
        # menu: system header (SYS-014), then the staged flow, one module at a time (D30)
        reporter = Reporter(log)
        reporter.header()
        reporter.system_header(info)
        clean_hint(ctx)
        point = recovery.interrupted_point(ctx)
        if point is not None:
            log.warning(f"{point.describe()} — `linop resume` (or menu 9) continues it.")
        staged = StagedFlow(ctx, ui, preflight, snapshot=take_snapshot)

        def run_modules(modules: list[Module]) -> int:
            if dry_run:
                return int(staged.run(modules).exit_code)
            with RunLock(paths.lock_file):
                return int(staged.run(modules).exit_code)

        if command == "install":
            if args.module:
                picked = pick_modules(registry, args.module)
                if picked is None:
                    show_modules(console, registry)
                    return int(ExitCode.OK if args.module == "list" else ExitCode.USAGE)
                return run_modules(picked)
            # D39: interactive `linop` = the overview screen; it opens before the lock (held only while the flow runs)
            selection = overview(ctx, ui, registry.flow())
            ov_flow = OverviewFlow(ctx, ui, preflight, snapshot=take_snapshot)
            if dry_run:
                return int(ov_flow.run(registry.flow(), selection).exit_code)
            with RunLock(paths.lock_file):
                return int(ov_flow.run(registry.flow(), selection).exit_code)
        return run_menu(ui, registry, run_modules=run_modules, run_check=lambda: run_check(ctx, registry),
                        run_recovery=lambda: recovery.run_recovery_menu(ctx, registry, ui, preflight))
    except LinopError as exc:
        log.error(str(exc))
        return int(exc.exit_code)
    except OSError as exc:  # read-only folder, full disk outside a module: one clear line, no traceback (v4.1.1 303)
        log.error(os_reason(exc))
        return int(ExitCode.FAILURE)
    except (KeyboardInterrupt, EOFError):
        recovery.mark_aborted(journal)
        log.warning("Aborted.")
        return int(ExitCode.ABORTED)
    finally:
        journal.close()
        log.close()


# `-m` names that read better than the id's last part (which would be "install", "manager", two "gnome", …)
SHORT_NAMES = {
    "apps.install": "apps", "fonts.manager": "fonts", "desktop.gnome": "gnome", "debloat.gnome": "debloat",
    "debloat.review": "review", "gaming.setup": "gaming", "gaming.drivers": "drivers", "optimize.steps": "optimize",
    "optimize.cleanup": "cleanup", "security.tools": "security", "terminal.gnome_terminal": "gnome-terminal",
    "hardware.drivers": "missing-drivers",  # "drivers" stays the deferred gaming.drivers (prints its D38 reason)
}


def module_names(registry: Registry) -> list[tuple[int, Module, str]]:
    """(number, module, short name) in execution order; short name = SHORT_NAMES, else the id's last part when
    unique, else the full id."""
    mods = registry.modules()
    tails = [SHORT_NAMES.get(m.id, m.id.split(".")[-1]) for m in mods]
    return [(i, m, t if tails.count(t) == 1 else m.id) for i, (m, t) in enumerate(zip(mods, tails), 1)]


def pick_modules(registry: Registry, name: str) -> list[Module] | None:
    """``-m NAME`` (owner 2026-11-30: test one module at a time): an id, a unique short name, a number from
    ``-m list`` or a choice group (``terminal``, ``shell``). A member of a choice group brings its group, so the
    numbered pick still appears. None = unknown / ambiguous / ``list`` (the caller prints the list)."""
    name = name.strip().lower()
    rows = module_names(registry)
    hits: list[Module] = []
    for number, module, short in rows:
        if name in (module.id, short, str(number)):
            hits = [module]
            break
    if not hits:
        hits = [m for m in registry.modules() if m.choice_group == name]
    if not hits:
        return None
    group = hits[0].choice_group
    if group:
        hits = [m for m in registry.modules() if m.choice_group == group]
    return hits


def pick_deferred(registry: Registry, name: str) -> tuple[Module, str] | None:
    """``-m NAME`` for a deferred module (D38 e): its id or short name (SHORT_NAMES, else the id's last part) ->
    (module, reason). Numbers never match: ``-m list`` does not number deferred modules. An active module wins."""
    name = name.strip().lower()
    if pick_modules(registry, name) is not None:
        return None
    for module, reason in registry.deferred():
        if name in (module.id, SHORT_NAMES.get(module.id, module.id.split(".")[-1])):
            return module, reason
    return None


def show_modules(console: Console, registry: Registry) -> None:
    table = Table(title="Modules (linop -m NAME or number; --dry-run changes nothing)")
    for column in ("#", "Name", "Module", "Title"):
        table.add_column(column)
    for number, module, short in module_names(registry):
        table.add_row(str(number), short, module.id, module.title)
    console.print(table)
    console.print("Choice groups: terminal, shell (one numbered pick).")


def run_check(ctx: Context, registry: Registry) -> int:
    """Read-only compatibility report (SYS-019, brief §8): detection, support level, module availability.

    Prints a report on every Linux system, unknown ones included (D34j); exit code 0 unless detection is
    impossible, which it never is (each detector degrades to "unknown").
    """
    log = ctx.log
    reporter = Reporter(log)
    reporter.header()
    info: SystemInfo = ctx.facts["system"]
    reporter.compatibility(info, ctx.verbose)
    dependency_preview(ctx)
    security_check(ctx)
    log.debug(f"Python: {platform.python_version()}")
    log.debug(f"User: {os.environ.get('USER', '?')} (uid {os.getuid()})")
    log.info(f"Profile: {ctx.profile.path} ({'found' if ctx.profile.exists else 'not created yet'})")
    log.debug(f"State: {ctx.paths.state_dir}")
    if not len(registry):
        log.info("Modules: none registered in this build yet.")
        return int(ExitCode.OK)
    for module in registry.modules():
        problems = module.validate(ctx, module.default_answers(ctx))
        if any(p.blocking for p in problems):
            log.warning(f"{module.title}: unsupported here — " + "; ".join(p.message for p in problems))
        elif problems:
            log.info(f"{module.title}: available with warnings — " + "; ".join(p.message for p in problems))
        else:
            log.success(f"{module.title}: available")
    deferred = ", ".join(m.id for m, _ in registry.deferred())
    if deferred:
        log.info(f"Deferred (D38), out of the flow: {deferred}")
    return int(ExitCode.OK)


def save_report(ctx: Context, registry: Registry, *, write: bool) -> int:
    """`linop check --report` (V23): the report file is the only thing written; a dry run prints the text."""
    text = report_text(ctx, registry, root=Path(ctx.facts.get("system.root", SYSTEM_ROOT)))
    if not write:
        ctx.log.console.print(text, markup=False, highlight=False, soft_wrap=True, end="")
        return int(ExitCode.OK)
    try:
        path = write_report(text, ctx.paths.reports_dir)
    except OSError as exc:
        ctx.log.error(f"the report could not be written: {os_reason(exc)}")
        return int(ExitCode.FAILURE)
    ctx.log.info(f"Report: {home_path(path)}")
    return int(ExitCode.OK)


def security_check(ctx: Context) -> None:
    """SEC-020: read-only security state (no sudo, nothing changed); -v adds the tools dashboard (SEC-002)."""
    show_summary(ctx)
    info: SystemInfo = ctx.facts["system"]
    if ctx.verbose and info.distribution.family is not None:
        show_dashboard(ctx, load_categories())


def dependency_preview(ctx: Context) -> None:
    """D35 preview for `linop check` (SYS-019): how each dependency of the profile's dotfiles is satisfied here.

    Read-only (fc-list / PATH / folders). Short by default: totals + every line that is not plainly native;
    -v adds the native and already-present lines (D30). Never silent: unsupported lines are warnings.
    """
    log = ctx.log
    info: SystemInfo = ctx.facts["system"]
    dist = info.distribution
    if dist.family is None:
        log.info("Configuration dependencies (D35): skipped — unknown distribution family, no package mapping column.")
        return
    profile = ctx.profile
    resolver = Resolver.for_family(
        dist.family, dist.id,
        fonts={chain: profile.setting("fonts", chain) for chain in FONT_CHAINS},
        version=dist.version_id or None,
        flatpak_fallback=profile.setting("packages", "flatpak_fallback"),
        probe=SystemProbe(ctx.runner, home=home_of(), root=SYSTEM_ROOT),
    )
    rows = resolver.resolve_all(resolver.table.for_dotfiles(dotfiles_for_profile(profile)))
    counts = ", ".join(f"{n} {path}" for path, n in summary(rows).items() if n)
    log.info(f"Configuration dependencies (D35, {resolver.distro} mapping): {counts or 'none for this profile'}")
    for row in rows:
        if row.present or row.path == "native":
            log.debug(f"  {row.line}")
        elif row.path == "unsupported":
            log.warning(f"  {row.line}")
        else:
            log.info(f"  {row.line}")


def run_dotfiles(ctx: Context, args: argparse.Namespace, ui: ConsoleUI) -> int:
    """`linop dotfiles deploy|diff|capture` (D10, D11, CFG-001…CFG-003)."""
    log = ctx.log
    action = args.dotfiles_action
    home = home_of()
    unknown = [n for n in args.names if n not in dot_deploy.FILE_DOTFILES]
    if unknown:
        log.error(f"unknown dotfile(s): {', '.join(unknown)} (known: {', '.join(dot_deploy.FILE_DOTFILES)}; "
                  "gno.conf is applied by the GNOME module)")
        return int(ExitCode.USAGE)
    if action == "capture":
        names = args.names or dot_capture.deployed(home)
        plan = dot_capture.plan_capture(names, home=home, repo_root=REPO_ROOT)
        question = f"Copy {{n}} live file(s) INTO the repository ({REPO_ROOT / 'configs'})?"
    else:
        names = args.names or dot_deploy.selected(ctx.profile, home)
        info: SystemInfo = ctx.facts["system"]
        inputs = dot_deploy.inputs_from(ctx.profile, user=getpass.getuser(), home=home, monitors=info.monitors)
        plan = dot_deploy.plan_deploy(names, inputs, home=home, repo_root=REPO_ROOT)
        question = "Write {n} dotfile(s) into your home folder?"
    if not names:
        log.info("No dotfiles selected (your profile selects none and no name was given).")
        return int(ExitCode.OK)
    # one line per file (v4.3.2 K-1); the full diff with -v and always in the log file (D10)
    dot_deploy.show(plan, log, verbose=ctx.verbose or action == "diff")
    pending = plan.pending
    if pending and not ctx.verbose:
        ui.detail(FULL_DIFF_HINT)
    if action == "diff" or not pending:
        if not pending:
            log.success("Dotfiles are up to date: nothing to write.")
        return int(ExitCode.OK)
    if ctx.dry_run:
        log.info(f"Dry run: {len(pending)} file(s) would be written; nothing was changed.")
        return int(ExitCode.OK)
    if not (args.yes or ui.confirm(question.format(n=len(pending)), False)):
        log.warning("Nothing written.")
        return int(ExitCode.OK)
    with RunLock(ctx.paths.lock_file):
        result = dot_deploy.write_changes(plan, journal=ctx.journal, backup=ctx.backup, dry_run=ctx.dry_run)
    for name in result.written:
        log.success(f"{name}: written")
    for message in result.messages:
        log.error(message)
    if result.failed:
        return int(ExitCode.PARTIAL if result.written else ExitCode.FAILURE)
    return int(ExitCode.OK)


if __name__ == "__main__":
    raise SystemExit(main())
