"""M7 module ``apps.install``: plan (methods, approvals, de-dup, installed skipped, sizes, dependencies), apply
(batch → per-package retry, per-package result), services (APP-015) + rollback, checklist and the D30 flows.
FakeRunner + tmp_path only: nothing touches the real system."""

from __future__ import annotations

import io
import tomllib
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from m5kit import context, mutating, runner_for

from fai_linop.apps import install as install_module
from fai_linop.apps.catalog import PACKAGE_GROUPS, AppCatalog, dedupe
from fai_linop.apps.checklist import parse_numbers
from fai_linop.apps.install import AppsModule, approved_repos, install_names
from fai_linop.core.flow import BatchFlow, StagedFlow
from fai_linop.core.log import read_log
from fai_linop.core.module import Plan
from fai_linop.core.preflight import Preflight
from fai_linop.core.profile import validate_profile
from fai_linop.core.registry import default_registry
from fai_linop.core.runner import Result
from fai_linop.package.mapping import Catalog
from fai_linop.ui.menu import ConsoleUI
from helpers import output

BASE_NAMES = ["curl", "dosfstools", "git", "man-db", "man-pages", "ntfs-3g", "unzip", "wget", "zip"]
SYSTEMCTL = {"systemctl": "/usr/bin/systemctl"}


def profile(groups, extra=(), approved=None, custom="", enabled=False):
    """A profile; a former D28 preset name (essentials, power, …) is written as its apps in ``extra`` (owner
    2026-12-11: the only presets are base and recommended), so these tests keep their app mix."""
    catalog = AppCatalog.load()
    extra = dedupe([*(a for g in groups if g in PACKAGE_GROUPS for a in catalog.preset(g)), *extra])
    groups = [g for g in groups if g not in PACKAGE_GROUPS]
    text = f"[packages]\ngroups = {list(groups)!r}\nextra = {list(extra)!r}\n".replace("'", '"')
    if custom:
        text += f'custom_file = "{custom}"\n'
    if approved is not None:
        text += f'\n["apps.install"]\napproved_repos = {list(approved)!r}\n'.replace("'", '"')
    if enabled:
        text += '\n[modules]\n"apps.install" = true\n'
    return text


def setup(make_ctx, tmp_path, *, family="arch", text=None, installed=(), programs=None, dry_run=False, runner=None):
    runner = runner or runner_for(family, installed=installed, programs=programs)
    ctx = context(make_ctx, tmp_path, family=family, runner=runner, profile=text or profile(["base"]),
                  dry_run=dry_run)
    return AppsModule(), ctx, runner


def plan_of(module, ctx):
    answers = module.default_answers(ctx)
    assert not [p for p in module.validate(ctx, answers) if p.blocking]
    return module.plan(ctx, answers)


def ids(plan):
    return [a.id for a in plan.actions]


def action(plan, action_id):
    return next(a for a in plan.actions if a.id == action_id)


def notes(plan):
    return "\n".join(plan.notes)


# ------------------------------------------------------------------ registration
def test_registered_with_one_line_and_claims_the_m7_rows():
    module = default_registry().get("apps.install")
    assert isinstance(module, AppsModule) and module.menu == "apps" and module.profile_section == "packages"
    assert {"APP-001", "APP-014", "APP-015", "APP-016", "APP-017", "APP-018", "APP-019"} <= set(module.features)


