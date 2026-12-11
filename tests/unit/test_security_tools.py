"""M8a tools, scans, BlackArch, the APP-004 cyber skip, the dashboard and the `linop check` summary.
FakeRunner + tmp_path only: nothing touches the real system."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from seckit import calls, ids, index, mutated, notes, picker_answer, put, question, root_of, sec_ctx

from fai_linop.apps.catalog import AppCatalog
from fai_linop.apps.install import AppsModule, install_names
from fai_linop.core.log import read_log
from fai_linop.core.registry import default_registry
from fai_linop.core.runner import Result
from fai_linop.core.state import FAILED
from fai_linop.detect.distro import Distribution
from fai_linop.package.pacman import BLACKARCH_KEY
from fai_linop.security.blackarch import (
    ROOT_DIR,
    ROOT_STRAP,
    BlackArchModule,
    cyber_skipped,
    normalise_checksum,
    remove_section,
)
from fai_linop.security.dashboard import summary_rows, tool_rows
from fai_linop.security.scan import ScanModule, clamscan_summary, lynis_summary
from fai_linop.security.tools import ToolsModule, category_problems, load_categories
from fai_linop.ui.report import Reporter
from helpers import output

SECURITY_IDS = {"security.blackarch", "security.tools", "security.firewall", "security.hardening", "security.ssh",
                "security.hardened", "security.scan"}
BA_CONF = ("[options]\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n\n#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n")
STRAP = b"#!/bin/bash\necho strap\n"


def plan_of(module, ctx, answers=None):
    answers = module.default_answers(ctx) if answers is None else answers
    assert not [p for p in module.validate(ctx, answers) if p.blocking]
    return module.plan(ctx, answers)


# ===================================================================== registration
def test_security_modules_registered_in_the_security_menu():
    reg = default_registry()
    mods = {m.id: m for m in reg.all_modules()}
    assert SECURITY_IDS <= set(mods)
    deferred = {m.id for m, _ in reg.deferred_for_menu("security")}  # D38 e + h (security.tools, v4.1.1)
    assert deferred == {"security.firewall", "security.hardening", "security.ssh", "security.hardened",
                        "security.scan", "security.tools"}
    assert {m.id for m in reg.for_menu("security")} == SECURITY_IDS - deferred == {"security.blackarch"}
    claimed = {f for i in SECURITY_IDS for f in mods[i].features}
    assert claimed == {f"SEC-{n:03d}" for n in range(1, 21)}
    assert mods["security.blackarch"].order < mods["apps.install"].order  # APP-004 answer known before Applications
    assert mods["security.blackarch"].reversible is False


# ===================================================================== tools
def test_categories_cover_the_brief_and_map_to_the_table():
    cats = load_categories()
    assert [c.name for c in cats.values()] == ["Network analysis", "Web testing", "OSINT", "Forensics",
                                               "Reverse engineering", "Defence", "System audit", "Wireless",
                                               "Password audit"]
    assert category_problems(cats) == []
    v25 = {"arch-audit", "clamav", "rkhunter", "lynis", "firejail", "nethogs"}  # SEC-001 set
    assert v25 <= {t for c in cats.values() for t in c.tools}


def test_nothing_selected_by_default(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path)
    module = ToolsModule()
    assert module.default_answers(ctx) == {"categories": []}  # no selection: no third-party question (D37)
    plan = plan_of(module, ctx)
    assert plan.empty and "no tool category selected" in notes(plan)


def test_defence_and_audit_on_arch_and_debian(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, installed={"lynis"})
    module = ToolsModule()
    plan = plan_of(module, ctx, {"categories": ["defence", "audit"], "third_party": False})
    names = install_names(plan.actions[0], ctx.facts["package_manager"].native)
    assert set(names) == {"clamav", "rkhunter", "firejail", "arch-audit"}  # lynis installed: skipped
    assert "debsecan" in notes(plan) and "Debian tooling" in notes(plan)  # reported with its reason
    ctx2, _ = sec_ctx(make_ctx, tmp_path / "deb", family="debian")
    plan2 = plan_of(module, ctx2, {"categories": ["audit"], "third_party": False})
    assert "debsecan" in plan2.actions[-1].argv and "arch-audit" not in plan2.actions[-1].argv


def test_third_party_tools_are_shown_separately_and_need_a_yes(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path)
    module = ToolsModule()
    plan = plan_of(module, ctx, {"categories": ["web"], "third_party": False})
    assert "burpsuite (aur)" in notes(plan) and "NOT allowed" in notes(plan)
    assert not any(a.id.startswith("aur.") for a in plan.actions)
    plan = plan_of(module, ctx, {"categories": ["web"], "third_party": True})
    assert any(a.id.startswith("aur.") for a in plan.actions) and "allowed" in notes(plan)


def test_aur_helper_present_still_needs_the_explicit_yes(make_ctx, tmp_path):
    ctx, _ = sec_ctx(make_ctx, tmp_path, programs={"yay": "/usr/bin/yay"})
    module = ToolsModule()
    plan = plan_of(module, ctx, {"categories": ["web"], "third_party": False})
    assert "burpsuite (aur)" in notes(plan) and "NOT allowed" in notes(plan)
    assert not any("burpsuite" in " ".join(a.argv or ()) for a in plan.actions)
    plan = plan_of(module, ctx, {"categories": ["web"], "third_party": True})
    assert any("burpsuite" in " ".join(a.argv or ()) for a in plan.actions)
    aur = next(a for a in plan.actions if a.id == "aur.install")
    assert aur.review is not None and aur.review.question.key == "aur_review_ok"  # K-201: asked by the flow


def test_category_picker(make_ctx, tmp_path):
    ctx, _ = sec_ctx(make_ctx, tmp_path)
    q = question(ToolsModule(), ctx, "categories")
    assert picker_answer(q, "1 3\n", []) == ["network", "osint"]
    assert picker_answer(q, "x\nall\n", []) == list(load_categories())
    assert picker_answer(q, "\n", ["forensics"]) == ["forensics"]
    assert picker_answer(q, "none\n", ["forensics"]) == []


def test_dashboard_rows(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, installed={"nmap"})
    rows = {r.tool: r for r in tool_rows(ctx, load_categories())}
    assert rows["nmap"].installed and rows["nmap"].function == "Network scanner"
    assert rows["tcpdump"].status == "not installed"
    assert rows["debsecan"].status.startswith("not available here")


# ===================================================================== scans
SCANNERS = {p: f"/usr/bin/{p}" for p in ("clamscan", "freshclam", "rkhunter", "lynis", "arch-audit")}
ALL_SCANS = {"clamav": True, "rkhunter": True, "lynis": True, "cve": True}


def test_scans_update_databases_first_and_log_output(make_ctx, tmp_path, paths):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs=SCANNERS)
    runner.on(["test", "-f", "/var/lib/rkhunter/db/rkhunter.dat"], returncode=1)
    runner.on(["systemctl", "list-unit-files", "clamav-freshclam.service"], stdout="clamav-freshclam.service disabled\n")
    home = str(tmp_path / "home")
    runner.on(["clamscan", "-r", "-i", home], stdout="----------- SCAN SUMMARY -----------\nInfected files: 0\n")
    module = ScanModule()
    plan = plan_of(module, ctx, ALL_SCANS)
    assert ids(plan) == ["clamav.freshclam", "clamav.service", "clamav.scan", "rkhunter.propupd", "rkhunter.check",
                         "lynis.audit", "cve.audit"]
    result = module.apply(ctx, plan)
    assert result.status == "completed"
    seq = calls(runner)
    assert index(seq, ("freshclam",)) < index(seq, ("clamscan", "-r", "-i", home))
    assert index(seq, ("rkhunter", "--propupd")) < index(seq, ("rkhunter", "--check", "--sk", "--rwo"))
    assert ("arch-audit",) in seq
    logged = [e for e in read_log(paths.log_file("test-run")) if e.get("msg") == "clamav.scan output"]
    assert logged and "Infected files: 0" in logged[0]["output"]


def test_scan_findings_rc_is_not_a_failure_but_an_error_is(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs={"clamscan": "/usr/bin/clamscan"})
    home = str(tmp_path / "home")
    runner.on(["clamscan", "-r", "-i", home], stdout="Infected files: 2\n", returncode=1)
    module = ScanModule()
    answers = {"clamav": True, "rkhunter": False, "lynis": False, "cve": False}
    assert module.apply(ctx, plan_of(module, ctx, answers)).status == "completed"
    runner.on(["clamscan", "-r", "-i", home], returncode=2, stderr="can't open")
    assert module.apply(ctx, plan_of(module, ctx, answers)).status == FAILED
    assert clamscan_summary("Infected files: 2") == "2 infected file(s)"
    assert lynis_summary("  Hardening index : 64 [############        ]") == "hardening index 64"


def test_baseline_present_and_freshclam_service_active_skip_their_steps(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs=SCANNERS)
    runner.on(["systemctl", "is-active", "clamav-freshclam"], stdout="active")
    plan = plan_of(ScanModule(), ctx, ALL_SCANS)
    assert "clamav.freshclam" not in ids(plan) and "rkhunter.propupd" not in ids(plan)
    assert "kept current by clamav-freshclam" in notes(plan)


def test_cve_scanner_per_family(make_ctx, tmp_path):
    only_cve = {"clamav": False, "rkhunter": False, "lynis": False, "cve": True}
    ctx, _ = sec_ctx(make_ctx, tmp_path / "d", family="debian", programs={"debsecan": "/usr/bin/debsecan"})
    assert plan_of(ScanModule(), ctx, only_cve).actions[0].argv == ("debsecan",)
    ctx, _ = sec_ctx(make_ctx, tmp_path / "f", family="fedora", programs={"dnf": "/usr/bin/dnf"})
    assert plan_of(ScanModule(), ctx, only_cve).actions[0].argv == ("dnf", "updateinfo", "list", "--security")
    ctx, _ = sec_ctx(make_ctx, tmp_path / "u")
    ctx.facts["system"] = SimpleNamespace(distribution=Distribution(id="void", family=None))
    plan = ScanModule().plan(ctx, only_cve)
    assert plan.empty and "unsupported" in notes(plan)
    ctx, _ = sec_ctx(make_ctx, tmp_path / "a")  # arch-audit not installed: reported, not installed here
    plan = plan_of(ScanModule(), ctx, only_cve)
    assert plan.empty and "arch-audit is not installed" in notes(plan)


def test_scans_dry_run_runs_nothing(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs=SCANNERS, dry_run=True)
    module = ScanModule()
    module.apply(ctx, plan_of(module, ctx, ALL_SCANS))
    seq = calls(runner)
    assert runner.executed_mutating == []
    assert not any(c[0] in ("clamscan", "lynis", "arch-audit") or c[:2] == ("rkhunter", "--check") for c in seq)


# ===================================================================== BlackArch
def ba_ctx(make_ctx, tmp_path, conf=BA_CONF, family="arch", installed=(), tamper=None, dry_run=False):
    """``tamper``: bytes the user writes into the downloaded strap.sh after the check, before root copies it."""
    ctx, runner = sec_ctx(make_ctx, tmp_path, family=family, installed=installed, dry_run=dry_run)
    if family == "arch":
        Path(ctx.facts["package_manager"].repos.pacman_conf).write_text(conf)
    root_copy: dict[str, bytes] = {}

    def curl(argv):
        out = Path(argv[argv.index("-o") + 1])
        out.write_bytes(STRAP)
        return Result(argv, 0)

    def install(argv):  # `sudo install -m 0700 -o root -g root <download> ROOT_STRAP`: root's copy
        if argv[-1] == ROOT_STRAP:
            if tamper is not None:
                Path(argv[-2]).write_bytes(tamper)
            root_copy["strap"] = Path(argv[-2]).read_bytes()
        return Result(argv, 0)

    def digest(argv):  # `sudo sha256sum|sha1sum ROOT_STRAP`, hashed as root
        algo = hashlib.sha256 if "sha256sum" in argv else hashlib.sha1
        return Result(argv, 0, f"{algo(root_copy.get('strap', b'')).hexdigest()}  {argv[-1]}\n")

    runner.on(["curl"], prefix=True, respond=curl)
    runner.on(["install"], prefix=True, respond=install)
    runner.on(["sha256sum", ROOT_STRAP], respond=digest)
    runner.on(["sha1sum", ROOT_STRAP], respond=digest)
    return ctx, runner


def test_blackarch_is_arch_only(make_ctx, tmp_path):
    ctx, _ = ba_ctx(make_ctx, tmp_path, family="debian")
    problems = BlackArchModule().validate(ctx, {})
    assert problems and problems[0].blocking and "Arch only" in problems[0].message


def test_blackarch_never_runs_strap_without_a_pin(make_ctx, tmp_path):
    ctx, _ = ba_ctx(make_ctx, tmp_path)
    module = BlackArchModule()
    assert module.default_answers(ctx) == {"action": "install", "tools": "none", "strap_checksum": ""}
    plan = plan_of(module, ctx, {"action": "install", "tools": "full", "strap_checksum": "not-a-sum"})
    assert plan.empty and "no pinned strap.sh checksum" in notes(plan) and "not enabled" in notes(plan)
    assert normalise_checksum(" " + "A" * 64) == "a" * 64 and normalise_checksum("abc") == ""


def test_blackarch_plan_marks_one_way_and_installs_full_without_overwrite(make_ctx, tmp_path, console):
    ctx, runner = ba_ctx(make_ctx, tmp_path)
    module = BlackArchModule()
    pin = hashlib.sha256(STRAP).hexdigest()
    plan = plan_of(module, ctx, {"action": "install", "tools": "full", "strap_checksum": pin})
    assert ids(plan) == ["blackarch.backup", "blackarch.download", "blackarch.checksum", "blackarch.secure",
                         "blackarch.strap", "blackarch.cleanup", "repo.multilib", "repo.multilib-sync",
                         "pacman.install", "blackarch.tools"]
    strap = plan.actions[4]
    assert strap.one_way and not strap.reversible and "ONE-WAY" in strap.description
    # v4.1.1 301: root runs its own copy, never the file in the user's run folder
    assert strap.sudo and strap.argv == ("bash", ROOT_STRAP)
    assert str(ctx.paths.runs_dir) not in " ".join(strap.argv)
    tools = plan.actions[-1]
    assert tools.argv == ("pacman", "-S", "--needed", "--noconfirm", "blackarch") and "--overwrite" not in tools.argv
    assert "APP-004" in notes(plan)
    Reporter(ctx.log).show_plan(module, plan, False)
    assert "ONE-WAY, not covered by rollback" in output(console)


def test_blackarch_checksum_match_runs_strap_then_deletes_it(make_ctx, tmp_path):
    ctx, runner = ba_ctx(make_ctx, tmp_path)
    module = BlackArchModule()
    pin = hashlib.sha1(STRAP).hexdigest()  # noqa: S324 - blackarch.org publishes sha1 sums
    plan = plan_of(module, ctx, {"action": "install", "tools": "none", "strap_checksum": pin})
    result = module.apply(ctx, plan)
    assert result.status == "completed"
    strap = Path(plan.actions[1].path)
    seq = mutated(runner)
    everything = calls(runner)
    copy = ("install", "-m", "0700", "-o", "root", "-g", "root", str(strap), ROOT_STRAP)
    assert next(i for i, c in enumerate(seq) if c[0] == "curl") < index(seq, copy) < index(seq, ("bash", ROOT_STRAP))
    assert index(seq, ("install", "-d", "-m", "0700", "-o", "root", "-g", "root", ROOT_DIR)) < index(seq, copy)
    rehash = index(everything, ("sha1sum", ROOT_STRAP))  # hashed again as root, on root's copy
    assert index(everything, copy) < rehash < index(everything, ("bash", ROOT_STRAP))
    assert not strap.exists()  # no strap.sh left behind
    assert seq[-1] == ("rm", "-rf", ROOT_DIR)  # nor its root copy
    rb = module.rollback(ctx, ctx.journal.entries)
    assert any("ONE-WAY" in m and "blackarch.strap" in m for m in rb.messages)


def test_blackarch_root_copy_changed_after_the_check_is_never_run(make_ctx, tmp_path):
    """v4.1.1 301: the download is changed between the check and sudo — root's copy no longer matches."""
    ctx, runner = ba_ctx(make_ctx, tmp_path, tamper=b"#!/bin/bash\nevil\n")
    module = BlackArchModule()
    pin = hashlib.sha256(STRAP).hexdigest()
    plan = plan_of(module, ctx, {"action": "install", "tools": "core", "strap_checksum": pin})
    result = module.apply(ctx, plan)
    assert result.failed == ["blackarch.secure"] and result.status == "partial"
    assert "blackarch.checksum" in result.done
    seq = mutated(runner)
    assert not any(c[0] == "bash" for c in seq) and not any(c[:2] == ("pacman", "-S") for c in seq)
    assert seq[-1] == ("rm", "-rf", ROOT_DIR) and not Path(plan.actions[1].path).exists()
    assert any("root copy" in m and "MISMATCH" in m for m in result.messages)
    failed = [e for e in ctx.journal.entries if e["action"] == "blackarch.secure"][-1]
    assert failed["status"] == FAILED


