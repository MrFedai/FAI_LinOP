"""AUR PKGBUILD review (K-201, owner 2026-12-11): before an AUR build the PKGBUILD is printed and
``aur_review_ok`` is asked (default no). A "no" leaves every AUR step out (helper bootstrap included) and reports
it; a batch run (`linop apply`, `--yes`, `linop resume`) never asks and leaves them out too. The question follows
the D37 short-question rule. FakeRunner + tmp HOME only: the real system is never touched."""

from __future__ import annotations

import io

from fai_linop.core.flow import BatchFlow, StagedFlow, drop_review, reviews
from fai_linop.core.module import Action, Module, Plan, Question, Review
from fai_linop.core.preflight import CheckResult, Preflight
from fai_linop.desktop.gnome import CLIPBOARD_PKG
from fai_linop.package.aur import AUR_PKGBUILD, AurProvider
from fai_linop.ui.menu import ConsoleUI
from helpers import output
from test_gnome import gnome_ctx, module_for
from test_package_manager import fake, manager, only_reads
from test_short_questions import check_line

PKGBUILD = "pkgname=gnome-shell-extension-clipboard-indicator\npkgver=65\ndepends=('gnome-shell')\n"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def preflight(ctx):
    return Preflight(ctx.runner, ctx.log, disk=lambda: CheckResult("disk", True, "ok"),
                     network=lambda required: CheckResult("network", True, "ok"),
                     sudo=lambda runner: CheckResult("sudo", True, "ok"), speed=None)


def staged(ctx, modules, answers):
    return StagedFlow(ctx, ConsoleUI(ctx.log, stream=io.StringIO(answers)), preflight(ctx)).run(modules)


def batch(ctx, modules, *, yes=True):
    return BatchFlow(ctx, ConsoleUI(ctx.log, stream=io.StringIO("")), preflight(ctx)).run(modules, yes=yes)


def calls(runner, *prefix):
    return [c.argv for c in runner.calls if c.argv[:len(prefix)] == prefix]


# ------------------------------------------------------------------ the question itself (D37)
def test_review_question_is_short_default_no_with_a_detail_line():
    q = AurProvider.review_question(["yay-bin", "google-chrome"])
    check_line(q.prompt, "aur_review_ok")
    assert q.key == "aur_review_ok" and q.kind == "bool" and q.default is False
    assert q.detail.startswith("read the PKGBUILD above: yay-bin, google-chrome")


# ------------------------------------------------------------------ the flow, with a plain module
class Builder(Module):
    """Plans one native step and one AUR step that carries a review."""

    id, title, ask, summary = "demo.builder", "Builder", "Build things", "builds things"

    def __init__(self, shown):
        self.shown = shown

    def plan(self, ctx, answers):
        def texts():
            self.shown.append("fetched")
            return [("PKGBUILD of foo", "pkgname=foo\nbuild() { make; }\n")]

        review = Review(Question("aur_review_ok", "Build and install from the AUR?", default=False,
                                 detail="read the PKGBUILD above"), texts, skipped="skipped: foo needs your review")
        return Plan(self.id, [Action("native", "install bar", argv=("pkg-install", "bar")),
                              Action("aur.install", "build foo", argv=("aur-build", "foo"), review=review)])


def test_staged_no_leaves_the_aur_step_out_and_reports_it(make_ctx, console):
    ctx, shown = make_ctx(dry_run=True), []
    outcome = staged(ctx, [Builder(shown)], "y\n\n")  # Enter = the default (no)
    text = output(console)
    assert shown == ["fetched"]
    assert text.index("pkgname=foo") < text.index("read the PKGBUILD above") < text.index(
        ">> Build and install from the AUR? [y/n] (n): ")
    assert calls(ctx.runner, "aur-build") == [] and calls(ctx.runner, "pkg-install") != []
    (result,) = outcome.results
    assert result.status == "completed" and "skipped: foo needs your review" in result.messages
    assert any(e["action"] == "review" and e["status"] == "skipped" for e in ctx.journal.entries)


