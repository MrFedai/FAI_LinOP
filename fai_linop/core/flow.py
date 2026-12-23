"""Flows (ARCHITECTURE §4): staged (D30, `linop`), batch (`linop apply`) and dry run (`linop plan`).

Staged, per module in execution order: one yes/no -> the module's own questions -> short summary ->
the PKGBUILD of every AUR build printed + one question, default no (K-201; a "no" leaves the AUR steps out) ->
a second confirmation only before a package removal (default no), a file overwrite or a ONE-WAY step (D37) ->
(first mutating module only: preflight + snapshot) -> apply -> verify (not in a dry run) -> journal ->
answers saved to the profile -> next module. Nothing is asked for a module before the previous one finished.
Batch (`linop apply`, `--yes`, `linop resume`) never asks the PKGBUILD question: the AUR steps are left out and
reported.

The flows never print or prompt directly: they talk to an ``Interaction`` (implemented by ``ui``), so
``core`` imports nothing above it and tests drive the flows with scripted input.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from fai_linop.core.errors import ExitCode, LinopError, UserAbort
from fai_linop.core.log import FULL_DIFF_HINT, brief, needs_attention
from fai_linop.core.module import Action, Check, Context, Module, ModuleResult, Plan, Question, Review
from fai_linop.core.preflight import SUDO_TIMEOUT, Preflight
from fai_linop.core.profile import APPROVED_KEY, APPROVED_SECTION, DECLINED_FACT, MODULES, approved_repos
from fai_linop.core.runner import os_reason
from fai_linop.core.state import COMPLETED, FAILED, MODULE, RUN, SKIPPED, STARTED

NO_SNAPSHOT = "no filesystem snapshot hook for this run; per-file backups only"
END_SNAPSHOT = "optimize.snapshot"  # the module that takes the snapshot of the finished system (D38 f)
ONLY_SNAPSHOT = f"only {END_SNAPSHOT} changes something: it takes the one snapshot of this run"
# the summary line of the first applied module when no snapshot was taken (the log has the reason)
SNAPSHOT_NONE = "no snapshot: per-file backups only"
SNAPSHOT_FAILED = "snapshot failed: per-file backups only"
# the plans this run applies, (module id, plan) in order: recovery/snapshot.py words its "no snapshot" line from them
# (a snapshot at the end of this run, Timeshift installed in this run; v4.3.2 #6)
RUN_PLANS_FACT = "run_plans"


class Interaction(Protocol):
    def detail(self, text: str) -> None: ...  # the dim line printed before a question (D37); empty = nothing

    def confirm(self, prompt: str, default: bool) -> bool: ...

    def ask(self, question: Question, default: Any) -> Any: ...

    def show_plan(self, module: Module, plan: Plan, verbose: bool) -> None: ...

    def show_plans(self, items: Sequence[tuple[Module, Plan]], verbose: bool) -> None: ...

    def show_report(self, results: Sequence[ModuleResult], dry_run: bool) -> None: ...

    def apply_list(self, rows: Sequence[tuple[str, str]], known: Mapping[str, ModuleResult]) -> ApplyRows: ...


# ------------------------------------------------------------ apply list (owner 2026-12-13, v4.3.2 K-3)
# Applying shows the run's modules as a ticked list: pending "[ ]", the running one, done "✓", failed "✗" + a one-line
# reason, skipped "–" (ui/progress.py ApplyList: live on a terminal, one line per module without one).
MARKS = {COMPLETED: "✓", FAILED: "✗", "partial": "✗", SKIPPED: "–"}
NOTHING_TO_DO = "nothing to do"
_NOT_A_REASON = ("no snapshot", "snapshot failed")  # the first module's snapshot note: not why it failed


class ApplyRows(Protocol):
    """The apply list of one run (``Interaction.apply_list``); ``live`` = redrawn in place on a terminal."""

    live: bool

    def start(self, module_id: str) -> None: ...

    def finish(self, module_id: str, result: ModuleResult) -> None: ...

    def paused(self) -> AbstractContextManager[None]: ...  # a sudo password prompt on the plain terminal

    def close(self) -> None: ...


class _NoRows:
    """No list open (e.g. preflight before the first module): nothing to pause."""

    live = False

    def start(self, module_id: str) -> None:
        return None

    def finish(self, module_id: str, result: ModuleResult) -> None:
        return None

    @contextmanager
    def paused(self) -> Iterator[None]:
        yield

    def close(self) -> None:
        return None


def result_note(result: ModuleResult) -> str:
    """The note after a finished row: done -> its own note ("1 installed") + what was left out (a stale step, a
    declined Flathub / PKGBUILD: nothing is dropped silently); failed / skipped -> the reasons, a stale step's
    "changed since the summary — run again" first. One terminal line on screen ("…"); the log file has all."""
    messages = [m for m in result.messages if not m.startswith(_NOT_A_REASON) and "not rolled back" not in m]
    if result.status == COMPLETED:
        messages = [m for m in messages if STALE in m or needs_attention(m)]
    ordered = [m for m in messages if STALE in m] + [m for m in messages if STALE not in m]
    parts = [result.note] if result.status in (COMPLETED, "partial") and result.note else []
    note = " · ".join(dict.fromkeys(parts + ordered))
    if note or result.status == COMPLETED:
        return note
    return "skipped" if result.status == SKIPPED else "failed"


def known_note(result: ModuleResult) -> str:
    """A row whose result was known before applying: nothing to do, a resumed module, a skip or a failure."""
    if result.status == COMPLETED and not result.note:
        return result.messages[0] if result.messages else NOTHING_TO_DO
    return result_note(result)


def row_text(title: str, note: str) -> str:
    """``Applications — 1 installed``; the mark (``MARKS``) goes in front."""
    return f"{title} — {note}" if note else title


# Returns a truthy value when a snapshot was taken; an object may add ``journal`` (dict of extra journal fields:
# tool, ref, message) — recovery/snapshot.py's SnapshotResult does, so rollback can name the snapshot (M10).
Snapshot = Callable[[Context], Any]


class Resume(Protocol):
    """Journal-driven resume of an interrupted run (M10, recovery/resume.py): no line numbers, no counters."""

    run_id: str

    def module_done(self, module_id: str) -> bool: ...

    def trim(self, plan: Plan) -> Plan: ...


@dataclass
class FlowOutcome:
    results: list[ModuleResult] = field(default_factory=list)
    planned: list[tuple[Module, Plan]] = field(default_factory=list)

    @property
    def exit_code(self) -> ExitCode:
        failed = [r for r in self.results if r.status in (FAILED, "partial")]
        done = [r for r in self.results if r.status == COMPLETED]
        if not failed:
            return ExitCode.OK
        return ExitCode.PARTIAL if done else ExitCode.FAILURE

    @property
    def needs_reboot(self) -> bool:
        return any(r.needs_reboot for r in self.results)


class _Base:
    def __init__(
        self,
        ctx: Context,
        ui: Interaction,
        preflight: Preflight,
        snapshot: Snapshot | None = None,
        resume: Resume | None = None,
    ) -> None:
        self.ctx = ctx
        self.ui = ui
        self.preflight = preflight
        self.snapshot = snapshot
        self.resume = resume
        self._prepared = False  # the preflight ran
        self._snapshot_taken = False  # the pre-run snapshot was taken, or tried
        self._snapshot_note = ""  # shown once, in the summary row of the first applied module
        self._not_reviewed: dict[str, list[str]] = {}  # batch: module id -> reviews left out (K-201)
        self._rows: ApplyRows = _NoRows()  # the open apply list (paused for a sudo password prompt)

    def _start(self, flow: str, modules: Sequence[Module]) -> None:
        extra = {"resumes": self.resume.run_id} if self.resume is not None else {}
        self.ctx.journal.record("", RUN, STARTED, phase="start", flow=flow, modules=[m.id for m in modules], **extra)

    def _already_done(self, module: Module) -> ModuleResult | None:
        """Resume: a module the interrupted run completed is skipped, not planned again (REC-009)."""
        if self.resume is None or not self.resume.module_done(module.id):
            return None
        message = f"completed in run {self.resume.run_id}; skipped"
        self.ctx.log.info(f"{module.title}: {message}")
        self.ctx.journal.record(module.id, MODULE, COMPLETED, phase="resume", message=message)
        return ModuleResult(module.id, messages=[message])

    def _tell(self, module: Module, plan: Plan) -> None:
        """An empty plan is not shown, its notes neither; what the user asked for and does not get still is."""
        for note in plan.told:
            self.ctx.log.info(f"{module.title}: {note}", one_line=True)

    def _trim(self, plan: Plan) -> Plan:
        return plan if self.resume is None else self.resume.trim(plan)

    # ------------------------------------------------------------ shared
    def _prepare_once(self, plan: Plan) -> None:
        """Preflight + snapshot once, right before the first module that really changes something (D30)."""
        self._prepare_first([plan])

    def _prepare_first(self, plans: Sequence[Plan]) -> None:
        """Batch / overview: preflight + snapshot before the apply list opens (v4.3.2 K-3), so the sudo password is
        asked on the plain terminal, never under the live list; the network check is required when any module
        needs the network.

        When ``optimize.snapshot`` is the only plan that changes something, no snapshot is taken first: the module
        takes the same one (v4.5.0, V8). A later module that changes something still gets its own first (D6)."""
        changing = [p for p in plans if p.mutating]
        if self.ctx.dry_run or not changing:
            return
        own = all(p.module_id == END_SNAPSHOT for p in changing)
        if self._prepared and (own or self._snapshot_taken):
            return
        with self._rows.paused():
            if not self._prepared:
                self._preflight_now(any(p.needs_network for p in plans))
            if own:
                self.ctx.journal.record("", "snapshot", SKIPPED, phase="snapshot", message=ONLY_SNAPSHOT)
            else:
                self._snapshot_now()

    def _preflight_now(self, needs_network: bool) -> None:
        self._prepared = True
        journal = self.ctx.journal
        journal.record("", "preflight", STARTED, phase="preflight")
        try:
            results = self.preflight.run(needs_network=needs_network)
        except LinopError:
            journal.record("", "preflight", FAILED, phase="preflight",
                           checks=[r.__dict__ for r in self.preflight.results])
            journal.record("", RUN, FAILED, phase="preflight")  # the run ended: "failed", not "interrupted"
            raise
        journal.record("", "preflight", COMPLETED, phase="preflight", checks=[r.__dict__ for r in results])

    def _snapshot_now(self) -> None:
        self._snapshot_taken = True
        journal = self.ctx.journal
        if self.snapshot is None:
            self.ctx.log.debug(NO_SNAPSHOT)  # log file and -v only (owner 2026-12-13, v4.3.2)
            journal.record("", "snapshot", SKIPPED, phase="snapshot", message=NO_SNAPSHOT)
            self._snapshot_note = SNAPSHOT_NONE
        else:
            result = self.snapshot(self.ctx)
            extra = dict(getattr(result, "journal", None) or {})
            journal.record("", "snapshot", COMPLETED if result else SKIPPED, phase="snapshot", **extra)
            if not result:  # D6: the summary says so, the user must not think a snapshot was taken (v4.1.1 303)
                self._snapshot_note = SNAPSHOT_FAILED if getattr(result, "tool", "") else SNAPSHOT_NONE

    def _apply(self, module: Module, plan: Plan) -> ModuleResult:
        ctx = self.ctx
        ctx.journal.record(module.id, MODULE, STARTED, phase="apply")
        try:
            result = module.apply(ctx, plan)
        except (LinopError, OSError) as exc:  # OSError: read-only folder, full disk… (v4.1.1 303) — this module
            # fails, its journal entry closes, the next runs; the screen shows the reason on its "✗" row (v4.3.2)
            ctx.log.record("error", f"{module.title}: {os_reason(exc)}")
            result = ModuleResult(module.id, status=FAILED, messages=[os_reason(exc)])
        if self._snapshot_note:
            result.messages.insert(0, self._snapshot_note)
            self._snapshot_note = ""
        if result.status != FAILED and not ctx.dry_run:  # a dry run changed nothing: verify would query a system
            try:                                         # the plan never touched (v4.0.1 1.3)
                checks = module.verify(ctx, plan)
            except (LinopError, OSError) as exc:
                checks = [Check("verify", False, os_reason(exc))]
            self._report_checks(module, checks, result)
        partial = result.status == "partial"  # V5: the status stays FAILED (older readers), the extra field says more
        ctx.journal.record(module.id, MODULE, FAILED if partial else result.status, phase="verify", done=result.done,
                           failed=result.failed, messages=result.messages, partial=True if partial else None)
        if result.status == COMPLETED and ctx.dry_run and not result.note:  # nothing was changed: "done" would be a
            count = len(plan.actions)                                         # lie (v4.1.2 9)
            result.note = f"planned, would change {count} item{'s' if count != 1 else ''}"
        return result  # its row in the apply list shows it (v4.3.2 K-3): no "done" line of its own

    def _keep_sudo(self, plan: Plan) -> None:
        """Under the live list a sudo password prompt would be drawn over (v4.3.2 K-3): before a module that uses
        sudo the cached credentials are checked; when they expired, the list pauses for ``sudo -v``."""
        if not self._rows.live or self.ctx.dry_run or not self._prepared or not any(a.sudo for a in plan.actions):
            return
        runner = self.ctx.runner
        if runner.run(["sudo", "-n", "true"], mutating=False, timeout=15).ok:
            return
        with self._rows.paused():
            runner.run(["sudo", "-v"], mutating=False, timeout=SUDO_TIMEOUT)

    @contextmanager
    def _listing(self, modules: Sequence[Module], known: Sequence[ModuleResult]) -> Iterator[ApplyRows]:
        """The apply list of ``modules``; ``known``: results decided before applying (skipped, nothing to do)."""
        self._rows = self.ui.apply_list([(m.id, m.title) for m in modules], {r.module_id: r for r in known})
        try:
            yield self._rows
        finally:
            self._rows.close()
            self._rows = _NoRows()

    def _report_checks(self, module: Module, checks: list[Check], result: ModuleResult) -> None:
        for check in checks:
            if check.ok:
                self.ctx.log.debug(f"verify {module.id}: {check.name} ok {check.detail}")
            else:
                self.ctx.log.warning(f"{module.title}: verification failed: {check.name} {check.detail}")
                result.messages.append(f"verify failed: {check.name}")
                result.status = "partial" if result.status == COMPLETED else result.status
        for check in checks:
            self.ctx.journal.record(module.id, f"verify:{check.name}", COMPLETED if check.ok else FAILED,
                                    phase="verify", message=check.detail)

    def _finish(self, outcome: FlowOutcome) -> FlowOutcome:
        ctx = self.ctx
        status = COMPLETED if outcome.exit_code == ExitCode.OK else FAILED
        ctx.journal.record("", RUN, status, phase="report")
        self.ui.show_report(outcome.results, ctx.dry_run)
        return outcome

    def _offer_reboot(self, outcome: FlowOutcome, *, ask: bool) -> None:
        """SYS-031: offer a reboot only when an applied action needs one."""
        if not outcome.needs_reboot or self.ctx.dry_run:
            return
        if ask and self.ui.confirm("Some changes need a reboot. Reboot now?", False):
            self.ctx.runner.run(["systemctl", "reboot"])
        else:
            self.ctx.log.warning("Some changes take effect after a reboot.")


SKIP_CHOICE = "Skip"


class StagedFlow(_Base):
    """`linop` / menu: one module at a time (D30, SYS-015, SYS-016)."""

    def run(self, modules: Sequence[Module]) -> FlowOutcome:
        self._modules = list(modules)
        self._picked: dict[str, str] = {}  # choice group -> chosen module id ("" = skipped)
        outcome = FlowOutcome()
        self._start("staged", modules)
        for module in modules:
            result = self._module(module)
            if result is not None:
                outcome.results.append(result)
        self._finish(outcome)
        self._offer_reboot(outcome, ask=True)
        return outcome

    def _module(self, module: Module) -> ModuleResult | None:
        ctx, ui, profile = self.ctx, self.ui, self.ctx.profile
        done = self._already_done(module)
        if done is not None:
            return done
        reason = module.skip_reason(ctx)
        if reason:  # e.g. KDE on a GNOME session: nothing to ask (v2.5 asked only what fits the machine)
            ctx.log.info(f"{module.title}: skipped — {reason}", short=f"{module.title}: skipped — {brief(reason)}")
            ctx.journal.record(module.id, MODULE, SKIPPED, phase="ask", message=reason)
            if profile.module_enabled(module.id) and any(k.startswith("choice:") for k in ctx.facts):
                profile.set(MODULES, module.id, False)  # left out by a choice (Starship after Zsh): `linop apply`
                profile.save(dry_run=ctx.dry_run)       # must not install it from a stale flag (v4.1.2 4)
            return None
        if module.choice_group:
            chosen = self._pick(module)
        else:
            if self._nothing_to_do(module):  # e.g. every font already installed: no question (D37)
                ctx.log.success(row_text(module.title, NOTHING_TO_DO))
                ctx.journal.record(module.id, MODULE, COMPLETED, phase="ask", message="nothing to do")
                return ModuleResult(module.id)
            ui.detail(module.ask_detail(ctx))
            chosen = ui.confirm(module.ask_prompt(ctx), profile.module_enabled(module.id, module.default_on))
        if not chosen:
            profile.set(MODULES, module.id, False)
            profile.save(dry_run=ctx.dry_run)
            ctx.journal.record(module.id, MODULE, SKIPPED, phase="ask",
                               message="not chosen" if module.choice_group else "declined")
            return None
        profile.set(MODULES, module.id, True)
        saved = profile.section(module.profile_section)
        answers = dict(module.chosen_answers()) if module.choice_group else {}
        try:
            ctx.facts[module.id] = module.detect(ctx)
            questions = module.questions(ctx)
        except (LinopError, OSError) as exc:  # this module fails, the run goes on (v4.1.2 102)
            ctx.log.error(f"{module.title}: {os_reason(exc)}")
            ctx.journal.record(module.id, MODULE, FAILED, phase="detect", message=os_reason(exc))
            return ModuleResult(module.id, status=FAILED, messages=[os_reason(exc)])
        for q in questions:
            if q.wanted(answers):  # e.g. no Zsh theme question after "no" to Oh-My-Zsh (D37)
                answers[q.key] = ui.ask(q, saved.get(q.key, q.default))
        try:
            result = self._plan_and_apply(module, answers)
        finally:
            # answers become the defaults of the next run, whatever happened (D30)
            profile.update(module.profile_section, answers)
            profile.save(dry_run=ctx.dry_run)
        return result

    def _pick(self, module: Module) -> bool:
        """One numbered question for a choice group, asked at its first module; True for the chosen module."""
        group = module.choice_group
        if group not in self._picked:
            ctx = self.ctx
            members = [m for m in self._modules if m.choice_group == group and not m.skip_reason(ctx)]
            labels = [m.choice_label or m.title for m in members]
            # default: the member the profile enables, else the one its saved values name (shell.name = "zsh")
            enabled = [m for m in members if ctx.profile.module_enabled(m.id)] or [
                m for m in members if m.chosen_answers() and all(
                    ctx.profile.section(m.profile_section).get(k) == v for k, v in m.chosen_answers().items())]
            default = (enabled[0].choice_label or enabled[0].title) if enabled else SKIP_CHOICE
            question = Question(f"choice:{group}", module.choice_prompt or f"Choose {group}", kind="choice",
                                choices=(*labels, SKIP_CHOICE),
                                hints={label: m.choice_hint for label, m in zip(labels, members) if m.choice_hint})
            answer = self.ui.ask(question, default)
            self._picked[group] = next((m.id for label, m in zip(labels, members) if label == answer), "")
            self.ctx.facts[f"choice:{group}"] = self._picked[group]  # e.g. Starship asks only after Fish / Bash
        return self._picked[group] == module.id

    def _plan_and_apply(self, module: Module, answers: dict[str, Any]) -> ModuleResult:
        ctx = self.ctx
        problems = module.validate(ctx, answers)
        for p in problems:
            (ctx.log.error if p.blocking else ctx.log.warning)(f"{module.title}: {p.message}")
        if any(p.blocking for p in problems):
            ctx.journal.record(module.id, MODULE, SKIPPED, phase="validate",
                               message="; ".join(p.message for p in problems if p.blocking))
            return ModuleResult(module.id, status=SKIPPED, messages=[p.message for p in problems])
        try:
            plan = self._trim(module.plan(ctx, answers))
        except (LinopError, OSError) as exc:  # OSError: unreadable target file… (v4.1.2 102)
            ctx.log.error(f"{module.title}: planning failed: {os_reason(exc)}")
            ctx.journal.record(module.id, MODULE, FAILED, phase="plan", message=os_reason(exc))
            return ModuleResult(module.id, status=FAILED, messages=[f"planning failed: {os_reason(exc)}"])
        if plan.empty:
            self._tell(module, plan)
            ctx.log.success(row_text(module.title, "already as configured, nothing to do"))
            ctx.journal.record(module.id, MODULE, COMPLETED, phase="plan", message="nothing to do")
            return ModuleResult(module.id)
        self.ui.show_plan(module, plan, ctx.verbose)
        # AUR PKGBUILD review (K-201, the one mid-run question D14 allows): printed, then asked, default no
        not_reviewed: list[str] = []
        for review in reviews(plan):
            if not self._review(module, review):
                drop_review(plan, review)
                not_reviewed.append(review.skipped)
        if not_reviewed and plan.empty:
            return ModuleResult(module.id, status=SKIPPED, messages=not_reviewed)
        # package removal (cleanup orphans, debloat): the list is only known now, so it gets its own yes, default no
        # (v4.0.1 1.1; e.g. apt autoremove candidates include apps / fonts once a metapackage is gone)
        removes = list(dict.fromkeys(n for a in plan.actions for n in a.removes))
        if removes:
            self.ui.detail("removed packages are not rolled back; the list is above")
            if not self.ui.confirm(remove_prompt(removes), False):
                ctx.journal.record(module.id, MODULE, SKIPPED, phase="confirm",
                                   message="package removal not confirmed")
                return ModuleResult(module.id, status=SKIPPED, messages=["package removal not confirmed"])
        # the module's yes/no already approved it; ask again only before a file overwrite (diff shown, D10) or a
        # ONE-WAY step (D16) — owner 2026-11-29: a second "Apply?" with nothing new to judge is noise. The second
        # question names what it confirms (D37, owner 2026-12-11): "Overwrite ~/.zshrc?", "Overwrite 3 files?"
        overwrites = [overwrite_target(a) for a in plan.actions if a.diff]
        if overwrites and ctx.dry_run:  # nothing is written: no question, one line (owner K-3, v4.1.2 9)
            names = ", ".join(dict.fromkeys(t or "a file" for t in overwrites))
            ctx.log.info(f"{module.title}: would overwrite {names}")
        elif overwrites:
            self.ui.detail("a backup is kept; linop rollback restores it")
            if not ctx.verbose:  # the summary showed one line per file (v4.3.2 K-1)
                self.ui.detail(FULL_DIFF_HINT)
            if not self.ui.confirm(overwrite_prompt(overwrites), True):
                ctx.journal.record(module.id, MODULE, SKIPPED, phase="confirm", message="overwrite not confirmed")
                return ModuleResult(module.id, status=SKIPPED, messages=["not confirmed"])
        one_way = [a for a in plan.actions if a.one_way]
        if one_way:
            self.ui.detail("linop rollback cannot undo this")
            if not self.ui.confirm(one_way_prompt(len(one_way)), True):
                ctx.journal.record(module.id, MODULE, SKIPPED, phase="confirm", message="one-way step not confirmed")
                return ModuleResult(module.id, status=SKIPPED, messages=["not confirmed"])
        self._prepare_once(plan)  # before the row: a sudo password is asked on the plain terminal
        with self._listing([module], []) as rows:  # one module: one row, the same form as the run's list
            rows.start(module.id)
            result = self._apply(module, plan)
            result.messages += not_reviewed
            rows.finish(module.id, result)
        return result

    def _review(self, module: Module, review: Review) -> bool:
        for title, text in review.texts():
            self.ctx.log.block(title, text)
        approved = bool(self.ui.ask(review.question, review.question.default))
        if not approved:
            self.ctx.journal.record(module.id, "review", SKIPPED, phase="confirm", message=review.skipped)
        return approved

    def _nothing_to_do(self, module: Module) -> bool:
        try:
            return module.nothing_to_do(self.ctx)
        except LinopError:  # cannot tell: ask as usual, planning reports the error
            return False


# ------------------------------------------------------------ second questions (D37: name what is confirmed)
QUESTION_MAX = 50  # D37: a question line is at most 50 characters


def short_path(target: str) -> str:
    """``/home/u/.zshrc`` -> ``~/.zshrc``; a ``live:~/x`` / ``repo:x`` label loses its prefix."""
    target = target.split(":", 1)[1] if target.startswith(("live:", "repo:")) else target
    home = os.path.expanduser("~")
    if target == home or target.startswith(home + os.sep):
        return "~" + target[len(home):]
    return target


def overwrite_target(action: Action) -> str:
    """What an overwriting action writes: the file ("~/.zshrc"), "your GNOME settings" for dconf keys, else ""."""
    change = getattr(action, "change", None)
    target = getattr(change, "target", None) or getattr(action, "path", "")
    if target:
        return short_path(str(target))
    if action.kind == "dconf":
        return "your GNOME settings"
    for line in (action.diff or "").splitlines():  # the "---" side of a diff is the file being overwritten
        if line.startswith("--- ") and line[4:].strip() not in ("", "/dev/null"):
            return short_path(line[4:].strip().split("\t")[0].split(" ")[0])
    return ""


def overwrite_prompt(targets: Sequence[str]) -> str:
    """One known target is named ("Overwrite ~/.zshrc?"); otherwise the count ("Overwrite 3 files?")."""
    unique = list(dict.fromkeys(targets))
    if len(unique) == 1 and unique[0]:
        for name in (unique[0], os.path.basename(unique[0].rstrip("/"))):
            if len(f"Overwrite {name}?") <= QUESTION_MAX:
                return f"Overwrite {name}?"
    count = len(unique) if all(unique) else len(targets)
    return f"Overwrite {count} file{'s' if count != 1 else ''}?"


def remove_prompt(packages: Sequence[str]) -> str:
    if len(packages) == 1 and len(f"Remove {packages[0]}?") <= QUESTION_MAX:
        return f"Remove {packages[0]}?"
    return f"Remove {len(packages)} package{'s' if len(packages) != 1 else ''}?"


def one_way_prompt(count: int) -> str:
    return "Run the one-way step?" if count == 1 else f"Run {count} one-way steps?"


# ------------------------------------------------------------ reviews (K-201: AUR PKGBUILD before the build)
def reviews(plan: Plan) -> list[Review]:
    """The distinct reviews the plan's actions carry, in plan order."""
    return list({id(a.review): a.review for a in plan.actions if a.review is not None}.values())