def test_blackarch_cleanup_runs_even_when_strap_fails(make_ctx, tmp_path):
    """v4.1.2 #8: strap.sh exits 1 — the downloaded script and root's copy are still deleted."""
    ctx, runner = ba_ctx(make_ctx, tmp_path)
    runner.on(["bash", ROOT_STRAP], returncode=1)
    module = BlackArchModule()
    pin = hashlib.sha1(STRAP).hexdigest()  # noqa: S324 - blackarch.org publishes sha1 sums
    plan = plan_of(module, ctx, {"action": "install", "tools": "none", "strap_checksum": pin})
    result = module.apply(ctx, plan)
    assert "blackarch.strap" in result.failed and "blackarch.cleanup" not in result.done
    assert mutated(runner)[-1] == ("rm", "-rf", ROOT_DIR)
    assert not Path(plan.actions[1].path).exists()


def test_blackarch_dry_run_runs_nothing_as_root(make_ctx, tmp_path):
    ctx, runner = ba_ctx(make_ctx, tmp_path, dry_run=True)
    module = BlackArchModule()
    pin = hashlib.sha256(STRAP).hexdigest()
    module.apply(ctx, plan_of(module, ctx, {"action": "install", "tools": "none", "strap_checksum": pin}))
    assert runner.executed_mutating == [] and not any(c[0] == "sha256sum" for c in calls(runner))