# ------------------------------------------------------------------ plan
def test_arch_plan_methods_installed_skipped_and_unapproved_aur(make_ctx, tmp_path):
    text = profile(["base", "essentials"], extra=["firefox", "planify", "vim"], approved=["flathub"])
    module, ctx, runner = setup(make_ctx, tmp_path, text=text, installed={"git", "vim"})
    plan = plan_of(module, ctx)
    assert ids(plan) == ["pacman.install", "repo.flathub", "flatpak.install"]  # flatpak absent: remote after it
    names = install_names(action(plan, "pacman.install"), ctx.facts["package_manager"].native)
    assert "git" not in names and "vim" not in names  # installed: skipped (idempotent)
    assert names == sorted(set(names) - {"flatpak"}) + ["flatpak"]  # queue sorted; flatpak itself comes last
    assert {"firefox", "code", "telegram-desktop", "curl"} <= set(names)
    assert action(plan, "flatpak.install").argv[-1] == "io.github.alainm23.planify"
    text = notes(plan)
    assert "21 app(s) selected (presets: base; 12 single), 21 package(s) in the queue, 2 already installed" in text
    assert "not approved: google-chrome (aur)" in text and "not approved: localsend-bin (aur)" in text
    assert "choose 'Applications' in the menu to allow a source" in text
    assert not runner.executed_mutating  # planning only reads


def test_approved_aur_adds_the_helper_bootstrap_and_review(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, text=profile(["base", "essentials"], approved=["aur"]))
    plan = plan_of(module, ctx)
    assert "aur.clone" in ids(plan) and "aur.install" in ids(plan)
    assert action(plan, "aur.install").argv[-2:] == ("google-chrome", "localsend-bin")
    # K-201: every AUR step (bootstrap + install) carries one PKGBUILD review, asked by the flow before it runs
    reviews = {id(a.review) for a in plan.actions if a.id.startswith("aur.")}
    assert len(reviews) == 1 and None not in {a.review for a in plan.actions if a.id.startswith("aur.")}
    assert "google-chrome, localsend-bin" in action(plan, "aur.install").review.question.detail


def test_debian_plan_maps_names_flatpak_and_refuses_contrib(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, family="debian",
                                 text=profile(["base", "essentials", "privacy"],
                                              extra=["firefox", "networkmanager-openvpn", "torbrowser-launcher"],
                                              approved=["flathub"]))
    plan = plan_of(module, ctx)
    pm = ctx.facts["package_manager"]
    names = install_names(action(plan, "apt.install"), pm.native)
    assert "firefox-esr" in names and "network-manager-openvpn" in names
    assert "org.telegram.desktop" in action(plan, "flatpak.install").argv
    assert "torbrowser-launcher (debian-contrib)" in notes(plan)


def test_fedora_plan_leaves_out_unpackaged_apps_never_guesses(make_ctx, tmp_path):
    """Owner 2026-11-29: an app Fedora does not package is not offered or listed; the log file records it."""
    module, ctx, _ = setup(make_ctx, tmp_path, family="fedora", text=profile(["base", "cyber"]))
    plan = plan_of(module, ctx)
    text = notes(plan)
    assert "gobuster" not in text and "metasploit" not in text
    logged = ctx.log.path.read_text(encoding="utf-8") if getattr(ctx.log, "path", None) else ""
    assert not logged or "not packaged on fedora, not installed" in logged
    names = install_names(action(plan, "dnf.install"), ctx.facts["package_manager"].native)
    assert "nmap" in names and "gobuster" not in names and "metasploit" not in names


def test_queue_deduplicates_presets_single_apps_and_the_custom_list(make_ctx, tmp_path):
    custom = tmp_path / "pacs.txt"
    custom.write_text("# extra\ngit\nfirefox\ncmake\nripgrep\n", encoding="utf-8")
    text = profile(["base", "essentials"], extra=["firefox", "btop"], custom=str(custom))
    module, ctx, runner = setup(make_ctx, tmp_path, text=text)
    runner.on(["pacman", "-Si"], prefix=True, respond=lambda argv: Result(argv, 0, "".join(
        f"Repository : extra\nName : {n}\nVersion : 1\n\n" for n in argv[2:] if n != "ripgrep")))
    plan = plan_of(module, ctx)
    argv = action(plan, "pacman.install").argv
    assert argv.count("firefox") == 1 and argv.count("git") == 1 and argv.count("btop") == 1 and "cmake" in argv
    assert "ripgrep: not in the arch repositories (custom list; not sent to the AUR)" in notes(plan)


