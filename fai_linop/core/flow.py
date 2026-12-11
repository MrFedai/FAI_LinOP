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
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from fai_linop.core.errors import ExitCode, LinopError, UserAbort
from fai_linop.core.log import brief
from fai_linop.core.module import Action, Check, Context, Module, ModuleResult, Plan, Question, Review
from fai_linop.core.preflight import Preflight
from fai_linop.core.profile import MODULES
from fai_linop.core.runner import os_reason
from fai_linop.core.state import COMPLETED, FAILED, MODULE, RUN, SKIPPED, STARTED

NO_SNAPSHOT = "no filesystem snapshot hook for this run; per-file backups only"
# the summary line of the first applied module when no snapshot was taken (the log has the reason)
SNAPSHOT_NONE = "no snapshot: per-file backups only"
SNAPSHOT_FAILED = "snapshot failed: per-file backups only"


class Interaction(Protocol):
    def detail(self, text: str) -> None: ...  # the dim line printed before a question (D37); empty = nothing

    def confirm(self, prompt: str, default: bool) -> bool: ...

    def ask(self, question: Question, default: Any) -> Any: ...

    def show_plan(self, module: Module, plan: Plan, verbose: bool) -> None: ...

    def show_plans(self, items: Sequence[tuple[Module, Plan]], verbose: bool) -> None: ...

    def show_report(self, results: Sequence[ModuleResult], dry_run: bool) -> None: ...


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
        self._prepared = False
        self._snapshot_note = ""  # shown once, in the summary row of the first applied module
        self._not_reviewed: dict[str, list[str]] = {}  # batch: module id -> reviews left out (K-201)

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

    def _trim(self, plan: Plan) -> Plan:
        return plan if self.resume is None else self.resume.trim(plan)

    # ------------------------------------------------------------ shared
    def _prepare_once(self, plan: Plan) -> None:
        """Preflight + snapshot once, right before the first module that really changes something (D30)."""
        if self._prepared or self.ctx.dry_run or not plan.mutating:
            return
        self._prepared = True
        journal = self.ctx.journal
        journal.record("", "preflight", STARTED, phase="preflight")
        try:
            results = self.preflight.run(needs_network=plan.needs_network)
        except LinopError:
            journal.record("", "preflight", FAILED, phase="preflight",
                           checks=[r.__dict__ for r in self.preflight.results])
            journal.record("", RUN, FAILED, phase="preflight")  # the run ended: "failed", not "interrupted"
            raise
        journal.record("", "preflight", COMPLETED, phase="preflight", checks=[r.__dict__ for r in results])
        if self.snapshot is None:
            self.ctx.log.warning(NO_SNAPSHOT)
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
            ctx.log.error(f"{module.title}: {os_reason(exc)}")  # fails, its journal entry closes, the next runs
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
        ctx.journal.record(module.id, MODULE, result.status if result.status != "partial" else FAILED,
                           phase="verify", done=result.done, failed=result.failed, messages=result.messages)
        if result.status == COMPLETED:
            if ctx.dry_run:  # nothing was changed: "done" would be a lie (v4.1.2 9)
                count = len(plan.actions)
                ctx.log.success(f"{module.title}: planned, would change {count} item{'s' if count != 1 else ''}")
            else:
                ctx.log.success(f"{module.title}: done")
        return result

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
                ctx.log.success(f"{module.title}: nothing to do")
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
            ctx.log.success(f"{module.title}: already as configured, nothing to do")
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
            if not self.ui.confirm(overwrite_prompt(overwrites), True):
                ctx.journal.record(module.id, MODULE, SKIPPED, phase="confirm", message="overwrite not confirmed")
                return ModuleResult(module.id, status=SKIPPED, messages=["not confirmed"])
        one_way = [a for a in plan.actions if a.one_way]
        if one_way:
            self.ui.detail("linop rollback cannot undo this")
            if not self.ui.confirm(one_way_prompt(len(one_way)), True):
                ctx.journal.record(module.id, MODULE, SKIPPED, phase="confirm", message="one-way step not confirmed")
                return ModuleResult(module.id, status=SKIPPED, messages=["not confirmed"])
        self._prepare_once(plan)
        result = self._apply(module, plan)
        result.messages += not_reviewed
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
        for module, plan in outcome.planned:
            self._prepare_once(plan)
            result = self._apply(module, plan)
            result.messages += self._not_reviewed.get(module.id, [])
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