def test_blackarch_checksum_mismatch_aborts_before_strap(make_ctx, tmp_path):
    ctx, runner = ba_ctx(make_ctx, tmp_path)
    module = BlackArchModule()
    plan = plan_of(module, ctx, {"action": "install", "tools": "core", "strap_checksum": "0" * 64})
    result = module.apply(ctx, plan)
    assert result.failed == ["blackarch.checksum"] and result.status == "partial"
    assert not any(c[0] == "bash" for c in mutated(runner))
    assert not any(c[:2] == ("pacman", "-S") for c in mutated(runner))
    assert not Path(plan.actions[1].path).exists()
    assert any("MISMATCH" in m for m in result.messages)


def test_blackarch_active_repo_core_tools_only(make_ctx, tmp_path):
    conf = BA_CONF.replace("#[multilib]\n#Include", "[multilib]\nInclude") + "\n[blackarch]\nServer = https://x/$repo\n"
    ctx, runner = ba_ctx(make_ctx, tmp_path, conf=conf)
    plan = plan_of(BlackArchModule(), ctx, {"action": "install", "tools": "core", "strap_checksum": ""})
    assert "ACTIVE" in notes(plan)
    assert ids(plan) == ["pacman.install", "blackarch.tools"]
    assert plan.actions[-1].argv[-3:] == ("blackarch-webapp", "blackarch-networking", "blackarch-wireless")
    runner.on(["pacman", "-Sgq", "blackarch-webapp", "blackarch-networking", "blackarch-wireless"], stdout="a\nb\n")
    runner.on(["pacman", "-Qgq", "blackarch-webapp", "blackarch-networking", "blackarch-wireless"], stdout="a\nb\n")
    plan = plan_of(BlackArchModule(), ctx, {"action": "install", "tools": "core", "strap_checksum": ""})
    assert "blackarch.tools" not in ids(plan) and "nothing to do" in notes(plan)