def drop_review(plan: Plan, review: Review) -> None:
    """Not approved (a "no", or a batch run that never asks): every action carrying ``review`` leaves the plan."""
    plan.actions = [a for a in plan.actions if a.review is not review]


class BatchFlow(_Base):
    """`linop apply` (saved profile, one confirmation or --yes) and `linop plan` (dry run, SYS-017/018)."""

    def run(self, modules: Sequence[Module], *, yes: bool = False) -> FlowOutcome:
        ctx = self.ctx
        outcome = FlowOutcome()
        enabled = [m for m in modules if ctx.profile.module_enabled(m.id)]
        self._start("batch", enabled)
        self._derive_choices(modules)
        for module in enabled:
            planned = self._already_done(module) or self._skipped(module) or self._plan(module)
            if isinstance(planned, ModuleResult):
                outcome.results.append(planned)
            elif not planned.empty:
                outcome.planned.append((module, planned))
            else:
                self._tell(module, planned)
                outcome.results.append(ModuleResult(module.id))
        self.ui.show_plans(outcome.planned, ctx.verbose)
        if ctx.dry_run:
            ctx.log.info("Dry run: nothing was changed.")
            return self._finish(outcome)
        if not outcome.planned:
            ctx.log.info("Nothing to do.")
            return self._finish(outcome)
        if not yes and not self.ui.confirm(f"Apply {len(outcome.planned)} module(s)?", False):
            ctx.journal.record("", RUN, SKIPPED, phase="confirm", message="not confirmed")
            raise UserAbort("not confirmed; nothing was changed")
        ctx.facts[RUN_PLANS_FACT] = [(m.id, p) for m, p in outcome.planned]
        self._prepare_first([p for _, p in outcome.planned])
        with self._listing(enabled, outcome.results) as rows:
            for module, plan in outcome.planned:
                self._keep_sudo(plan)
                rows.start(module.id)
                self._prepare_once(plan)
                result = self._apply(module, plan)
                result.messages += self._not_reviewed.get(module.id, [])
                rows.finish(module.id, result)
                outcome.results.append(result)
        self._finish(outcome)
        self._offer_reboot(outcome, ask=not yes)
        return outcome

    def _derive_choices(self, modules: Sequence[Module]) -> None:
        """The staged flow sets ``choice:<group>`` from the pick; batch reads it from the saved values (v4.1.2 4)."""
        for group in dict.fromkeys(m.choice_group for m in modules if m.choice_group):
            for m in modules:
                chosen = m.chosen_answers() if m.choice_group == group else {}
                section = self.ctx.profile.section(m.profile_section)
                if chosen and all(section.get(k) == v for k, v in chosen.items()):
                    self.ctx.facts[f"choice:{group}"] = m.id
                    break

    def _skipped(self, module: Module) -> ModuleResult | None:
        reason = module.skip_reason(self.ctx)
        if not reason:
            return None
        self.ctx.log.info(f"{module.title}: skipped — {reason}")
        self.ctx.journal.record(module.id, MODULE, SKIPPED, phase="plan", message=reason)
        return ModuleResult(module.id, status=SKIPPED, messages=[reason])

    def _plan(self, module: Module) -> Plan | ModuleResult:
        ctx = self.ctx
        try:
            ctx.facts[module.id] = module.detect(ctx)
            answers = module.default_answers(ctx)
        except (LinopError, OSError) as exc:  # v4.1.2 102
            ctx.log.error(f"{module.title}: {os_reason(exc)}")
            ctx.journal.record(module.id, MODULE, FAILED, phase="detect", message=os_reason(exc))
            return ModuleResult(module.id, status=FAILED, messages=[os_reason(exc)])
        problems = module.validate(ctx, answers)
        for p in problems:
            (ctx.log.error if p.blocking else ctx.log.warning)(f"{module.title}: {p.message}")
        if any(p.blocking for p in problems):
            ctx.journal.record(module.id, MODULE, SKIPPED, phase="validate",
                               message="; ".join(p.message for p in problems if p.blocking))
            return ModuleResult(module.id, status=SKIPPED, messages=[p.message for p in problems])
        try:
            plan = self._trim(module.plan(ctx, answers))
        except (LinopError, OSError) as exc:  # a planning error is a failure (ARCHITECTURE §13)
            ctx.log.error(f"{module.title}: planning failed: {os_reason(exc)}")
            ctx.journal.record(module.id, MODULE, FAILED, phase="plan", message=os_reason(exc))
            return ModuleResult(module.id, status=FAILED, messages=[f"planning failed: {os_reason(exc)}"])
        # K-201: a batch run never asks the PKGBUILD question, so the AUR build is left out and reported
        skipped: list[str] = []
        for review in reviews(plan):
            drop_review(plan, review)
            skipped.append(review.skipped)
            ctx.journal.record(module.id, "review", SKIPPED, phase="plan", message=review.skipped)
        plan.notes += skipped
        if skipped and plan.empty:
            return ModuleResult(module.id, status=SKIPPED, messages=skipped)
        self._not_reviewed[module.id] = skipped
        ctx.journal.record(module.id, MODULE, "planned", phase="plan", actions=[a.id for a in plan.actions])
        return plan