def test_staged_yes_builds_after_the_pkgbuild_was_shown(make_ctx, console):
    ctx, shown = make_ctx(dry_run=True), []
    outcome = staged(ctx, [Builder(shown)], "y\ny\n")
    assert shown == ["fetched"] and "build() { make; }" in output(console)
    assert calls(ctx.runner, "aur-build") == [("aur-build", "foo")]
    assert not any("needs your review" in m for m in outcome.results[0].messages)


def test_staged_no_with_only_aur_steps_skips_the_module(make_ctx):
    class OnlyAur(Builder):
        def plan(self, ctx, answers):
            plan = super().plan(ctx, answers)
            plan.actions = plan.actions[1:]
            return plan

    ctx = make_ctx(dry_run=True)
    (result,) = staged(ctx, [OnlyAur([])], "y\nn\n").results
    assert result.status == "skipped" and result.messages == ["skipped: foo needs your review"]
    assert ctx.runner.calls == []


def test_batch_never_asks_leaves_the_aur_step_out_and_reports_it(make_ctx, console):
    ctx, shown = make_ctx(dry_run=False, profile_text='[modules]\n"demo.builder" = true\n'), []
    outcome = batch(ctx, [Builder(shown)])
    assert shown == []  # nothing fetched, nothing asked
    assert "Build and install from the AUR?" not in output(console)
    assert calls(ctx.runner, "aur-build") == [] and calls(ctx.runner, "pkg-install") == [("pkg-install", "bar")]
    (result,) = outcome.results
    assert "skipped: foo needs your review" in result.messages
    assert any(e["action"] == "review" and e["status"] == "skipped" for e in ctx.journal.entries)


def test_batch_dry_run_plan_shows_the_skip(make_ctx, console):
    ctx = make_ctx(dry_run=True, profile_text='[modules]\n"demo.builder" = true\n')
    batch(ctx, [Builder([])], yes=False)
    assert "foo needs your review" in output(console)


def test_reviews_are_distinct_and_dropped_together():
    review = Review(Question("k", "Ok?"), list, skipped="x")
    plan = Plan("m", [Action("a", "a", review=review), Action("b", "b"), Action("c", "c", review=review)])
    assert reviews(plan) == [review]
    drop_review(plan, review)
    assert [a.id for a in plan.actions] == ["b"]


# ------------------------------------------------------------------ the planner: bootstrap + install, one review
def test_bootstrap_and_install_carry_one_review_bootstrap_first(tmp_path):
    runner = fake("arch")  # no AUR helper installed: yay-bin is built first (F15)
    pm = manager("arch", runner, tmp_path, aur_commit=COMMIT)
    plan = pm.plan_install(["google-chrome"], approved={"aur"})
    aur_steps = [a for a in plan.actions if a.id.startswith("aur.")]
    assert [a.id for a in aur_steps] == ["aur.prereqs", "aur.clean-workdir", "aur.clone", "aur.pin", "aur.build",
                                         "aur.install"]
    assert {id(a.review) for a in aur_steps} == {id(aur_steps[0].review)} and aur_steps[0].review is not None
    review = aur_steps[0].review
    assert review.question.detail.startswith("read the PKGBUILD above: yay-bin, google-chrome")
    assert only_reads(runner) and calls(runner, "curl") == []  # planning downloads no PKGBUILD

    runner.on(["curl"], prefix=True, stdout="pkgname=x\n")
    titles = [t for t, _ in review.texts()]
    assert titles == ["PKGBUILD of yay-bin", "PKGBUILD of google-chrome"]
    urls = [c[-1] for c in calls(runner, "curl")]
    assert urls == [AUR_PKGBUILD.format(pkg="yay-bin") + f"&id={COMMIT}", AUR_PKGBUILD.format(pkg="google-chrome")]
    assert only_reads(runner)