def test_custom_name_offered_by_the_repositories_is_installed_by_that_name(make_ctx, tmp_path):
    custom = tmp_path / "pacs.txt"
    custom.write_text("ripgrep\n", encoding="utf-8")
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base"], custom=str(custom)))
    runner.on(["pacman", "-Si", "ripgrep"], stdout="Repository : extra\nName : ripgrep\nVersion : 14\n")
    plan = plan_of(module, ctx)
    assert action(plan, "pacman.install").argv[-1] == "ripgrep"


def test_everything_installed_gives_an_empty_plan(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, installed=set(BASE_NAMES))
    plan = plan_of(module, ctx)
    assert plan.empty
    assert "9 already installed (skipped)" in notes(plan)


def test_sizes_and_dependencies_when_the_provider_reports_them(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path)
    ctx.verbose = True
    runner.on(["pacman", "-Qi"], prefix=True, returncode=1)
    runner.on(["pacman", "-Si"], prefix=True, respond=lambda argv: Result(argv, 0, "".join(
        f"Repository : core\nName : {n}\nVersion : 1\nDepends On : glibc  openssl>=3\n"
        f"Download Size : 1.00 MiB\nInstalled Size : 3.00 MiB\n\n" for n in argv[2:])))
    plan = plan_of(module, ctx)
    assert "size: 9.0 MiB download, 27.0 MiB installed for 9 of 9 package(s)" in notes(plan)
    details = action(plan, "pacman.install").details
    assert "size curl: 1.0 MiB download, 3.0 MiB installed" in details
    assert "curl depends on: glibc openssl" in details


def test_sizes_not_reported_are_said_so(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path)
    assert "size: the package managers do not report sizes for these 9 package(s)" in notes(plan_of(module, ctx))


@pytest.mark.parametrize("unreachable", [False, True])
def test_flatpak_sizes_are_one_query_and_an_unreachable_flathub_is_said(make_ctx, tmp_path, unreachable):
    text = profile(["base", "essentials"], extra=["planify"], approved=["flathub"])
    module, ctx, runner = setup(make_ctx, tmp_path, family="debian", text=text,
                                programs={"flatpak": "/usr/bin/flatpak"})
    if unreachable:
        runner.on(["flatpak", "remote-ls"], prefix=True, returncode=1, stderr="error: Could not connect")
    plan = plan_of(module, ctx)
    assert len(action(plan, "flatpak.install").argv) >= 7  # command prefix + two apps
    queries = [c.argv for c in runner.calls if c.argv[0] == "flatpak" and c.argv[1] in ("info", "remote-info",
                                                                                       "remote-ls")]
    assert len(queries) == 1 and queries[0][1] == "remote-ls"
    assert ("Flathub not reachable — Flatpak apps not checked" in notes(plan)) is unreachable


def test_unknown_distribution_is_blocked_not_crashed(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path)
    ctx.facts.pop("system")
    problems = module.validate(ctx, module.default_answers(ctx))
    assert any(p.blocking and "unknown distribution family" in p.message for p in problems)


# ------------------------------------------------------------------ apply: batch, retry, per-package result
def fail_batch(bad=("zip",)):
    def respond(argv):
        names = argv[argv.index("--noconfirm") + 1:]
        ok = len(names) == 1 and names[0] not in bad
        return Result(argv, 0 if ok else 1)
    return respond


def test_failed_batch_is_retried_package_by_package(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path)
    runner.on(["pacman", "-S", "--needed", "--noconfirm"], prefix=True, respond=fail_batch())
    plan = plan_of(module, ctx)
    result = module.apply(ctx, plan)
    assert result.status == "partial"
    assert result.failed == ["pacman.install:zip"]
    assert result.done == [f"pacman.install:{n}" for n in BASE_NAMES if n != "zip"]
    assert "pacman: not installed: zip" in result.messages
    installs = [c for c in mutating(runner) if "-S" in c]
    assert len(installs) == 1 + len(BASE_NAMES)  # one batch, then each package alone
    retries = [e for e in ctx.journal.entries if e.get("phase") == "retry" and e["status"] == "failed"]
    assert [e["package"] for e in retries] == ["zip"]
    text = output(ctx.log.console)
    assert "batch install failed" in text and "[9/9] zip: failed" in text and "[1/9] curl: installed" not in text
    assert "[1/9] curl: installed" in logged(ctx)  # a success per package: log file / -v only (v4.3.2 K-3)
    assert result.note == f"{len(BASE_NAMES) - 1} installed"


