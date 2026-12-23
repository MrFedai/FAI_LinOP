"""Module lifecycle (SYS-024, ARCHITECTURE §3.2).

Every feature module subclasses ``Module`` and goes through
``detect -> validate -> questions -> plan -> apply -> verify`` with ``rollback`` and ``reversible``.
The brief's ``BaseModule.execute`` is ``apply`` (alias kept).

Rules: ``plan()`` never mutates; an empty plan means "nothing to do" (idempotency); ``apply()`` executes
the plan's Actions through the runner / backup and journals each one; ``verify()`` failures are reported,
never hidden; ``rollback()`` is honest about what it cannot undo (D6).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from fai_linop.core.errors import PlanError
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED

if TYPE_CHECKING:
    from fai_linop.core.backup import BackupStore
    from fai_linop.core.journal import Journal
    from fai_linop.core.log import RunLog
    from fai_linop.core.profile import Profile
    from fai_linop.core.runner import CommandRunner
    from fai_linop.core.state import Paths

Facts = dict[str, Any]


@dataclass(frozen=True)
class Problem:
    """Why a module cannot (fully) run here. ``blocking=False`` is a warning shown in the summary."""

    message: str
    blocking: bool = True


@dataclass(frozen=True)
class Question:
    """A module's own question (D30): asked only when the module's turn comes. Default comes from the profile.

    Short questions (D37, owner 2026-12-11): ``prompt`` is at most 50 characters, one verb, no brackets, no command
    names or decision codes; what it does goes in ``detail``, printed as one dim line before the question."""

    key: str
    prompt: str
    kind: str = "bool"  # bool | choice | text
    default: Any = None
    choices: tuple[str, ...] = ()
    # choice: option -> short example shown in brackets after it, one option per line ("agnoster (user@host ▶ ~)")
    hints: dict[str, str] = field(default_factory=dict, compare=False, hash=False)
    detail: str = field(default="", compare=False)
    # asked only when this returns True for the answers given so far (a question whose answer cannot change the
    # plan is not asked, D37); a question not asked keeps its saved profile value
    when: Callable[[dict[str, Any]], bool] | None = field(default=None, compare=False, hash=False)

    def wanted(self, answers: dict[str, Any]) -> bool:
        return self.when is None or bool(self.when(answers))


@dataclass(frozen=True)
class Review:
    """A build recipe the user reads before the steps that carry it run (AUR PKGBUILD, K-201): the one mid-run
    question D14 allows. The staged flow prints ``texts()`` (fetched only then, read-only), then asks ``question``
    (default no); a "no" drops every action carrying this review and reports ``skipped``. A batch run
    (`linop apply`, `--yes`, `linop resume`) never asks: it drops them and reports ``skipped``."""

    question: Question
    texts: Callable[[], list[tuple[str, str]]] = field(compare=False, hash=False)  # (title, text) pairs
    skipped: str = ""  # the report line when the steps are dropped


@dataclass
class Action:
    """One plan item. ``description`` is the single summary line (D30); ``details`` show only with -v;
    ``diff`` is always shown (D10) and always written to the log file. ``diff_short`` (dconf keys only, owner
    2026-12-11) replaces the printed diff without -v: one (full, compact) line pair per changed key, the compact
    form when the full one is wider than the terminal. ``argv`` makes it a plain command the default ``apply`` can
    run."""

    id: str
    description: str
    kind: str = "command"  # command | file | package | service | dconf | ...
    reversible: bool = True
    needs_reboot: bool = False
    needs_network: bool = False
    one_way: bool = False  # D16: excluded from rollback promises, warned about in the summary
    mutating: bool = True
    argv: tuple[str, ...] = ()
    sudo: bool = False
    details: list[str] = field(default_factory=list)
    diff: str | None = None
    diff_short: list[tuple[str, str]] = field(default_factory=list)
    removes: tuple[str, ...] = ()  # package names this step removes: the staged flow asks first, default no
    helper: bool = False  # a supporting step of the action before it (restart, reload, chmod): its line only with -v
    review: Review | None = field(default=None, compare=False, repr=False)  # read and approved first (K-201)


@dataclass
class Plan:
    module_id: str
    actions: list[Action] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    told: list[str] = field(default_factory=list)  # the notes the user reads even when there is nothing to do

    @property
    def empty(self) -> bool:
        return not self.actions

    @property
    def mutating(self) -> bool:
        return any(a.mutating for a in self.actions)

    @property
    def needs_network(self) -> bool:
        return any(a.needs_network for a in self.actions)


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class ModuleResult:
    module_id: str
    status: str = COMPLETED  # completed | failed | skipped | partial
    done: list[str] = field(default_factory=list)  # action ids
    failed: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    needs_reboot: bool = False
    # the short note on the module's row of the apply list ("1 installed", v4.3.2 K-3); screen only, not journalled
    note: str = ""


@dataclass
class Context:
    """What a module gets: the runner and everything the run owns (ARCHITECTURE §3.2)."""

    runner: CommandRunner
    profile: Profile
    journal: Journal
    log: RunLog
    paths: Paths
    backup: BackupStore
    facts: Facts = field(default_factory=dict)
    dry_run: bool = False
    verbose: bool = False


class Module(ABC):
    id: ClassVar[str]  # e.g. "terminal.zsh"
    title: ClassVar[str]
    features: ClassVar[tuple[str, ...]] = ()  # registry ids it implements
    reversible: ClassVar[bool] = True  # False for one-way modules (D16)
    order: ClassVar[int] = 1000  # execution order in the staged flow
    menu: ClassVar[str] = ""  # main-menu entry key it belongs to (ui/menu.py)
    # False = not asked in the full run (staged `linop`, menu full run, `linop plan` / `apply`); it still runs from
    # its menu entry and with `linop -m` (e.g. fonts.manager: every module installs its own fonts, K-2)
    in_flow: ClassVar[bool] = True
    # the module's one yes/no question (D30, short questions D37): a dim line with ``summary``, then ">> <ask>?"
    ask: ClassVar[str] = ""  # short verb phrase, at most 49 characters; empty = "Set up <title>"
    summary: ClassVar[str] = ""  # what it does: the dim line printed before the question
    default_on: ClassVar[bool] = False  # default answer when the profile does not list the module
    # one numbered pick for a group of alternatives instead of a yes/no each (v2.5 "Which terminal emulator?"):
    choice_group: ClassVar[str] = ""  # e.g. "terminal"; members share the group's prompt
    choice_prompt: ClassVar[str] = ""  # the pick's question (taken from the group's first module)
    choice_label: ClassVar[str] = ""  # option text, e.g. "Terminator"; empty = title
    choice_hint: ClassVar[str] = ""  # shown in brackets, e.g. "Advanced Tiling"

    def chosen_answers(self) -> dict[str, Any]:
        """Answers implied by picking this module in its group (e.g. ``{"name": "zsh"}``), saved with the others."""
        return {}

    def ask_prompt(self, ctx: Context | None = None) -> str:
        """The short yes/no question (D37): one verb, no brackets."""
        return f"{self.ask or f'Set up {self.title}'}?"

    def ask_detail(self, ctx: Context | None = None) -> str:
        """The dim line before the question; a module may word it for the detected system by overriding this."""
        return self.summary

    def nothing_to_do(self, ctx: Context) -> bool:
        """True = the plan is empty whatever the answer (a module without questions that is already set up): the
        staged flow says "<title>: nothing to do" and asks nothing (D37). Read-only."""
        return False

    # ----------------------------------------------------------- lifecycle
    def skip_reason(self, ctx: Context) -> str:
        """Non-empty = this module cannot apply on this machine at all (e.g. KDE on a GNOME session): the staged
        flow passes it over with this reason and asks nothing. Read-only, from ``ctx.facts``."""
        return ""

    def detect(self, ctx: Context) -> Facts:
        """Read-only: what exists now."""
        return {}

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        """Can it run here? Never raises for "unsupported": returns a blocking Problem instead."""
        return []

    def questions(self, ctx: Context) -> list[Question]:
        """The module's own questions; defaults should come from ``ctx.profile`` (D30)."""
        return []

    @abstractmethod
    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        """What would change. Must not mutate anything."""

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        """Default: run every Action that carries an ``argv``; modules with other kinds override this."""
        result = ModuleResult(self.id)
        for action in plan.actions:
            if not action.argv:
                raise PlanError(f"{self.id}: action '{action.id}' has no argv and the module has no apply()")
            ctx.journal.record(self.id, action.id, "started", kind=action.kind, phase="apply",
                               reversible=action.reversible)
            res = ctx.runner.run(action.argv, sudo=action.sudo, mutating=action.mutating)
            status = COMPLETED if res.ok else FAILED
            ctx.journal.record(self.id, action.id, status, kind=action.kind, phase="apply", rc=res.returncode,
                               dry_run=res.dry_run or None)
            (result.done if res.ok else result.failed).append(action.id)
            if res.ok and action.needs_reboot:
                result.needs_reboot = True
        if result.failed:
            result.status = FAILED if not result.done else "partial"
        return result

    def execute(self, ctx: Context, plan: Plan) -> ModuleResult:
        """Alias of ``apply`` (the brief's BaseModule name)."""
        return self.apply(ctx, plan)

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        return []

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        """Undo what this module recorded. Base modules record nothing undoable: say so, claim nothing."""
        return ModuleResult(self.id, status=SKIPPED, messages=[f"{self.id}: nothing recorded that can be rolled back"])

    # ------------------------------------------------------------ helpers
    @property
    def profile_section(self) -> str:
        """Profile table where this module's answers are saved (SYS-016)."""
        return self.id

    def default_answers(self, ctx: Context) -> dict[str, Any]:
        """Answers for unattended runs: the saved profile values, else each question's default."""
        saved = ctx.profile.section(self.profile_section)
        answers: dict[str, Any] = {}
        for q in self.questions(ctx):
            if q.wanted(answers):
                answers[q.key] = saved.get(q.key, q.default)
        return answers
