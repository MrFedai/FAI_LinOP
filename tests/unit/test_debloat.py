"""M9 debloat (DBL-001…DBL-004): protected set, removal pipeline (impact, refusal, recovery), GNOME catalogue,
read-only review. FakeRunner + tmp_path only — nothing is removed for real."""

from __future__ import annotations

import io
import os

import pytest

from fai_linop.core.flow import StagedFlow
from fai_linop.core.preflight import CheckResult, Preflight
from fai_linop.core.runner import Result
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED
from fai_linop.debloat import gnome as gnome_mod
from fai_linop.debloat.base import plan_removal
from fai_linop.debloat.gnome import GnomeDebloatModule, catalogue
from fai_linop.debloat.protected import CACHE, V25_PROTECTED, broad_command, parse_owner, protected_set
from fai_linop.debloat.review import ReviewModule
from fai_linop.ui.menu import ConsoleUI
from helpers import output
from m5kit import run
from m9kit import KERNEL, assert_no_broad, bare, m9_ctx, mutating_argvs, put, root_of
from seckit import ids, notes

V25_GNOME = ["gnome-tour", "gnome-weather", "gnome-maps", "gnome-contacts", "gnome-music", "epiphany"]


def gnome():
    return GnomeDebloatModule()


def ticked(*pids):
    return {pid: pid in pids for pid in V25_GNOME}


# ------------------------------------------------------------------ catalogue
def test_catalogue_is_the_v25_gnome_list_and_nothing_is_ticked_by_default(make_ctx, tmp_path):
    assert [pid for pid, _ in catalogue()] == V25_GNOME
    ctx, _ = m9_ctx(make_ctx, tmp_path)
    questions = gnome().questions(ctx)
    assert [q.key for q in questions] == V25_GNOME and not any(q.default for q in questions)
    plan = gnome().plan(ctx, gnome().default_answers(ctx))
    assert plan.empty and "nothing ticked" in notes(plan)