def test_successful_batch_is_one_command(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path)
    result = module.apply(ctx, plan_of(module, ctx))
    assert result.status == "completed" and result.done == ["pacman.install"]
    assert "package installs are not rolled back automatically (D6)" in result.messages
    assert len([c for c in mutating(runner) if "-S" in c]) == 1


def test_dry_run_changes_nothing(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base", "power"]), programs=SYSTEMCTL,
                                dry_run=True)
    plan = plan_of(module, ctx)
    result = module.apply(ctx, plan)
    assert result.status == "completed" and runner.executed_mutating == []
    assert module.verify(ctx, plan) == []
    assert module.rollback(ctx, ctx.journal.entries).status == "skipped"  # dry-run entries are never undone


def test_verify_reports_what_is_still_missing(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, installed=set(BASE_NAMES) - {"zip"})
    plan = plan_of(module, ctx)
    module.apply(ctx, plan)
    checks = module.verify(ctx, plan)  # the fake never installs: verification must say so
    assert [(c.name, c.ok, c.detail) for c in checks] == [("installed:pacman", False, "missing: zip")]


def test_a_failed_repository_step_skips_only_what_depends_on_it(make_ctx, tmp_path):
    text = profile(["base", "essentials"], extra=["planify"], approved=["flathub"])
    module, ctx, runner = setup(make_ctx, tmp_path, text=text)
    runner.on(["flatpak", "remote-add"], prefix=True, returncode=1)
    plan = plan_of(module, ctx)
    result = module.apply(ctx, plan)
    assert "repo.flathub" in result.failed and "pacman.install" in result.done
    assert "flatpak.install: not run because setting up flathub failed" in result.messages
    assert result.status == "partial"


# ------------------------------------------------------------------ progress counts packages, Flatpaks one by one
FLATS = ("org.example.a", "org.example.b", "org.example.c")


@pytest.fixture
def bar_steps(monkeypatch):
    """Records the bar's total and, at every install command, (completed, where)."""
    seen = SimpleNamespace(total=None, steps=[], bar=None)
    real = install_module.follow

    @contextmanager
    def spy(console, description, total=0, **kwargs):
        with real(console, description, total=total, **kwargs) as bar:
            seen.total, seen.bar = total, bar
            yield bar

    monkeypatch.setattr(install_module, "follow", spy)
    return seen


def watch(runner, seen, prefix, fail=()):
    def respond(argv):
        seen.steps.append((seen.bar.completed, seen.bar.item))
        return Result(argv, 1 if argv[-1] in fail else 0)

    runner.on(prefix, prefix=True, respond=respond)


def flat_plan(ctx, native=()):
    pm = ctx.facts["package_manager"]
    actions = [pm.native.install_action(list(native))] if native else []
    return Plan("apps.install", [*actions, pm.flatpak.install_action(list(FLATS), label="Flatpak")])


def flat_installs(runner):
    return [c for c in mutating(runner) if "flatpak" in c and "install" in c]


def test_every_flatpak_is_its_own_command_and_moves_the_bar(make_ctx, tmp_path, bar_steps):
    module, ctx, runner = setup(make_ctx, tmp_path)
    watch(runner, bar_steps, ["flatpak", "install"])
    result = module.apply(ctx, flat_plan(ctx))
    assert [c[-5:] for c in flat_installs(runner)] == [
        ("install", "-y", "--noninteractive", "flathub", name) for name in FLATS]
    assert bar_steps.total == 3 and bar_steps.steps == list(zip((0, 1, 2), FLATS, strict=True))
    assert bar_steps.bar.completed == 3
    assert result.status == "completed" and result.done == ["flatpak.install"]
    # v4.3.2 K-3: the count is the module row's note, no "flatpak: …" line of its own (the log file has it)
    assert result.note == "3 installed" and "package(s) installed" not in output(ctx.log.console)
    assert "flatpak: 3 package(s) installed" in logged(ctx)


