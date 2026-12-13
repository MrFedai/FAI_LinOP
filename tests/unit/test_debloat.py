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
from fai_linop.debloat.gnome import GnomeDebloatModule, candidates, catalogue
from fai_linop.debloat.protected import CACHE, V25_PROTECTED, broad_command, parse_owner, protected_set
from fai_linop.debloat.review import ReviewModule
from fai_linop.ui import keys
from fai_linop.ui.menu import ConsoleUI
from helpers import output
from m5kit import run
from m9kit import KERNEL, assert_no_broad, bare, m9_ctx, mutating_argvs, put, root_of
from seckit import ids, notes

V25_GNOME = ["gnome-tour", "gnome-weather", "gnome-maps", "gnome-contacts", "gnome-music", "epiphany"]


def gnome():
    return GnomeDebloatModule()


def ticked(*pids):
    return {"remove": list(pids)}


def staged(ctx, answers_text):
    preflight = Preflight(ctx.runner, ctx.log, disk=lambda: CheckResult("disk", True, "ok"),
                          network=lambda required: CheckResult("network", True, "ok"),
                          sudo=lambda runner: CheckResult("sudo", True, "ok"), speed=None)
    ui = ConsoleUI(ctx.log, stream=io.StringIO(answers_text))
    return StagedFlow(ctx, ui, preflight).run([gnome()])


def apt_simulation(runner):
    runner.on(["apt-get", "-s", "remove"], prefix=True,
              respond=lambda argv: Result(argv, 0, "".join(f"Remv {n} [1.0]\n" for n in bare(argv)[3:])))


# ------------------------------------------------------------------ catalogue
K7_GNOME = ["sysprof", "gnome-characters", "gnome-clocks", "gnome-font-viewer", "gnome-logs", "baobab", "seahorse"]


def test_catalogue_has_13_entries_resolved_in_all_four_columns():
    from fai_linop.package.mapping import Catalog
    assert [pid for pid, _ in catalogue()] == V25_GNOME + K7_GNOME
    packages = Catalog.load().packages
    for pid in K7_GNOME:
        pkg = packages[pid]
        assert {pkg.data[col] for col in ("arch", "debian", "ubuntu", "fedora")} == {pid}


def test_k7_apps_are_listed_recommended_ticked_and_the_plan_removes_only_the_picked_one(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian", installed=set(K7_GNOME))
    apt_simulation(runner)
    assert [pid for pid, _ in candidates(ctx)] == K7_GNOME
    (question,) = gnome().questions(ctx)
    assert question.default == ["sysprof", "gnome-characters", "gnome-logs", "baobab"]  # K-7: 3 stay unticked
    plan = gnome().plan(ctx, ticked("baobab"))
    argvs = [bare(a.argv) for a in plan.actions if a.argv]
    assert argvs and argvs[0][-1] == "baobab" and "seahorse" not in argvs[0]


# ------------------------------------------------------------------ recommended entries (K-4, K-7)
RECOMMENDED = V25_GNOME + ["sysprof", "gnome-characters", "gnome-logs", "baobab"]
UNTICKED = ["seahorse", "gnome-font-viewer", "gnome-clocks"]


def test_recommended_are_exactly_the_ten_k7_entries():
    assert gnome_mod.recommended_ids() == RECOMMENDED
    assert sorted(set(V25_GNOME + K7_GNOME) - set(RECOMMENDED)) == sorted(UNTICKED)


def test_default_selection_is_the_listed_recommended_entries_in_catalogue_order():
    assert gnome_mod.default_selection(["seahorse", "baobab", "gnome-tour", "gnome-clocks"]) == ["gnome-tour",
                                                                                                 "baobab"]
    assert gnome_mod.default_selection(UNTICKED) == []
    assert gnome_mod.default_selection([]) == []


def test_first_open_ticks_the_listed_recommended_entries(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path, installed=set(V25_GNOME + K7_GNOME))
    assert not gnome_mod.has_saved(ctx.profile)
    (question,) = gnome().questions(ctx)
    assert question.default == RECOMMENDED


@pytest.mark.parametrize(("saved", "expected"), [
    ("remove = []\n", []),
    ('remove = ["seahorse"]\n', ["seahorse"]),
    ("gnome-maps = false\n", []),  # an older profile's boolean is a saved answer too
])
def test_a_saved_selection_wins_over_the_recommended_ticks(make_ctx, tmp_path, saved, expected):
    ctx, _ = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps", "seahorse"},
                    profile=f'["debloat.gnome"]\n{saved}')
    assert gnome_mod.has_saved(ctx.profile)
    (question,) = gnome().questions(ctx)
    assert question.default == expected