# ------------------------------------------------------------ overview (D39, v4.3.0: `linop`, `linop install`)
OVERVIEW = "overview"  # journal flow name (resume / rollback know it, REC-009)
STALE = "changed since the summary — run again"
# A module the screen offers although it cannot apply yet, because an earlier module of the same run installs what
# it needs (ui/overview.py APPS_DEPENDENT): module id -> (the module that provides it, the summary note). Its summary
# plan is a placeholder; it is planned again right before it applies, so the real step runs then.
WAITS_FOR = {END_SNAPSHOT: ("apps.install", "Timeshift will be installed by Applications")}


class Selection(Protocol):
    """What the overview screen returns (ui/overview.py ``OverviewResult``); core does not import ui."""

    started: bool
    selected: list[str]
    answers: dict[str, dict[str, Any]]
    profile: Any


def attention(plan: Plan) -> list[tuple[str, str]]:
    """The steps the summary's attention block names: ``("overwrite", target)``, ``("remove", package)``,
    ``("one-way", step)``. The same keys decide whether a plan made again before applying is stale."""
    keys: list[tuple[str, str]] = []
    for action in plan.actions:
        if action.diff:
            keys.append(("overwrite", overwrite_target(action) or action.id))
        keys += [("remove", name) for name in action.removes]
        if action.one_way:
            keys.append(("one-way", action.description))
    return list(dict.fromkeys(keys))