def test_mixed_plan_total_is_the_number_of_packages(make_ctx, tmp_path, bar_steps):
    module, ctx, runner = setup(make_ctx, tmp_path, family="debian")
    watch(runner, bar_steps, list(ctx.facts["package_manager"].native.install_argv([])))
    watch(runner, bar_steps, ["flatpak", "install"])
    plan = flat_plan(ctx, native=("curl", "zip"))
    module.apply(ctx, plan)
    assert bar_steps.total == 5 and bar_steps.bar.completed == 5
    assert bar_steps.steps == [(0, "apt: 2 packages"), *zip((2, 3, 4), FLATS, strict=True)]


def test_a_failed_flatpak_does_not_stop_the_others(make_ctx, tmp_path, bar_steps):
    module, ctx, runner = setup(make_ctx, tmp_path)
    watch(runner, bar_steps, ["flatpak", "install"], fail=(FLATS[1],))
    result = module.apply(ctx, flat_plan(ctx))
    assert len(flat_installs(runner)) == 3 and bar_steps.bar.completed == 3
    assert result.status == "partial"
    assert result.done == [f"flatpak.install:{FLATS[0]}", f"flatpak.install:{FLATS[2]}"]
    assert result.failed == [f"flatpak.install:{FLATS[1]}"]
    assert f"flatpak: not installed: {FLATS[1]}" in result.messages
    text = output(ctx.log.console)
    assert f"[2/3] {FLATS[1]}: failed (exit code 1)" in text and "package(s) installed" not in text
    assert result.note == "2 installed" and "flatpak: 2 package(s) installed" in logged(ctx)


def test_dry_run_keeps_the_one_flatpak_command(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, dry_run=True)
    result = module.apply(ctx, flat_plan(ctx))
    planned = [c.argv for c in runner.calls if c.mutating and "install" in c.argv]
    assert len(planned) == 1 and planned[0][-3:] == FLATS
    assert result.note == "would install 3" and "flatpak: would install 3 package(s)" in logged(ctx)


def logged(ctx) -> str:
    """Every message of the run's log file, one per line."""
    return "\n".join(e["msg"] for e in read_log(ctx.log.path))


# ------------------------------------------------------------------ Flathub approval (D38 g)
def pick(module, ctx, script):
    ui = ConsoleUI(ctx.log, stream=io.StringIO(script))
    return {q.key: ui.ask(q, ctx.profile.setting("packages", q.key)) for q in module.questions(ctx)}


def test_without_the_flathub_yes_flatpak_apps_are_skipped_and_native_ones_installed(make_ctx, tmp_path):
    """The unattended run (linop apply) uses the saved approvals: none here."""
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base"], extra=["planify"]))
    plan = plan_of(module, ctx)
    assert ids(plan) == ["pacman.install"] and "flatpak" not in plan.actions[0].argv
    assert "skipped: Flathub not approved — io.github.alainm23.planify" in notes(plan)
    result = module.apply(ctx, plan)
    assert "pacman.install" in result.done
    assert not [c for c in mutating(runner) if "flatpak" in c]


def test_flathub_is_asked_once_and_the_yes_is_remembered(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, text=profile(["base"], extra=["planify"]))
    pick(module, ctx, "\ny\n")  # done, allow Flathub
    assert approved_repos(ctx.profile) == ["flathub"]
    assert output(ctx.log.console).count("Allow Flathub remote?") == 1
    shown = output(ctx.log.console)  # v4.1.2 #5: D37 short question, the names go on a dim detail line before it
    assert "\nAllow Flathub remote? [y/n]" in shown  # <= 50 characters, no brackets
    assert "is needed for: Planify" in shown and shown.index("is needed for") < shown.index("Allow Flathub")
    assert "repo.flathub" in ids(plan_of(module, ctx))
    pick(module, ctx, "\n")  # second run: only "done"; a question would hit end of input
    assert output(ctx.log.console).count("Allow Flathub remote?") == 1 and approved_repos(ctx.profile) == ["flathub"]


