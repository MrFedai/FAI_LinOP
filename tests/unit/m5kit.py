"""Test kit for the M5 modules (fonts, terminals, shells): a FakeRunner that answers the package queries of one
family and the fontconfig queries of a fake font set, a Context with detection facts, never the real system."""

from __future__ import annotations

from types import SimpleNamespace

from fai_linop.core.runner import FakeRunner, Result
from fai_linop.detect.distro import Distribution
from fai_linop.package.mapping import Catalog, column_for
from test_package_manager import fake as package_fake
from test_package_manager import manager as package_manager

USER = "arcontest"
DISTRO_IDS = {"arch": "arch", "debian": "debian", "fedora": "fedora"}


def offered_names(family: str) -> set[str]:
    """Every native name of the mapping column: the fake repositories offer them all."""
    catalog = Catalog.load()
    column = column_for(family)
    return {r.name for r in catalog.resolve_all(catalog.packages, column) if r.method in ("repo", "copr")}


def unescape(family: str) -> str:
    out, skip = [], False
    for i, ch in enumerate(family):
        if skip:
            skip = False
            out.append(ch)
        elif ch == "\\" and i + 1 < len(family):
            skip = True
        else:
            out.append(ch)
    return "".join(out)


class Fonts:
    """A fake fontconfig: installed families, glyphs some of them lack, and what fc-match answers."""

    def __init__(self, families=(), lacking=None, match=None):
        self.families = list(families)
        self.lacking = {k: set(v) for k, v in (lacking or {}).items()}
        self.match = dict(match or {})

    def attach(self, runner: FakeRunner) -> None:
        runner.on(["fc-list"], prefix=True, respond=self._charset)
        runner.on(["fc-list", ":", "family"], respond=lambda argv: Result(argv, 0, "".join(f"{f}\n" for f in self.families)))
        runner.on(["fc-match"], prefix=True, respond=self._match)

    def _charset(self, argv):
        pattern = argv[1]
        family, _, hexes = pattern.partition(":charset=")
        family = unescape(family)
        chars = {chr(int(h, 16)) for h in hexes.split()}
        ok = family in self.families and not (chars & self.lacking.get(family, set()))
        return Result(argv, 0, f"{family}\n" if ok else "")

    def _match(self, argv):
        family = argv[-1]
        answer = self.match.get(family) or (family if family in self.families else "DejaVu Sans")
        return Result(argv, 0, answer)


def runner_for(family="arch", *, installed=(), programs=None, fonts: Fonts | None = None, login="/bin/bash"):
    progs = {"sudo": "/usr/bin/sudo", "git": "/usr/bin/git", "fc-list": "/usr/bin/fc-list",
             "fc-match": "/usr/bin/fc-match", "fc-cache": "/usr/bin/fc-cache", "chsh": "/usr/bin/chsh"}
    progs.update(programs or {})
    progs = {k: v for k, v in progs.items() if v}
    runner = package_fake(family, installed=installed, offered=offered_names(family), programs=progs)
    (fonts or Fonts(["DejaVu Sans", "DejaVu Sans Mono"])).attach(runner)
    runner.on(["yay", "-Gp"], prefix=True, stdout="pkgname=x\n")
    runner.on(["getent", "passwd", USER], stdout=f"{USER}:x:1000:1000::/home/{USER}:{login}\n")
    return runner


def context(make_ctx, tmp_path, *, family="arch", runner=None, profile="", dry_run=False):
    runner = runner or runner_for(family)
    ctx = make_ctx(runner=runner, profile_text=profile, dry_run=dry_run)
    ctx.facts["system"] = SimpleNamespace(distribution=Distribution(id=DISTRO_IDS[family], family=family))
    ctx.facts["package_manager"] = package_manager(family, runner, tmp_path)
    return ctx


def run(module, ctx, answers=None):
    """plan -> apply -> verify as the flow does (answers default to the profile / question defaults)."""
    answers = module.default_answers(ctx) if answers is None else answers
    assert not [p for p in module.validate(ctx, answers) if p.blocking]
    plan = module.plan(ctx, answers)
    result = module.apply(ctx, plan)
    return plan, result, module.verify(ctx, plan)


def argvs(runner: FakeRunner, *, executed=True) -> list[tuple[str, ...]]:
    return [c.argv for c in runner.calls if c.mutating and c.executed == executed]


def mutating(runner: FakeRunner) -> list[tuple[str, ...]]:
    return [c.argv for c in runner.calls if c.mutating]