def test_blackarch_remove_lists_every_item(make_ctx, tmp_path):
    conf = ("[options]\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n\n[blackarch]\n"
            "Include = /etc/pacman.d/blackarch-mirrorlist\n\n#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n")
    ctx, runner = ba_ctx(make_ctx, tmp_path, conf=conf, installed={"blackarch-keyring"})
    module = BlackArchModule()
    plan = plan_of(module, ctx, {"action": "remove", "tools": "none", "strap_checksum": ""})
    assert ids(plan) == ["blackarch.remove-keyring", "blackarch.conf", "blackarch.key", "blackarch.refresh"]
    assert plan.actions[0].argv[-1] == "blackarch-keyring"  # only the installed one
    new = plan.actions[ids(plan).index("blackarch.conf")].content
    assert "[blackarch]" not in new and "blackarch-mirrorlist" not in new
    assert "#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n" in new  # the next commented section is kept
    assert "kept: installed BlackArch tools" in notes(plan)
    assert remove_section("[blackarch]\nServer = x\n[core]\n") == "[core]\n"
    runner.on(["pacman-key", "--list-keys", BLACKARCH_KEY], returncode=2)
    keyless = plan_of(module, ctx, {"action": "remove", "tools": "none", "strap_checksum": ""})
    assert "blackarch.key" not in ids(keyless) and "blackarch.refresh" in ids(keyless)
    gone = plan_of(module, ba_ctx(make_ctx, tmp_path / "x")[0],{"action": "remove", "tools": "none",
                                                                "strap_checksum": ""})
    assert gone.empty and "not present" in notes(gone)


