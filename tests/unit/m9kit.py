"""Test kit for the M9 modules (debloat, optimisation): the M8a security Context (fake system root + home under
tmp_path, FakeRunner answering the package queries of one family) plus detection facts (desktop, kernel, login
shell, session processes). Never the real system."""

from __future__ import annotations

from types import SimpleNamespace

from fai_linop.core.runner import FakeRunner, Result
from fai_linop.debloat.protected import LOGIN_SHELL, PROCESSES
from fai_linop.debloat.protected import ROOT as DEBLOAT_ROOT
from fai_linop.debloat.review import HOME as REVIEW_HOME
from fai_linop.optimize.base import ROOT as OPTIMIZE_ROOT
from seckit import bare, put, root_of, sec_ctx

KERNEL = "6.12.4-arch1-1"
PROGRAMS = {"systemctl": "/usr/bin/systemctl", "swapon": "/usr/bin/swapon"}
BROAD = ("-Scc", "-Qdtq", "$(", "autoremove", "reset")


def m9_ctx(make_ctx, tmp_path, *, family="arch", installed=(), programs=None, profile="", dry_run=False,
           desktop="gnome", kernel=KERNEL, rotational=False, shell="/usr/bin/zsh", processes=(), runner=None):
    progs = dict(PROGRAMS)
    progs.update(programs or {})
    ctx, runner = sec_ctx(make_ctx, tmp_path, family=family, installed=installed, programs=progs, profile=profile,
                          dry_run=dry_run, runner=runner)
    root = root_of(ctx)
    ctx.facts[DEBLOAT_ROOT] = ctx.facts[OPTIMIZE_ROOT] = str(root)
    ctx.facts[REVIEW_HOME] = str(tmp_path / "home")
    dist = ctx.facts["system"].distribution
    ctx.facts["system"] = SimpleNamespace(distribution=dist, session=SimpleNamespace(desktop=desktop),
                                          hardware=SimpleNamespace(kernel=kernel, root_rotational=rotational))
    ctx.facts[PROCESSES] = list(processes)
    ctx.facts[LOGIN_SHELL] = shell
    return ctx, runner


def unit_states(runner: FakeRunner, *, enabled=(), active=(), files=()) -> None:
    """systemctl is-enabled / is-active / list-unit-files answers for a set of units."""
    runner.on(["systemctl", "is-enabled"], prefix=True,
              respond=lambda argv: Result(argv, 0, "enabled\n" if bare(argv)[-1] in enabled else "disabled\n"))
    runner.on(["systemctl", "is-active"], prefix=True,
              respond=lambda argv: Result(argv, 0, "active\n" if bare(argv)[-1] in active else "inactive\n"))
    runner.on(["systemctl", "list-unit-files"], prefix=True,
              respond=lambda argv: Result(argv, 0, "".join(f"{u} enabled enabled\n" for u in files
                                                           if u in bare(argv))))


def mutating_argvs(runner: FakeRunner) -> list[tuple[str, ...]]:
    return [bare(c.argv) for c in runner.calls if c.mutating]


def assert_no_broad(argvs) -> None:
    for argv in argvs:
        text = " ".join(argv)
        for token in BROAD:
            assert token not in argv and token not in text, f"broad command: {text}"


__all__ = ["KERNEL", "assert_no_broad", "bare", "m9_ctx", "mutating_argvs", "put", "root_of", "unit_states"]