def test_missing_mapping_is_reported_never_guessed(make_ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(gnome_mod, "catalogue", lambda: [("gnome-maps", "Maps"), ("no-such-id", "Ghost")])
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps"})
    plan = gnome().plan(ctx, {"gnome-maps": True, "no-such-id": True})
    assert "no-such-id: no package to remove on arch" in notes(plan) and "not guessed" in notes(plan)
    assert plan.actions[0].argv == ("pacman", "-Rs", "--noconfirm", "gnome-maps")
    assert not mutating_argvs(runner)


# ------------------------------------------------------------------ plan per distro
def test_arch_plan_lists_names_impact_and_recovery(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps", "gnome-weather", "gnome-tour"})
    runner.on(["pacman", "-Rsp"], prefix=True,
              respond=lambda argv: Result(argv, 0, "".join(f"{n}\n" for n in bare(argv)[4:]) + "libshumate\n"))
    plan = gnome().plan(ctx, ticked("gnome-maps", "gnome-weather", "gnome-music"))
    assert ids(plan) == ["debloat.remove"]
    step = plan.actions[0]
    assert step.argv == ("pacman", "-Rs", "--noconfirm", "gnome-weather", "gnome-maps") and step.sudo
    assert step.kind == "package" and step.reversible is False
    assert "gnome-weather, gnome-maps" in step.description and "(+1 dependency)" in step.description
    assert "also removes (dependency impact): libshumate" in step.details
    text = notes(plan)
    assert "not installed (nothing to do): gnome-music" in text
    assert "to remove: gnome-weather gnome-maps libshumate" in text
    assert "reinstall with: sudo pacman -S --needed --noconfirm gnome-weather gnome-maps" in text
    assert ("pacman", "-Rsp", "--print-format", "%n", "gnome-weather", "gnome-maps") in [bare(c.argv) for c in runner.calls]
    assert not mutating_argvs(runner)  # planning only reads
    assert_no_broad([step.argv])


def test_debian_removes_listed_names_without_autoremove(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian", installed={"epiphany-browser", "gnome-maps"})
    runner.on(["apt-get", "-s", "remove"], prefix=True, respond=lambda argv: Result(
        argv, 0, "".join(f"Remv {n} [1.0]\n" for n in bare(argv)[3:]) + "After this operation, 9 MB disk space will be freed.\n"))
    plan = gnome().plan(ctx, ticked("epiphany", "gnome-maps"))
    step = plan.actions[0]
    assert step.argv == ("env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "remove", "-y", "gnome-maps",
                         "epiphany-browser")
    assert "--autoremove" not in step.argv and any(d.startswith("frees") for d in step.details)
    assert ("apt-get", "-s", "remove", "gnome-maps", "epiphany-browser") in [bare(c.argv) for c in runner.calls]
    assert_no_broad([step.argv])


def test_fedora_impact_comes_from_dnf_assumeno(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="fedora", installed={"gnome-tour"})
    runner.on(["env", "LC_ALL=C", "dnf", "remove", "--assumeno"], prefix=True, returncode=1, stdout=(
        "Removing:\n gnome-tour  x86_64  45.0-1.fc41  fedora  1.2 M\n"
        "Removing unused dependencies:\n libgweather  x86_64  4.4-1.fc41  fedora  3 M\n\nTransaction Summary\n"))
    plan = gnome().plan(ctx, ticked("gnome-tour"))
    step = plan.actions[0]
    assert step.argv == ("dnf", "remove", "-y", "gnome-tour")
    assert "also removes (dependency impact): libgweather" in step.details


# ------------------------------------------------------------------ protection
def test_protected_set_comes_from_the_table_d19_and_this_machine(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, desktop="kde", shell="/usr/bin/fish", processes=["/usr/bin/myterm"])
    put(root_of(ctx), "/usr/lib/systemd/system/mydm.service", "[Unit]\n")
    link = root_of(ctx) / "etc/systemd/system/display-manager.service"
    link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink("/usr/lib/systemd/system/mydm.service", link)
    runner.on(["pacman", "-Qqo", f"/usr/lib/modules/{KERNEL}/vmlinuz"], stdout="linux-custom\n")
    runner.on(["pacman", "-Qqo", "/usr/lib/systemd/system/mydm.service"], stdout="mydm-pkg\n")
    runner.on(["pacman", "-Qqo", "/usr/bin/fish"], stdout="fish-nightly\n")
    runner.on(["pacman", "-Qqo", "/usr/bin/myterm"], stdout="myterm-pkg\n")
    pset = protected_set(ctx)
    assert pset.why("linux-custom") == f"running kernel ({KERNEL})"
    assert pset.why("mydm-pkg") == "display manager" and pset.why("mydm") == "display manager"
    assert pset.why("fish-nightly") == "login shell"
    assert pset.why("myterm-pkg") == "current terminal / session process"
    assert pset.why("plasma-workspace") == "active desktop (kde)" and pset.why("sddm")
    assert pset.why("gnome-shell") is None  # GNOME is not the active desktop here
    for name in ("pacman", "networkmanager", "glibc", "grub", "systemd", "base", "linux-image-6.1.0-13-amd64",
                 "gnome-terminal", "zsh", *V25_PROTECTED):
        assert pset.why(name), name
    assert pset.why("gnome-maps") is None
    assert not mutating_argvs(runner)


def test_protected_package_is_never_in_a_removal_plan(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, processes=["/usr/bin/myterm"])
    runner.on(["pacman", "-Qqo", f"/usr/lib/modules/{KERNEL}/vmlinuz"], stdout="linux-custom\n")
    runner.on(["pacman", "-Qqo", "/usr/bin/myterm"], stdout="myterm-pkg\n")
    runner.on(["pacman", "-Qqo", "/usr/bin/zsh"], stdout="zsh\n")
    asked = ["linux-custom", "myterm-pkg", "gnome-shell", "gdm", "zsh", "pacman", "networkmanager", "glibc",
             "grub", "systemd", "gnome-maps", "systemd-libs"]
    removal = plan_removal(ctx, asked)
    assert removal.requested == ("gnome-maps",)
    assert set(removal.refused) == set(asked) - {"gnome-maps"}
    assert removal.argv == ("pacman", "-Rs", "--noconfirm", "gnome-maps")


def test_catalogue_entry_owned_by_the_session_is_refused(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"epiphany"}, processes=["/usr/bin/epiphany"])
    runner.on(["pacman", "-Qqo", "/usr/bin/epiphany"], stdout="epiphany\n")
    plan = gnome().plan(ctx, ticked("epiphany"))
    assert plan.empty
    assert "protected, not removed: epiphany (current terminal / session process)" in notes(plan)


def test_impact_reaching_a_protected_package_refuses_everything(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps"})
    runner.on(["pacman", "-Rsp"], prefix=True, stdout="gnome-maps\nnetworkmanager\n")
    plan = gnome().plan(ctx, ticked("gnome-maps"))
    assert plan.empty
    assert "would also remove protected packages: networkmanager (network stack)" in notes(plan)


def test_unknown_impact_refuses_the_removal(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps"})
    runner.on(["pacman", "-Rsp"], prefix=True, returncode=1, stderr="error: failed to prepare transaction\n")
    plan = gnome().plan(ctx, ticked("gnome-maps"))
    assert plan.empty and "dependency impact unknown (error: failed to prepare transaction)" in notes(plan)


def test_apply_rechecks_the_protected_set(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps"})
    plan = gnome().plan(ctx, ticked("gnome-maps"))
    ctx.facts[CACHE].add(["gnome-maps"], "became protected")
    result = gnome().apply(ctx, plan)
    assert result.status == FAILED and "refused at apply" in result.messages[0]
    assert not mutating_argvs(runner)


# ------------------------------------------------------------------ v4.0.1 1.1: the staged flow asks before removal
@pytest.mark.parametrize(("last", "removed"), [("y", True), ("", False), ("n", False)])
def test_staged_debloat_asks_before_removing_default_no(make_ctx, tmp_path, console, last, removed):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian", installed={"gnome-maps"})
    runner.on(["apt-get", "-s", "remove"], prefix=True, stdout="Remv gnome-maps [46.0]\n")
    preflight = Preflight(ctx.runner, ctx.log, disk=lambda: CheckResult("disk", True, "ok"),
                          network=lambda required: CheckResult("network", True, "ok"),
                          sudo=lambda runner: CheckResult("sudo", True, "ok"), speed=None)
    ticks = "".join("y\n" if pid == "gnome-maps" else "n\n" for pid in V25_GNOME)
    ui = ConsoleUI(ctx.log, stream=io.StringIO(f"y\n{ticks}{last}\n"))
    outcome = StagedFlow(ctx, ui, preflight).run([gnome()])
    assert "Remove the 1 package(s) listed above? (not rolled back, D6)" in output(console)
    gone = [a for a in mutating_argvs(runner) if "remove" in a]
    assert bool(gone) is removed
    if not removed:
        assert outcome.results[0].status == SKIPPED and not mutating_argvs(runner)


# ------------------------------------------------------------------ apply, dry run, idempotency, rollback
def test_dry_run_changes_nothing(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps"}, dry_run=True)
    plan, result, checks = run(gnome(), ctx, ticked("gnome-maps"))
    assert result.status == COMPLETED and checks == []
    assert not [c for c in runner.calls if c.mutating and c.executed]
    assert [bare(c.argv) for c in runner.calls if c.mutating] == [("pacman", "-Rs", "--noconfirm", "gnome-maps")]


def test_apply_journals_the_reinstall_command_and_rollback_claims_nothing(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps"})
    plan, result, _ = run(gnome(), ctx, ticked("gnome-maps"))
    assert result.done == ["debloat.remove"]
    assert mutating_argvs(runner) == [("pacman", "-Rs", "--noconfirm", "gnome-maps")]
    entries = [e for e in ctx.journal.entries if e.get("status") == COMPLETED]
    assert entries[-1]["removed"] == ["gnome-maps"]
    assert entries[-1]["reinstall"] == "sudo pacman -S --needed --noconfirm gnome-maps"
    before = len(runner.calls)
    back = gnome().rollback(ctx, ctx.journal.entries)
    assert back.status == SKIPPED and not [c for c in runner.calls[before:] if c.mutating]
    assert any("not reinstalled automatically (D6)" in m and "pacman -S" in m for m in back.messages)


def test_rerun_after_removal_plans_nothing(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed=set())
    plan = gnome().plan(ctx, ticked("gnome-maps", "epiphany"))
    assert plan.empty and "not installed (nothing to do): gnome-maps epiphany" in notes(plan)


# ------------------------------------------------------------------ broad commands, owner parsing
@pytest.mark.parametrize("argv", [
    ("pacman", "-Scc", "--noconfirm"),
    ("pacman", "-Rns", "$(pacman", "-Qdtq)"),
    ("pacman", "-Rns", "-Qdtq"),
    ("apt-get", "autoremove", "-y"),
    ("apt", "autoremove"),
    ("dconf", "reset", "-f", "/"),
    ("rm", "-rf", "/"),
])
def test_broad_commands_are_named(argv):
    assert broad_command(argv)


@pytest.mark.parametrize("argv", [
    ("pacman", "-Rs", "--noconfirm", "gnome-maps"),
    ("paccache", "-rk3"),
    ("apt-get", "autoclean"),
    ("apt-get", "-s", "autoremove"),
    ("dnf", "clean", "packages"),
])
def test_listed_commands_are_not_broad(argv):
    assert broad_command(argv) is None


def test_owner_parsing_per_family():
    assert parse_owner("debian", "zsh: /usr/bin/zsh\ndiversion by x from: /bin/sh\nlibc6:amd64, libc-bin: /x\n") == [
        "zsh", "libc6", "libc-bin"]
    assert parse_owner("arch", "linux\n") == ["linux"]
    assert parse_owner("fedora", "file /x is not owned by any package\n") == []


# ------------------------------------------------------------------ review (DBL-002)
def test_review_is_read_only_and_marks_protected(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps"})
    runner.on(["pacman", "-Qqett"], stdout="gnome-maps\nvlc\nsudo\n")
    runner.on(["systemctl", "list-unit-files", "--type=service"], prefix=True,
              stdout="gdm.service enabled enabled\ncups.service enabled enabled\nfoo.service enabled enabled\n")
    runner.on(["systemctl", "--failed"], prefix=True, stdout="bar.service loaded failed failed Bar\n")
    put(tmp_path / "home", ".config/autostart/app.desktop", "[Desktop Entry]\nHidden=true\n")
    put(root_of(ctx), "/etc/xdg/autostart/tracker.desktop", "[Desktop Entry]\n")
    module = ReviewModule()
    plan, result, _ = run(module, ctx)
    assert ids(plan) == ["review.packages", "review.optional", "review.services", "review.startup"]
    assert not plan.mutating and result.status == COMPLETED
    assert not mutating_argvs(runner)
    by_id = {e["action"]: e for e in ctx.journal.entries if e.get("status") == COMPLETED}
    assert "3 explicitly installed package(s) nothing else needs; 1 protected, 2 you may review" in by_id[
        "review.packages"]["findings"]
    assert "1 optional / debloat-catalogue package(s) installed" in by_id["review.optional"]["findings"]
    assert "3 enabled service(s) (2 essential), 1 failed unit(s)" in by_id["review.services"]["findings"]
    assert by_id["review.startup"]["findings"].startswith("1 personal + 1 system autostart")


def test_debloat_modules_need_no_desktop_session(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path, desktop="")
    for module in (gnome(), ReviewModule()):
        assert not [p for p in module.validate(ctx, module.default_answers(ctx)) if p.blocking]
