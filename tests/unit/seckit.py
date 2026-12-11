"""Test kit for the M8a security modules: a Context with a fake system root and home under tmp_path, the M5
FakeRunner (package queries of one family) and helpers to read the call order. Never the real system."""

from __future__ import annotations

import io
from pathlib import Path

from rich.console import Console

from fai_linop.core.runner import FakeRunner
from fai_linop.core.paths import HOME
from fai_linop.security.base import CONFIRMED, ROOT
from m5kit import context, runner_for

PROGRAMS = {"systemctl": "/usr/bin/systemctl", "sysctl": "/usr/bin/sysctl"}


def sec_ctx(make_ctx, tmp_path, *, family="arch", programs=None, installed=(), profile="", dry_run=False,
            runner: FakeRunner | None = None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    progs = dict(PROGRAMS)
    progs.update(programs or {})
    runner = runner or runner_for(family, installed=installed, programs=progs)
    ctx = context(make_ctx, tmp_path, family=family, runner=runner, profile=profile, dry_run=dry_run)
    root, home = tmp_path / "root", tmp_path / "home"
    root.mkdir(exist_ok=True)
    home.mkdir(exist_ok=True)
    ctx.facts[ROOT] = str(root)
    ctx.facts[HOME] = str(home)
    return ctx, runner


def root_of(ctx) -> Path:
    return Path(ctx.facts[ROOT])


def put(base: Path, rel: str, text: str) -> Path:
    path = base / rel.lstrip("/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def confirm(ctx, *keys: str) -> None:
    ctx.facts.setdefault(CONFIRMED, set()).update(keys)


def bare(argv) -> tuple[str, ...]:
    return tuple(argv[2:]) if tuple(argv[:2]) == ("sudo", "--") else tuple(argv)


def calls(runner: FakeRunner, *, executed_only=True) -> list[tuple[str, ...]]:
    return [bare(c.argv) for c in runner.calls if c.executed or not executed_only]


def mutated(runner: FakeRunner) -> list[tuple[str, ...]]:
    return [bare(c.argv) for c in runner.calls if c.mutating and c.executed]


def index(seq: list[tuple[str, ...]], argv: tuple[str, ...]) -> int:
    return seq.index(argv)


def ids(plan) -> list[str]:
    return [a.id for a in plan.actions]


def notes(plan) -> str:
    return "\n".join(plan.notes)


def picker_answer(question, text: str, default=False):
    """Drive a picker question (typed confirmation, category list) with scripted input."""
    console = Console(file=io.StringIO(), width=200)
    return question.picker(console, io.StringIO(text), default)


def question(module, ctx, key):
    return next(q for q in module.questions(ctx) if q.key == key)