# ===================================================================== APP-004
def apps_profile(tools: str, enabled=True) -> str:
    cyber = ", ".join(f'"{a}"' for a in AppCatalog.load().preset("cyber"))  # the cyber group's apps, one by one
    return (f'[modules]\n"security.blackarch" = {str(enabled).lower()}\n\n[packages]\ngroups = ["base"]\n'
            f'extra = [{cyber}]\n'
            f'\n["security.blackarch"]\naction = "install"\ntools = "{tools}"\n')


def test_cyber_preset_skipped_with_blackarch_full(make_ctx, tmp_path):
    module = AppsModule()
    ctx, _ = sec_ctx(make_ctx, tmp_path, profile=apps_profile("full"))
    Path(ctx.facts["package_manager"].repos.pacman_conf).write_text(BA_CONF + "\n[blackarch]\nServer = x\n")
    assert cyber_skipped(ctx.profile)
    plan = plan_of(module, ctx)
    names = install_names(next(a for a in plan.actions if a.id == "pacman.install"), ctx.facts["package_manager"].native)
    assert "nmap" not in names and "curl" in names
    assert "cyber tools skipped" in notes(plan) and "APP-004" in notes(plan)
    cyber = AppCatalog.load().preset("cyber")
    assert all(app in notes(plan) for app in cyber)