def test_protected_recommended_candidate_is_neither_listed_nor_ticked(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps", "gnome-tour", "epiphany"},
                         processes=["/usr/bin/epiphany"])
    runner.on(["pacman", "-Qqo", "/usr/bin/epiphany"], stdout="epiphany\n")
    (question,) = gnome().questions(ctx)
    assert question.default == ["gnome-tour", "gnome-maps"]  # epiphany is recommended but protected here


def test_recommended_rows_carry_the_recommended_tag(make_ctx, tmp_path, console):
    ctx, _ = m9_ctx(make_ctx, tmp_path, installed={"gnome-tour", "seahorse"})
    (question,) = gnome().questions(ctx)
    question.picker(ctx.log.console, io.StringIO("\n"), question.default)
    rows = {pid: line for line in output(console).splitlines() for pid in ("gnome-tour", "seahorse")
            if f"] {pid}" in line}
    assert rows["gnome-tour"].split()[1:4] == ["[x]", "gnome-tour", "recommended"]
    assert "recommended" not in rows["seahorse"] and "[ ] seahorse" in rows["seahorse"]
    assert keys.LEVEL_STYLES["recommended"] == "cyan"  # the colour comes from the one tag table


@pytest.mark.parametrize(("profile", "expected"), [
    ("", "10/13"),  # nothing saved: the recommended entries listed here
    ('["debloat.gnome"]\nremove = []\n', "0/13"),
    ('["debloat.gnome"]\nremove = ["seahorse", "not-listed"]\n', "1/13"),
])
def test_overview_counts_what_the_list_opens_with(make_ctx, tmp_path, profile, expected):
    from fai_linop.ui.overview import debloat_status
    ctx, _ = m9_ctx(make_ctx, tmp_path, installed=set(V25_GNOME + K7_GNOME), profile=profile)
    assert debloat_status(ctx.profile, [pid for pid, _ in candidates(ctx)]) == expected


def test_module_stays_off_in_the_recommended_set():
    from fai_linop.core.recommended import load, recommended_selection
    assert recommended_selection("desktop.gnome")["debloat.gnome"] is False
    assert "debloat.gnome" not in load()  # K-8: no answers in the set; the list opens with default_selection


def test_candidate_whose_own_impact_hits_a_protected_package_is_not_listed(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian", installed={"gnome-clocks", "baobab", "gnome-logs"})

    def simulate(argv):
        names = bare(argv)[3:]
        extra = "Remv gnome-core [1.0]\n" if "gnome-clocks" in names else ""
        return Result(argv, 0, "".join(f"Remv {n} [1.0]\n" for n in names) + extra)

    runner.on(["apt-get", "-s", "remove"], prefix=True, respond=simulate)
    assert [pid for pid, _ in candidates(ctx)] == ["gnome-logs", "baobab"]


def test_candidates_are_simulated_once_per_installed_set(make_ctx, tmp_path):
    """v4.4.1: the overview asked for the list four times on opening, each a removal simulation per entry
    (~15 s on the owner's Ubuntu). One answer per installed set; a changed set is asked again."""
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian", installed=set(K7_GNOME))
    apt_simulation(runner)

    def simulations():
        return sum(1 for c in runner.calls if list(c.argv[:3]) == ["apt-get", "-s", "remove"])

    first = candidates(ctx)
    count = simulations()
    assert count == len(K7_GNOME)
    for _ in range(3):
        assert candidates(ctx) == first
    gnome().questions(ctx)
    assert simulations() == count  # no new simulation while the installed set is the same


def test_catalogue_is_the_v25_gnome_list_and_a_saved_empty_list_ticks_nothing(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path, installed=set(V25_GNOME), profile='["debloat.gnome"]\nremove = []\n')
    (question,) = gnome().questions(ctx)
    assert question.key == "remove" and question.kind == "checklist" and question.default == []
    plan = gnome().plan(ctx, gnome().default_answers(ctx))
    assert plan.empty and "nothing ticked" in notes(plan)


# ------------------------------------------------------------------ one checklist (D38 d)
def test_list_holds_only_installed_unprotected_apps(make_ctx, tmp_path, console):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps", "gnome-tour", "epiphany"},
                         processes=["/usr/bin/epiphany"])
    runner.on(["pacman", "-Qqo", "/usr/bin/epiphany"], stdout="epiphany\n")
    assert [pid for pid, _ in candidates(ctx)] == ["gnome-tour", "gnome-maps"]
    (question,) = gnome().questions(ctx)
    assert question.picker(ctx.log.console, io.StringIO("\n"), []) == []
    shown = output(console)
    assert "1) [ ] gnome-tour  recommended  GNOME welcome tour" in shown
    assert "2) [ ] gnome-maps  recommended  GNOME Maps" in shown
    assert "epiphany:" not in shown and "gnome-weather" not in shown
    assert not mutating_argvs(runner)