def test_staged_no_drops_the_whole_bootstrap(make_ctx, tmp_path):
    class Chrome(Module):
        id, title, ask, summary = "demo.chrome", "Chrome", "Install Chrome", "from the AUR"

        def plan(self, ctx, answers):
            return manager("arch", ctx.runner, tmp_path).plan_install(["google-chrome"], approved={"aur"},
                                                                      module_id=self.id)

    runner = fake("arch")
    runner.on(["curl"], prefix=True, stdout="pkgname=x\n")
    ctx = make_ctx(dry_run=True, runner=runner)
    (result,) = staged(ctx, [Chrome()], "y\nn\n").results
    assert result.status == "skipped" and "yay-bin, google-chrome" in result.messages[0]
    assert not [c for c in runner.calls if c.mutating]  # no git clone, no makepkg, no yay -S


def test_missing_pkgbuild_says_where_to_read_it(tmp_path):
    runner = fake("arch", programs={"yay": "/usr/bin/yay"})
    runner.on(["yay", "-Gp", "google-chrome"], returncode=1)
    plan = manager("arch", runner, tmp_path).plan_install(["google-chrome"], approved={"aur"})
    (title, text), = plan.actions[-1].review.texts()
    assert title == "PKGBUILD of google-chrome"
    assert "https://aur.archlinux.org/packages/google-chrome" in text


# ------------------------------------------------------------------ GNOME: clipboard-indicator from the AUR
def gnome(make_ctx, tmp_path, dry_run=True, **kw):
    ctx, dconf = gnome_ctx(make_ctx, tmp_path, dry_run=dry_run, **kw)
    ctx.runner.on(["yay", "-Gp", CLIPBOARD_PKG], stdout=PKGBUILD)
    return ctx, module_for(tmp_path)


def yay_installs(runner):
    return [c for c in calls(runner, "yay", "-S") if CLIPBOARD_PKG in c]


def test_gnome_review_no_installs_nothing_from_the_aur(make_ctx, tmp_path, console):
    ctx, module = gnome(make_ctx, tmp_path)
    # module yes, clipboard yes (default), PKGBUILD review: Enter = no, overwrite GNOME settings: yes
    (result,) = staged(ctx, [module], "y\n\n\ny\n").results
    text = output(console)
    assert text.index("── PKGBUILD of gnome-shell-extension-clipboard-indicator ──") < text.index(
        "depends=('gnome-shell')") < text.index(">> Build and install from the AUR? [y/n] (n): ")
    assert yay_installs(ctx.runner) == []
    assert not calls(ctx.runner, "gnome-extensions", "enable")  # nothing built: nothing turned on
    assert any("needs your yes after its PKGBUILD review" in m for m in result.messages)
    assert calls(ctx.runner, "dconf", "load", "/")  # the GNOME settings themselves still apply


def test_gnome_review_yes_builds_after_the_pkgbuild(make_ctx, tmp_path, console):
    ctx, module = gnome(make_ctx, tmp_path)
    staged(ctx, [module], "y\n\ny\ny\n")
    text = output(console)
    assert text.index("pkgver=65") < text.index(">> Build and install from the AUR?")
    assert len(yay_installs(ctx.runner)) == 1


def test_gnome_apply_yes_without_saved_answers_skips_the_aur_build(make_ctx, tmp_path, console):
    """The old hole: clipboard default yes + approved AUR = an unreviewed build under `linop apply --yes`."""
    ctx, module = gnome(make_ctx, tmp_path, dry_run=False, profile='[modules]\n"desktop.gnome" = true\n')
    (result,) = batch(ctx, [module]).results
    assert yay_installs(ctx.runner) == [] and not calls(ctx.runner, "yay", "-Gp")
    assert any("needs your yes after its PKGBUILD review" in m for m in result.messages)
    assert "1 AUR build(s) need your yes after the PKGBUILD review" in output(console)