def test_cyber_preset_kept_without_blackarch_full(make_ctx, tmp_path):
    module = AppsModule()
    for text in (apps_profile("core"), apps_profile("full", enabled=False)):
        ctx, _ = sec_ctx(make_ctx, tmp_path / str(abs(hash(text))), profile=text)
        plan = plan_of(module, ctx)
        names = install_names(next(a for a in plan.actions if a.id == "pacman.install"),
                              ctx.facts["package_manager"].native)
        assert "nmap" in names and "cyber tools skipped" not in notes(plan)
    ctx, _ = sec_ctx(make_ctx, tmp_path / "deb", family="debian", profile=apps_profile("full"))
    assert "cyber tools skipped" not in notes(plan_of(module, ctx))  # BlackArch is Arch only


def test_cyber_tools_installed_when_blackarch_is_not_active(make_ctx, tmp_path):
    ctx, _ = sec_ctx(make_ctx, tmp_path, profile=apps_profile("full"))  # empty pin: BlackArch was never enabled
    plan = plan_of(AppsModule(), ctx)
    names = install_names(next(a for a in plan.actions if a.id == "pacman.install"), ctx.facts["package_manager"].native)
    assert "nmap" in names and "cyber tools skipped" not in notes(plan)
    assert "BlackArch not active — cyber tools installed from the repositories" in notes(plan)