def attention_lines(keys: Sequence[tuple[str, str]]) -> list[str]:
    """``overwrites 2 files (…):`` + one line per file (v4.3.2) · ``removes 3 packages: a, b, c`` ·
    ``one-way: <step>``."""
    lines: list[str] = []
    overwrites = list(dict.fromkeys(t for k, t in keys if k == "overwrite"))
    if overwrites:
        plural = "s" if len(overwrites) != 1 else ""
        lines.append(f"overwrites {len(overwrites)} file{plural} "
                     f"(linop rollback restores {'them' if plural else 'it'}):")
        lines += [f"  {target}" for target in overwrites]
    removes = list(dict.fromkeys(t for k, t in keys if k == "remove"))
    if removes:
        plural = "s" if len(removes) != 1 else ""
        lines.append(f"removes {len(removes)} package{plural}: {', '.join(removes)} (not rolled back)")
    lines += [f"one-way: {t} (linop rollback cannot undo this)" for k, t in keys if k == "one-way"]
    return lines


def apply_prompt(count: int) -> str:
    return f"Apply {count} module{'s' if count != 1 else ''}?"


# D38 g in the overview flow (V431 #1): the one shared Flathub yes is asked at the summary stage, before the ONE
# confirmation. The run's PackageManager (``ctx.facts["package_manager"]``) collects, per module, the packages whose
# Flatpak waits for that yes (``flathub_wanted``); core reads it by duck typing (it never imports ``package``).
FLATHUB = "flathub"  # the source name in [apps.install] approved_repos (package.FLATHUB)
PACKAGE_MANAGER_FACT = "package_manager"  # fonts/manager.py package_manager(ctx)
FLATHUB_LATER_FACT = "flathub_later"  # read there: no Flathub "needs your yes" / "not approved" plan notes here