def test_a_no_to_flathub_adds_no_remote(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base"], extra=["planify"]))
    pick(module, ctx, "\nn\n")
    assert approved_repos(ctx.profile) == []
    plan = plan_of(module, ctx)
    module.apply(ctx, plan)
    assert "repo.flathub" not in ids(plan) and not [c for c in mutating(runner) if "remote-add" in c]
    assert "skipped: Flathub not approved" in notes(plan)


def test_flathub_already_added_is_not_asked(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base"], extra=["planify"]),
                                programs={"flatpak": "/usr/bin/flatpak"})
    runner.on(["flatpak", "remotes", "--columns=name"], stdout="flathub\n")
    pick(module, ctx, "\n")
    plan = plan_of(module, ctx)
    assert "flatpak.install" in ids(plan) and "repo.flathub" not in ids(plan)
    assert "Allow Flathub remote?" not in output(ctx.log.console)


def test_a_flathub_fallback_needs_the_same_yes(make_ctx, tmp_path):
    """Debian does not package Telegram under its own name here: the D22 fallback is asked too."""
    module, ctx, _ = setup(make_ctx, tmp_path, family="debian", text=profile(["base", "essentials"]))
    plan = plan_of(module, ctx)
    assert "flatpak.install" not in ids(plan) and "skipped: Flathub not approved" in notes(plan)
    pick(module, ctx, "\n" + "y\n" * 5)
    assert "flathub" in approved_repos(ctx.profile)
    assert "flatpak.install" in ids(plan_of(module, ctx))


# ------------------------------------------------------------------ services (APP-015)
def test_libvirtd_is_enabled_after_virt_manager(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base", "power"]), programs=SYSTEMCTL)
    plan = plan_of(module, ctx)
    svc = action(plan, "service:libvirtd.service")
    assert svc.argv == ("systemctl", "enable", "--now", "libvirtd.service") and svc.sudo and svc.reversible
    assert ids(plan).index("service:libvirtd.service") > ids(plan).index("pacman.install")
    result = module.apply(ctx, plan)
    assert "service:libvirtd.service" in result.done
    assert ("sudo", "--", "systemctl", "enable", "--now", "libvirtd.service") in mutating(runner)


def test_enabled_unit_is_left_alone(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base", "power"]), programs=SYSTEMCTL)
    runner.on(["systemctl", "is-enabled", "libvirtd.service"], stdout="enabled\n")
    plan = plan_of(module, ctx)
    assert "service:libvirtd.service" not in ids(plan) and "libvirtd.service: already enabled" in notes(plan)


def test_no_systemd_means_a_note_not_an_action(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, text=profile(["base", "power"]))
    plan = plan_of(module, ctx)
    assert not [a for a in plan.actions if a.kind == "service"]
    assert "libvirtd.service: systemd not found" in notes(plan)


def test_anydesk_service_only_for_a_native_install(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, text=profile(["base"], extra=["anydesk"], approved=["aur"]),
                           programs=SYSTEMCTL)
    assert "service:anydesk.service" in ids(plan_of(module, ctx))
    module, ctx, _ = setup(make_ctx, tmp_path, family="debian", text=profile(["base"], extra=["anydesk"]),
                           programs=SYSTEMCTL)
    plan = plan_of(module, ctx)
    assert "service:anydesk.service" not in ids(plan)
    assert "anydesk.service: AnyDesk is not installed natively here" in notes(plan)


def test_anydesk_service_needs_the_aur_install(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, text=profile(["base"], extra=["anydesk"]), programs=SYSTEMCTL)
    plan = plan_of(module, ctx)
    assert "service:anydesk.service" not in ids(plan)
    assert "anydesk.service: AnyDesk is not part of this install" in notes(plan)


def test_service_is_skipped_when_its_package_failed(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base"], extra=["virt-manager"]),
                                 programs=SYSTEMCTL)
    runner.on(["pacman", "-S", "--needed", "--noconfirm"], prefix=True, respond=fail_batch(("libvirt",)))
    plan = plan_of(module, ctx)
    result = module.apply(ctx, plan)
    assert "pacman.install:libvirt" in result.failed and "pacman.install:virt-manager" in result.done
    assert "libvirtd.service: not enabled (a package it needs was not installed)" in result.messages
    assert not [c for c in mutating(runner) if "enable" in c]


def test_rollback_disables_only_the_units_it_enabled(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base"], extra=["virt-manager"]),
                                programs=SYSTEMCTL)
    module.apply(ctx, plan_of(module, ctx))
    foreign = {"module": "security.firewall", "kind": "service", "status": "completed", "unit": "ufw.service"}
    result = module.rollback(ctx, [*ctx.journal.entries, foreign])
    assert result.status == "completed" and result.done == ["disable:libvirtd.service"]
    assert "package installs are not rolled back (D6)" in result.messages
    disables = [c for c in mutating(runner) if "disable" in c]
    assert disables == [("sudo", "--", "systemctl", "disable", "--now", "libvirtd.service")]


# ------------------------------------------------------------------ checklist + flows (D30)
PICK = ("1\n"  # Essential
        "11\n"  # Firefox on (a single app, in no preset; listed after ★ and base, D37)
        "1\n"  # ★ Google Chrome (preset, listed first) off
        "i 1\n"  # details
        "1\n"  # Google Chrome on again
        "x\n"  # unknown command
        "\n"  # back
        "r\n"  # the recommended preset on
        "s\n"  # selection
        "99\n"  # unknown category
        "\n"  # done
        "y\n")  # allow the AUR


SINGLES = ["firefox"]


def test_checklist_category_single_toggle_preset_and_approval(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, text=profile(["base"], extra=["google-chrome"]))
    ui = ConsoleUI(ctx.log, stream=io.StringIO(PICK))
    answers = {q.key: ui.ask(q, ctx.profile.setting("packages", q.key)) for q in module.questions(ctx)}
    assert answers == {"groups": ["base", "recommended"], "extra": SINGLES}
    assert approved_repos(ctx.profile) == ["aur"]
    text = output(ctx.log.console)
    assert "Firefox: selected" in text and "Google Chrome: deselected" in text and "recommended: selected" in text
    assert "Google Chrome — " in text and "package google-chrome: " in text
    assert "Unknown choice 'x'" in text and "Unknown choice '99'" in text
    assert "[*]" in text  # base apps are shown locked
    assert "Arch User Repository" in text and "is needed for: Google Chrome" in text
    assert "Queue:" in text


def test_checklist_all_none_and_locked_base(make_ctx, tmp_path):
    module, ctx, _ = setup(make_ctx, tmp_path, text=profile(["base"]))
    # Office: none, all; Essential (★ Chrome first): Git (locked), none; done; allow Flathub (Planify)
    script = "3\nn\na\n\n1\n4\nn\n\n\ny\n"  # Git = 4: ★ Chrome, then base (Timeshift is no ★ app, K-1)
    ui = ConsoleUI(ctx.log, stream=io.StringIO(script))
    answers = {q.key: ui.ask(q, ctx.profile.setting("packages", q.key)) for q in module.questions(ctx)}
    assert answers == {"groups": ["base"], "extra": ["libreoffice", "obsidian", "planify"]}
    assert "Git is part of base and always installed" in output(ctx.log.console)


def test_parse_numbers():
    assert parse_numbers("1 3,5-7", 9) == [1, 3, 5, 6, 7]
    assert parse_numbers("0", 9) is None and parse_numbers("4-2", 9) is None and parse_numbers("a", 9) is None


def test_staged_flow_saves_the_answers_to_the_profile(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base"], extra=["google-chrome"]))
    # configure? → checklist → summary → AUR PKGBUILD review (K-201: no) → apply (FakeRunner); no second "Apply?"
    # for package installs (D37)
    ui = ConsoleUI(ctx.log, stream=io.StringIO("y\n" + PICK + "n\n"))
    StagedFlow(ctx, ui, Preflight(runner, ctx.log)).run([module])
    data = tomllib.loads(ctx.profile.path.read_text(encoding="utf-8"))
    assert data["packages"]["groups"] == ["base", "recommended"] and data["packages"]["extra"] == SINGLES
    assert data["apps.install"]["approved_repos"] == ["aur"] and data["modules"]["apps.install"] is True
    known = [m.id for m in default_registry().modules()]
    assert validate_profile(data, known_modules=known, known_packages=Catalog.load().packages) == []


def test_batch_flow_takes_the_selection_from_the_profile_without_asking(make_ctx, tmp_path):
    module, ctx, runner = setup(make_ctx, tmp_path, text=profile(["base"], extra=["remmina", "freerdp"], enabled=True),
                                dry_run=True)
    ui = ConsoleUI(ctx.log, stream=io.StringIO(""))  # any prompt would hit end of input
    outcome = BatchFlow(ctx, ui, Preflight(runner, ctx.log)).run([module])
    (planned_module, plan), = outcome.planned
    assert planned_module is module
    names = install_names(action(plan, "pacman.install"), ctx.facts["package_manager"].native)
    assert {"remmina", "freerdp"} <= set(names)
    assert runner.executed_mutating == []
    assert "Dry run: nothing was changed." in output(ctx.log.console)


def test_owner_profile_selection(make_ctx, tmp_path):
    """D26 / owner 2026-12-11: the owner's profile selects base + recommended and nothing else."""
    text = (Path(__file__).resolve().parents[2] / "profiles" / "mrfedai.toml").read_text(encoding="utf-8")
    module, ctx, _ = setup(make_ctx, tmp_path, text=text, dry_run=True)
    catalog = AppCatalog.load()
    sel = module.selection(ctx, module.default_answers(ctx), catalog)
    expected = {a for g in ("base", "recommended") for a in catalog.preset(g)}
    assert sel.apps == expected and len(catalog.preset("recommended")) == 8


def test_an_older_profile_with_former_presets_loads_and_keeps_them(make_ctx, tmp_path):
    """Owner 2026-12-11: essentials / media / cyber are read without error, ignored, never deleted."""
    text = '[packages]\ngroups = ["base", "essentials", "media", "cyber"]\nextra = []\n'
    module, ctx, runner = setup(make_ctx, tmp_path, text=text)
    known = [m.id for m in default_registry().modules()]
    data = tomllib.loads(ctx.profile.path.read_text(encoding="utf-8"))
    assert validate_profile(data, known_modules=known, known_packages=Catalog.load().packages) == []
    catalog = AppCatalog.load()
    assert module.selection(ctx, module.default_answers(ctx), catalog).apps == set(catalog.preset("base"))
    ui = ConsoleUI(ctx.log, stream=io.StringIO("y\n\n"))  # configure? → checklist: Enter = done
    StagedFlow(ctx, ui, Preflight(runner, ctx.log)).run([module])
    data = tomllib.loads(ctx.profile.path.read_text(encoding="utf-8"))
    assert data["packages"]["groups"] == ["base", "essentials", "media", "cyber"]
    assert "warning" not in output(ctx.log.console).lower()


def test_former_preset_names_are_named_once_in_the_plan_notes(make_ctx, tmp_path):
    """v4.1.2 #6: an older profile is not simplified silently."""
    text = '[packages]\ngroups = ["base", "essentials", "media", "cyber"]\nextra = []\n'
    module, ctx, _ = setup(make_ctx, tmp_path, text=text)
    notes = plan_of(module, ctx).notes
    assert sum("former presets" in n for n in notes) == 1
    assert "essentials, media, cyber: former presets, ignored — pick apps in the list" in notes