@pytest.mark.parametrize(("pin", "skipped"), [(hashlib.sha256(STRAP).hexdigest(), True), ("0" * 64, False)])
def test_cyber_preset_follows_the_blackarch_result_of_this_run(make_ctx, tmp_path, pin, skipped):
    ctx, runner = ba_ctx(make_ctx, tmp_path)
    ctx.profile = sec_ctx(make_ctx, tmp_path / "p", profile=apps_profile("full"))[0].profile
    module = BlackArchModule()
    module.apply(ctx, plan_of(module, ctx, {"action": "install", "tools": "full", "strap_checksum": pin}))
    assert ("cyber tools skipped" in notes(plan_of(AppsModule(), ctx))) is skipped


# ===================================================================== check summary (SEC-020)
def test_check_summary_is_read_only(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs={"ufw": "/usr/bin/ufw", "usbguard": "/usr/bin/usbguard"})
    root = root_of(ctx)
    put(root, "/etc/ufw/ufw.conf", "ENABLED=yes\n")
    runner.on(["systemctl", "is-active", "ufw"], stdout="active")
    put(root, "/proc/sys/kernel/dmesg_restrict", "1\n")
    put(root, "/proc/sys/kernel/sysrq", "16\n")
    put(root, "/etc/pacman.conf", "[options]\n[blackarch]\nServer = x\n")
    rows = {r.item: r for r in summary_rows(ctx)}
    assert rows["Firewall"].state == "ufw enabled (unit active)" and rows["Firewall"].good
    assert rows["sysctl hardening"].state.endswith("1/2 keys hardened") and rows["sysctl hardening"].good is False
    assert rows["SSH server"].state == "not installed"
    assert rows["OpenSnitch"].state == "not installed" and rows["USBGuard"].state == "usbguard inactive"
    assert rows["BlackArch"].state == "repository active"
    assert runner.executed_mutating == []
    assert all(not c.sudo for c in runner.calls)  # never prompts for a password