def flathub_prompt(count: int) -> str:
    return f"Add Flathub for {count} app{'s' if count != 1 else ''}?"


def flathub_declined(names: Sequence[str]) -> str:
    return f"skipped: Flathub not approved — {', '.join(names)}"


def new_actions(old: Sequence[Action], new: Sequence[Action]) -> list[Action]:
    """What the user has not seen yet of a plan made again (V17): unchanged steps are left out, a package step that
    only grew shows just the added packages (``+ flatpak``). Display only: the plan itself is never changed."""
    seen = {(a.id, tuple(a.argv)) for a in old}
    before = {a.id: a.argv for a in old if a.kind == "package"}
    out: list[Action] = []
    for action in new:
        if (action.id, tuple(action.argv)) in seen:
            continue
        shown = before.get(action.id)
        if action.kind == "package" and shown and set(shown) <= set(action.argv):
            added = [arg for arg in action.argv if arg not in shown]
            action = replace(action, description=f"+ {', '.join(added)}",
                             details=[d for d in action.details if any(name in d for name in added)])
        out.append(action)
    return out


class OverviewFlow(BatchFlow):
    """Interactive `linop` after the overview screen (D39): the selection is saved, every ticked module is planned,
    ONE summary with an attention block, the one Flathub question (D38 g, only when a Flatpak waits for it), the
    PKGBUILD reviews, ONE confirmation, then every module is applied in order with no further question (only the
    sudo password).

    ``run(modules, selection)``: ``modules`` = the flow (``registry.flow()``), ``selection`` = the screen's result.
    Not started (q / Ctrl+C) -> nothing is saved, an empty outcome (exit OK). A "no" to the confirmation raises
    ``UserAbort`` like `linop apply` (the selection stays saved). Stale-plan guard: each module is planned again
    right before it applies; a step whose overwrite / removal / ONE-WAY key the summary did not show is not applied
    and is reported (``STALE``); an AUR step whose review the summary did not approve never runs."""

    def run(  # type: ignore[override]
        self, modules: Sequence[Module], selection: Selection | None = None,
    ) -> FlowOutcome:
        ctx = self.ctx
        outcome = FlowOutcome()
        if selection is None or not selection.started:  # q / Ctrl+C: nothing saved, nothing planned
            return outcome
        if selection.profile is not None:
            ctx.profile = selection.profile
        ctx.profile.save(dry_run=ctx.dry_run)  # before the summary: a "no" keeps the selection (D39)
        by_id = {m.id: m for m in modules}
        chosen = [by_id[i] for i in dict.fromkeys(selection.selected) if i in by_id]
        order = {m.id: n for n, m in enumerate(modules)}
        chosen.sort(key=lambda m: order[m.id])
        self._answers = {m.id: dict(selection.answers.get(m.id) or {}) for m in chosen}
        self._selected = {m.id for m in chosen}
        self._shown: dict[str, set[tuple[str, str]]] = {}  # module id -> attention keys of its summary plan
        self._approved: dict[str, set[str]] = {}  # module id -> ids of reviewed steps the user approved
        self._chosen = chosen
        self._start(OVERVIEW, chosen)
        self._set_choices(modules)
        ctx.facts[FLATHUB_LATER_FACT] = True  # the plans leave the Flathub notes to this flow's own question
        pm = ctx.facts.get(PACKAGE_MANAGER_FACT)
        if hasattr(pm, "flathub_later"):  # built before the run: tell it too (package_manager(ctx) reads the fact)
            pm.flathub_later = True
        wanted = getattr(pm, "flathub_wanted", None)
        if isinstance(wanted, dict):  # only this run's summary plans count
            wanted.clear()
        for module in chosen:
            planned = self._already_done(module) or self._summary_plan(module)
            if isinstance(planned, ModuleResult):
                outcome.results.append(planned)
            elif not planned.empty:
                outcome.planned.append((module, planned))
            else:
                self._tell(module, planned)
                outcome.results.append(ModuleResult(module.id))
        self.ui.show_plans(outcome.planned, ctx.verbose)
        self._show_attention([k for _, plan in outcome.planned for k in attention(plan)])
        if ctx.dry_run:  # like the PKGBUILD reviews: no question in a dry run, the summary names what waits
            names = self._flathub_names(self._flathub_wanted(outcome))
            if names and self._flathub_refused():
                ctx.log.info(flathub_declined(names))
            elif names:
                ctx.log.info(f"Flathub needs your yes for {', '.join(names)}: asked before applying")
            ctx.log.info("Dry run: nothing was changed.")
            return self._finish(outcome)
        self._flathub(outcome)  # before the reviews: a yes plans modules again, their AUR steps are then reviewed
        self._reviews(outcome)
        if not outcome.planned:
            ctx.log.info("Nothing to do.")
            return self._finish(outcome)
        keys = [k for _, plan in outcome.planned for k in attention(plan)]
        if not self.ui.confirm(apply_prompt(len(outcome.planned)), not keys):
            ctx.journal.record("", RUN, SKIPPED, phase="confirm", message="not confirmed")
            raise UserAbort("not confirmed; nothing was changed")
        for module, plan in outcome.planned:
            self._shown[module.id] = set(attention(plan))
            self._approved[module.id] = {a.id for a in plan.actions if a.review is not None}
        ctx.facts[RUN_PLANS_FACT] = [(m.id, p) for m, p in outcome.planned]
        self._prepare_first([p for _, p in outcome.planned])
        with self._listing(chosen, outcome.results) as rows:
            for module, summary in outcome.planned:
                self._keep_sudo(summary)
                rows.start(module.id)
                result = self._apply_again(module, summary)
                rows.finish(module.id, result)
                outcome.results.append(result)
        self._finish(outcome)
        self._offer_reboot(outcome, ask=False)  # D39: no question after the confirmation; the report says so
        return outcome

    # ------------------------------------------------------------ planning
    def _set_choices(self, modules: Sequence[Module]) -> None:
        """``choice:<group>`` = the selected member ("" = Skip), as the screen and the staged pick set it."""
        for group in dict.fromkeys(m.choice_group for m in modules if m.choice_group):
            picked = next((m.id for m in modules if m.choice_group == group and m.id in self._selected), "")
            self.ctx.facts[f"choice:{group}"] = picked

    def _waits(self, module: Module) -> str:
        """The summary note when an earlier selected module provides what this one needs; else ""."""
        provider, note = WAITS_FOR.get(module.id, ("", ""))
        return note if provider in self._selected else ""

    def _make_plan(self, module: Module, phase: str) -> Plan | ModuleResult:
        ctx = self.ctx
        try:
            ctx.facts[module.id] = module.detect(ctx)
            answers = self._answers.get(module.id) or module.default_answers(ctx)
        except (LinopError, OSError) as exc:
            ctx.log.error(f"{module.title}: {os_reason(exc)}")
            ctx.journal.record(module.id, MODULE, FAILED, phase="detect", message=os_reason(exc))
            return ModuleResult(module.id, status=FAILED, messages=[os_reason(exc)])
        self._answers[module.id] = answers
        problems = module.validate(ctx, answers)
        if phase == "plan":  # printed once, with the summary
            for p in problems:
                (ctx.log.error if p.blocking else ctx.log.warning)(f"{module.title}: {p.message}")
        if any(p.blocking for p in problems):
            ctx.journal.record(module.id, MODULE, SKIPPED, phase="validate",
                               message="; ".join(p.message for p in problems if p.blocking))
            return ModuleResult(module.id, status=SKIPPED, messages=[p.message for p in problems])
        try:
            return self._trim(module.plan(ctx, answers))
        except (LinopError, OSError) as exc:  # a planning error is a failure (ARCHITECTURE §13)
            ctx.log.error(f"{module.title}: planning failed: {os_reason(exc)}")
            ctx.journal.record(module.id, MODULE, FAILED, phase=phase, message=os_reason(exc))
            return ModuleResult(module.id, status=FAILED, messages=[f"planning failed: {os_reason(exc)}"])

    def _summary_plan(self, module: Module) -> Plan | ModuleResult:
        """Planned before any module applies (D39). A module that waits for an earlier one gets a placeholder."""
        note = self._waits(module)
        if not note:
            skipped = self._skipped(module)
            if skipped is not None:
                return skipped
        planned = self._make_plan(module, "plan")
        if note and isinstance(planned, Plan) and planned.empty:
            # the summary line names it (a plain note shows only with -v); planned again before it applies
            planned = Plan(module.id, [Action(f"{module.id}.later", f"{module.ask or module.title} ({note})",
                                              argv=())],
                           notes=[f"{note}; planned again right before it applies"])
        if isinstance(planned, Plan):
            self.ctx.journal.record(module.id, MODULE, "planned", phase="plan",
                                    actions=[a.id for a in planned.actions])
        return planned

    def _show_attention(self, keys: Sequence[tuple[str, str]]) -> None:
        lines = attention_lines(keys)
        if lines:
            self.ctx.log.warning("Attention:")
        for line in lines:
            self.ctx.log.warning(f"  {line}")

    def _flathub_wanted(self, outcome: FlowOutcome) -> dict[str, list[str]]:
        """Module id -> package ids whose Flatpak waits for the Flathub yes, for the modules of this summary."""
        wanted = getattr(self.ctx.facts.get(PACKAGE_MANAGER_FACT), "flathub_wanted", None)
        if not isinstance(wanted, dict):
            return {}
        here = {m.id for m, _ in outcome.planned} | {r.module_id for r in outcome.results if r.status == COMPLETED}
        return {mid: list(names) for mid, names in wanted.items() if mid in here and names}

    @staticmethod
    def _flathub_names(wanted: dict[str, list[str]]) -> list[str]:
        return list(dict.fromkeys(n for names in wanted.values() for n in names))

    def _flathub_refused(self) -> bool:
        """The user already said no to Flathub in this run (Applications row, V16): it is not asked again."""
        return FLATHUB in self.ctx.facts.get(DECLINED_FACT, ())

    def _flathub(self, outcome: FlowOutcome) -> None:
        """D38 g at the summary stage: ONE Flathub question for every module of the run (never when the profile
        already allows Flathub — the planner then needs no yes). Yes -> saved in the profile, the modules that wait
        for it are planned again and their new steps printed under the summary. No -> nothing is added, each module
        reports the names it skipped; the profile is not changed. A no already given in this run (V16) is not
        asked again: the summary names what it skips."""
        wanted = self._flathub_wanted(outcome)
        names = self._flathub_names(wanted)
        if not names:
            return
        ctx = self.ctx
        refused = self._flathub_refused()
        if refused:
            ctx.log.info(flathub_declined(names))
        else:
            self.ui.detail(f"Flathub (Flatpak apps) is needed for: {', '.join(names)}")
        if refused or not self.ui.confirm(flathub_prompt(len(names)), False):
            for mid, skipped in wanted.items():
                message = flathub_declined(skipped)
                ctx.journal.record(mid, "flathub", SKIPPED, phase="confirm", message=message)
                self._not_reviewed.setdefault(mid, []).append(message)
                for result in outcome.results:
                    if result.module_id == mid:  # nothing else to do: the report still names what was left out
                        result.messages.append(message)
                        result.status = SKIPPED
            return
        ctx.profile.set(APPROVED_SECTION, APPROVED_KEY, sorted({*approved_repos(ctx.profile), FLATHUB}))
        ctx.profile.save(dry_run=ctx.dry_run)
        ctx.journal.record("", "flathub", COMPLETED, phase="confirm", modules=list(wanted))
        before = [k for _, plan in outcome.planned for k in attention(plan)]
        old = {m.id: plan for m, plan in outcome.planned}
        outcome.results = [r for r in outcome.results if r.module_id not in wanted]
        planned: list[tuple[Module, Plan]] = []
        added: list[tuple[Module, Plan]] = []
        for module in self._chosen:
            if module.id not in wanted:
                if module.id in old:
                    planned.append((module, old[module.id]))
                continue
            new = self._summary_plan(module)
            if isinstance(new, ModuleResult):
                outcome.results.append(new)
                continue
            if new.empty:
                outcome.results.append(ModuleResult(module.id))
                continue
            planned.append((module, new))
            extra = new_actions(old[module.id].actions if module.id in old else [], new.actions)
            if extra:
                added.append((module, Plan(module.id, extra)))
        outcome.planned = planned
        if added:  # only the new lines (Flathub remote, Flatpak installs), not the whole summary again
            self.ui.show_plans(added, ctx.verbose)
        self._show_attention([k for _, plan in planned for k in attention(plan) if k not in before])

    def _reviews(self, outcome: FlowOutcome) -> None:
        """K-201 in the summary stage: every PKGBUILD printed and asked before the ONE confirmation; a "no" takes
        the build out of the plan and reports it — nothing is dropped silently."""
        kept: list[tuple[Module, Plan]] = []
        for module, plan in outcome.planned:
            declined: list[str] = []
            for review in reviews(plan):
                for title, text in review.texts():
                    self.ctx.log.block(title, text)
                if not bool(self.ui.ask(review.question, review.question.default)):
                    drop_review(plan, review)
                    declined.append(review.skipped)
                    self.ctx.journal.record(module.id, "review", SKIPPED, phase="confirm", message=review.skipped)
            messages = self._not_reviewed.setdefault(module.id, [])  # may already name a Flathub "no"
            messages += declined
            if declined and plan.empty:
                outcome.results.append(ModuleResult(module.id, status=SKIPPED, messages=list(messages)))
            else:
                kept.append((module, plan))
        outcome.planned = kept

    # ------------------------------------------------------------ applying
    def _apply_again(self, module: Module, summary: Plan) -> ModuleResult:
        """Plan again right before applying (stale-plan guard), then apply what the summary covered."""
        ctx = self.ctx
        plan = self._make_plan(module, "apply")
        if isinstance(plan, ModuleResult):
            return plan
        shown, approved = self._shown.get(module.id, set()), self._approved.get(module.id, set())
        summary_ids = {a.id for a in summary.actions}
        stale: list[str] = []
        kept: list[Action] = []
        for action in plan.actions:
            if action.review is not None and action.id not in approved:  # never read and approved in the summary
                if action.id not in summary_ids:  # a declined build is already reported
                    stale.append(action.description)
                continue
            new = [k for k in attention(Plan(module.id, [action])) if k not in shown]
            if new:  # D10: a file whose diff was not shown is not written; no new question is asked
                stale.append(", ".join(f"{kind} {target}" for kind, target in new))
                continue
            kept.append(action)
        plan.actions = kept
        messages = list(self._not_reviewed.get(module.id, []))
        for what in stale:
            message = f"{what}: {STALE}"
            ctx.log.record("warning", f"{module.title}: {message}")  # the screen: the reason on its row (v4.3.2)
            ctx.journal.record(module.id, "stale", SKIPPED, phase="apply", message=message)
            messages.append(message)
        if plan.empty:
            notes = [n for n in plan.notes if n.startswith("no snapshot")]  # e.g. Timeshift did not get installed
            status = SKIPPED if stale or notes else COMPLETED
            ctx.journal.record(module.id, MODULE, status, phase="apply",
                               message=STALE if stale else "; ".join(notes) or "nothing to do")
            return ModuleResult(module.id, status=status, messages=messages + notes)
        self._prepare_once(plan)
        result = self._apply(module, plan)
        result.messages += messages
        return result