def test_nothing_installed_passes_the_module_over_without_a_question(make_ctx, tmp_path, console):
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed=set())
    assert gnome().questions(ctx) == []
    outcome = staged(ctx, "")  # no input: any question would raise EOFError
    assert outcome.results == [] and "nothing to remove here" in output(console)
    assert not mutating_argvs(runner)
    assert "nothing to remove here" in notes(gnome().plan(ctx, {}))


@pytest.mark.parametrize("pick", ["", "none"])
def test_nothing_selected_runs_no_command(make_ctx, tmp_path, console, pick):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian", installed={"gnome-maps", "gnome-tour"},
                         profile='["debloat.gnome"]\nremove = []\n')  # Enter keeps this saved empty selection
    staged(ctx, f"y\n{pick}\n")
    assert not mutating_argvs(runner)
    assert "removed packages are not rolled back" not in output(console)
    assert ctx.profile.section("debloat.gnome")["remove"] == []


@pytest.mark.parametrize(("confirm", "removed"), [("y", True), ("", False)])
def test_two_numbers_plan_only_those_two_then_ask(make_ctx, tmp_path, console, confirm, removed):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian",
                         installed={"gnome-tour", "gnome-weather", "gnome-maps"})
    apt_simulation(runner)
    staged(ctx, f"y\n1 3\n{confirm}\n")
    assert ">> Remove 2 packages? [y/n] (n)" in output(console)
    expected = ("env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "remove", "-y", "gnome-tour", "gnome-maps")
    assert mutating_argvs(runner) == ([expected] if removed else [])


@pytest.mark.parametrize("mode", ["arrows", "numbered"])
def test_arrow_keys_and_numbered_mode_give_the_same_answer(make_ctx, tmp_path, monkeypatch, mode):
    ctx, _ = m9_ctx(make_ctx, tmp_path, installed={"gnome-tour", "gnome-weather", "gnome-maps"})
    (question,) = gnome().questions(ctx)
    if mode == "numbered":
        monkeypatch.setenv("LINOP_NUMBERED", "1")
        answer = question.picker(ctx.log.console, io.StringIO("1 3\n"), [])
    else:
        pressed = iter([keys.SPACE, keys.DOWN, keys.DOWN, keys.SPACE, keys.ENTER])
        real = keys.pick_many
        monkeypatch.setattr(keys, "interactive", lambda console, stream: True)
        monkeypatch.setattr(keys, "pick_many", lambda console, title, labels, chosen, **kw: real(
            console, title, labels, chosen, keys=lambda: next(pressed)))
        answer = question.picker(ctx.log.console, None, [])
    assert answer == ["gnome-tour", "gnome-maps"]


# ------------------------------------------------------------------ older profiles: one boolean per app
OLD_PROFILE = '["debloat.gnome"]\ngnome-maps = true\ngnome-tour = false\nepiphany = true\n'


def test_old_boolean_answers_are_the_ticks(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps", "gnome-tour"}, profile=OLD_PROFILE)
    answers = gnome().default_answers(ctx)  # what `linop apply` uses
    assert answers == {"remove": ["gnome-maps", "epiphany"]}
    plan = gnome().plan(ctx, answers)
    assert plan.actions[0].argv == ("pacman", "-Rs", "--noconfirm", "gnome-maps")
    assert "not installed (nothing to do): epiphany" in notes(plan)


def test_old_answers_survive_the_new_format(make_ctx, tmp_path):
    ctx, runner = m9_ctx(make_ctx, tmp_path, family="debian", installed={"gnome-maps", "gnome-tour"},
                         profile=OLD_PROFILE)
    apt_simulation(runner)
    staged(ctx, "y\n\n\n")  # keep the pre-ticks, do not confirm the removal
    section = ctx.profile.section("debloat.gnome")
    assert section["remove"] == ["gnome-maps", "epiphany"]  # epiphany is not installed here: its tick is kept
    assert section["gnome-maps"] is True and section["gnome-tour"] is False and section["epiphany"] is True
    assert not mutating_argvs(runner)


def test_saved_list_wins_over_old_booleans(make_ctx, tmp_path):
    ctx, _ = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps"},
                    profile='["debloat.gnome"]\ngnome-maps = true\nremove = []\n')
    assert gnome().default_answers(ctx) == {"remove": []}


def test_missing_mapping_is_reported_never_guessed(make_ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(gnome_mod, "catalogue", lambda: [("gnome-maps", "Maps"), ("no-such-id", "Ghost")])
    ctx, runner = m9_ctx(make_ctx, tmp_path, installed={"gnome-maps"})
    plan = gnome().plan(ctx, ticked("gnome-maps", "no-such-id"))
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
    outcome = staged(ctx, f"y\n1\n{last}\n")
    assert ">> Remove gnome-maps? [y/n] (n)" in output(console)
    assert "removed packages are not rolled back" in output(console)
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
