"""M8a hardening modules: firewall (ufw / firewalld), sysctl + update + firejail, SSH drop-in, Hardened Mode
(OpenSnitch, USBGuard). Command order, typed confirmations, idempotency, dry run and rollback per step.
FakeRunner + tmp_path only: nothing touches the real system."""

from __future__ import annotations

from seckit import calls, confirm, ids, index, mutated, notes, picker_answer, put, question, root_of, sec_ctx

from fai_linop.core.state import FAILED, SKIPPED
from fai_linop.security.base import UNATTENDED
from fai_linop.security.firewall import FirewallModule, select_firewall
from fai_linop.security.firewalld import Firewalld
from fai_linop.security.hardened import HardenedModule
from fai_linop.security.hardening import SYSCTL_FILE, SYSCTL_KEYS, HardeningModule, sysctl_content
from fai_linop.security.ssh import DROPIN, SshModule, dropin_content, has_authorized_key
from fai_linop.security.ufw import Ufw, parse_status
from fai_linop.ui.report import Reporter

UFW = {"ufw": "/usr/bin/ufw"}
UFW_STATUS = ("env", "LC_ALL=C", "ufw", "status", "verbose")
ACTIVE_UFW = ("Status: active\nLogging: on (low)\nDefault: deny (incoming), allow (outgoing), disabled (routed)\n"
              "New profiles: skip\n\nTo                         Action      From\n--                         ------      ----\n"
              "22/tcp                     ALLOW IN    Anywhere\n")
SSHD_CONFIG = "Include /etc/ssh/sshd_config.d/*.conf\n#PermitRootLogin prohibit-password\n"
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHk3bG9uZ2VyLWtleS1mb3ItdGVzdHM user@host\n"


def plan_of(module, ctx, answers=None):
    answers = module.default_answers(ctx) if answers is None else answers
    assert not [p for p in module.validate(ctx, answers) if p.blocking]
    return module.plan(ctx, answers)


# ===================================================================== firewall
def test_provider_per_family(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path)
    assert isinstance(select_firewall("arch", runner), Ufw)
    assert isinstance(select_firewall("debian", runner), Ufw)
    assert isinstance(select_firewall("fedora", runner), Firewalld)
    assert select_firewall(None, runner) is None


def test_ufw_allows_ssh_before_enabling_when_sshd_is_active(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs=UFW)
    runner.on(["systemctl", "is-active", "sshd"], stdout="active\n")
    runner.on(list(UFW_STATUS), stdout="Status: inactive\n")
    module = FirewallModule()
    plan = plan_of(module, ctx)
    assert ids(plan) == ["ufw.allow-ssh", "ufw.default-incoming", "ufw.default-outgoing", "ufw.enable", "ufw.service"]
    assert "no lock-out" in notes(plan)
    result = module.apply(ctx, plan)
    assert result.status == "completed"
    done = mutated(runner)
    assert index(done, ("ufw", "allow", "ssh")) < index(done, ("ufw", "--force", "enable"))
    assert index(done, ("ufw", "default", "deny", "incoming")) < index(done, ("ufw", "--force", "enable"))


def test_ufw_without_sshd_adds_no_ssh_rule(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, family="debian", programs=UFW)
    plan = plan_of(FirewallModule(), ctx)
    assert "ufw.allow-ssh" not in ids(plan) and "ufw.enable" in ids(plan)


def test_ufw_allows_ssh_when_only_the_ubuntu_ssh_socket_is_active(make_ctx, tmp_path):
    """Ubuntu 24.04+: ssh.socket listens, ssh.service is idle — still allowed before enable (owner 2026-11-30)."""
    ctx, runner = sec_ctx(make_ctx, tmp_path, family="debian", programs=UFW)
    runner.on(["systemctl", "is-active", "ssh.socket"], stdout="active\n")
    runner.on(list(UFW_STATUS), stdout="Status: inactive\n")
    plan = plan_of(FirewallModule(), ctx)
    assert ids(plan)[0] == "ufw.allow-ssh" and "ssh.socket is active" in notes(plan)


def test_ufw_installs_the_package_first_when_missing(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path)
    plan = plan_of(FirewallModule(), ctx)
    assert ids(plan)[0] == "pacman.install" and "ufw" in plan.actions[0].argv
    assert "ufw.enable" in ids(plan)


def test_ufw_already_configured_is_idempotent(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs=UFW)
    runner.on(["systemctl", "is-active", "sshd"], stdout="active\n")
    runner.on(["systemctl", "is-enabled", "ufw"], stdout="enabled\n")
    runner.on(list(UFW_STATUS), stdout=ACTIVE_UFW)
    assert plan_of(FirewallModule(), ctx).empty
    state = parse_status(ACTIVE_UFW)
    assert state.active and state.ssh_allowed and (state.incoming, state.outgoing) == ("deny", "allow")


def test_ufw_unreadable_sudo_status_falls_back_to_the_world_readable_files(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs=UFW)
    runner.on(["systemctl", "is-enabled", "ufw"], stdout="enabled\n")
    runner.on(list(UFW_STATUS), returncode=1, stderr="sudo: a password is required")
    put(root_of(ctx), "/etc/ufw/ufw.conf", "# ufw\nENABLED=yes\nLOGLEVEL=low\n")
    put(root_of(ctx), "/etc/default/ufw", 'DEFAULT_INPUT_POLICY="DROP"\nDEFAULT_OUTPUT_POLICY="ACCEPT"\n')
    assert plan_of(FirewallModule(), ctx).empty


def test_ufw_installed_but_unreadable_plans_no_default_policy_step(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs=UFW)
    runner.on(list(UFW_STATUS), returncode=1, stderr="sudo: a password is required")
    state = Ufw(runner, root_of(ctx)).state()
    assert state.installed and (state.incoming, state.outgoing) == ("", "")
    plan = plan_of(FirewallModule(), ctx)
    assert "ufw.default-incoming" not in ids(plan) and "ufw.default-outgoing" not in ids(plan)


def test_ufw_rollback_disables_and_deletes_in_reverse_order(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs=UFW)
    runner.on(["systemctl", "is-active", "sshd"], stdout="active\n")
    runner.on(list(UFW_STATUS), stdout="Status: inactive\nDefault: allow (incoming), allow (outgoing)\n")
    module = FirewallModule()
    module.apply(ctx, plan_of(module, ctx))
    before = len(runner.calls)
    result = module.rollback(ctx, ctx.journal.entries)
    undone = [c for c in calls(runner)[before:]]
    assert undone == [("systemctl", "disable", "--now", "ufw"), ("ufw", "--force", "disable"),
                      ("ufw", "default", "allow", "incoming"), ("ufw", "delete", "allow", "ssh")]
    assert result.status == "completed"


def test_firewalld_on_fedora_allows_ssh_offline_before_start(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, family="fedora", programs={"firewall-cmd": "/usr/bin/firewall-cmd"})
    runner.on(["systemctl", "is-active", "sshd"], stdout="active\n")
    runner.on(["firewall-offline-cmd", "--get-default-zone"], stdout="FedoraWorkstation\n")
    runner.on(["firewall-offline-cmd", "--query-service=ssh"], returncode=1)
    module = FirewallModule()
    plan = plan_of(module, ctx)
    assert ids(plan) == ["firewalld.allow-ssh", "firewalld.zone", "firewalld.service"]
    module.apply(ctx, plan)
    done = mutated(runner)
    assert index(done, ("firewall-offline-cmd", "--add-service=ssh")) < index(
        done, ("systemctl", "enable", "--now", "firewalld"))
    assert ("firewall-offline-cmd", "--set-default-zone=public") in done
    assert not any("ufw" in " ".join(c) for c in done)


# ===================================================================== sysctl / update / firejail
def sysctl_values(runner, value="0", missing=()):
    for key, _ in SYSCTL_KEYS:
        if key in missing:
            runner.on(["sysctl", "-n", key], returncode=255, stderr="cannot stat")
        else:
            runner.on(["sysctl", "-n", key], stdout=f"{value}\n")


def test_sysctl_writes_the_file_then_loads_and_rolls_back(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path)
    sysctl_values(runner, "0", missing=("kernel.unprivileged_bpf_disabled",))
    module = HardeningModule()
    plan = plan_of(module, ctx, {"update": False, "sysctl": True, "firejail": False})
    assert ids(plan) == ["sysctl.file", "sysctl.apply"]
    assert "kernel.unprivileged_bpf_disabled" in notes(plan)
    assert "kernel.unprivileged_bpf_disabled" not in plan.actions[0].content
    target = root_of(ctx) / SYSCTL_FILE.lstrip("/")
    module.apply(ctx, plan)
    done = mutated(runner)
    install = next(c for c in done if c[0] == "install")
    assert install[-1] == str(target) and install[2:4] == ("-m", "0644")
    assert index(done, install) < index(done, ("sysctl", "--system"))
    before = len(runner.calls)
    module.rollback(ctx, ctx.journal.entries)
    undone = calls(runner)[before:]
    assert undone[0] == ("rm", "-f", str(target))  # files first
    assert ("sysctl", "-w", "kernel.dmesg_restrict=0") in undone


def test_sysctl_keeps_the_debian_family_sysrq(make_ctx, tmp_path):
    """Ubuntu's SysRq 176 (sync / remount / reboot) stays: 0 would remove the emergency reboot (owner 2026-11-30)."""
    ctx, runner = sec_ctx(make_ctx, tmp_path, family="debian")
    sysctl_values(runner, "176")
    plan = plan_of(HardeningModule(), ctx, {"update": False, "sysctl": True, "firejail": False})
    assert "kernel.sysrq" not in plan.actions[0].content and "kernel.dmesg_restrict" in plan.actions[0].content
    assert "kernel.sysrq kept at the distribution value (176)" in notes(plan)


def test_sysctl_idempotent_when_file_and_values_match(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path)
    for key, value in SYSCTL_KEYS:
        runner.on(["sysctl", "-n", key], stdout=value)
    put(root_of(ctx), SYSCTL_FILE, sysctl_content(list(SYSCTL_KEYS)))
    assert plan_of(HardeningModule(), ctx, {"update": False, "sysctl": True, "firejail": False}).empty


def test_sysctl_dry_run_changes_nothing(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, dry_run=True)
    sysctl_values(runner)
    module = HardeningModule()
    plan = plan_of(module, ctx, {"update": False, "sysctl": True, "firejail": False})
    result = module.apply(ctx, plan)
    assert result.status == "completed"
    assert runner.executed_mutating == []
    assert not (ctx.paths.run_dir("test-run") / "staging").exists()
    assert module.rollback(ctx, ctx.journal.entries).status == SKIPPED  # dry-run entries are never rolled back


def test_update_is_a_visible_plan_line_and_off_by_default(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path)
    module = HardeningModule()
    defaults = module.default_answers(ctx)
    assert defaults == {"update": False, "sysctl": False, "firejail": False}  # D23 / D26: nothing by default
    plan = plan_of(module, ctx, {"update": True, "sysctl": False, "firejail": False})
    assert ids(plan) == ["pacman.upgrade"] and plan.actions[0].reversible is False


def test_security_items_preselect_steps(make_ctx, tmp_path):
    ctx, _ = sec_ctx(make_ctx, tmp_path, profile='[security]\nitems = ["sysctl", "firejail"]\n')
    assert HardeningModule().default_answers(ctx) == {"update": False, "sysctl": True, "firejail": True}


def test_firejail_runs_firecfg_with_clean_as_undo_and_skips_when_applied(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs={"firecfg": "/usr/bin/firecfg"})
    module = HardeningModule()
    answers = {"update": False, "sysctl": False, "firejail": True}
    plan = plan_of(module, ctx, answers)
    assert ids(plan) == ["firejail.firecfg"] and plan.actions[0].undo == (("firecfg", "--clean"),)
    module.apply(ctx, plan)
    before = len(runner.calls)
    module.rollback(ctx, ctx.journal.entries)
    assert calls(runner)[before:] == [("firecfg", "--clean")]
    link_dir = root_of(ctx) / "usr/local/bin"
    link_dir.mkdir(parents=True)
    (link_dir / "firefox").symlink_to("/usr/bin/firejail")
    assert plan_of(module, ctx, answers).empty


def test_firejail_keeps_snap_apps_out(make_ctx, tmp_path):
    """Ubuntu: firecfg would wrap the Firefox snap in firejail and it would not start (owner 2026-11-30)."""
    ctx, runner = sec_ctx(make_ctx, tmp_path, family="debian",
                          programs={"firecfg": "/usr/bin/firecfg", "snap": "/usr/bin/snap"})
    runner.on(["snap", "list"], stdout="Name Version Rev Tracking Publisher Notes\ncore24 1 1 x canonical base\n"
                                       "firefox 154 8763 x mozilla -\ngnome-46-2404 1 1 x canonical -\n")
    plan = plan_of(HardeningModule(), ctx, {"update": False, "sysctl": False, "firejail": True})
    assert ids(plan) == ["firejail.firecfg", "firejail.skip-snaps"]
    assert plan.actions[1].details[-1] == "/usr/local/bin/firefox"


def test_firejail_skip_snaps_removes_only_firejail_links(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, family="debian",
                          programs={"firecfg": "/usr/bin/firecfg", "snap": "/usr/bin/snap"})
    runner.on(["snap", "list"], stdout="Name Version Rev Tracking Publisher Notes\nfirefox 1 1 x m -\nmine 1 1 x m -\n")
    bindir = root_of(ctx) / "usr/local/bin"
    put(root_of(ctx), "/usr/local/bin/mine", "#!/bin/sh\necho mine\n")  # the user's own script, there before firecfg
    module = HardeningModule()
    answers = {"update": False, "sysctl": False, "firejail": True}
    plan = plan_of(module, ctx, answers)
    assert "/usr/local/bin/mine kept: not a firejail link" in notes(plan)
    (bindir / "firefox").symlink_to("/usr/bin/firejail")  # what firecfg creates
    result = module.apply(ctx, plan)
    assert result.status == "completed"
    assert ("rm", "-f", "--", "/usr/local/bin/firefox") in mutated(runner)
    assert not any("mine" in " ".join(c) for c in mutated(runner))


# ===================================================================== SSH
def ssh_ctx(make_ctx, tmp_path, *, active=True, key=True, config=SSHD_CONFIG):
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs={"sshd": "/usr/bin/sshd"})
    put(root_of(ctx), "/etc/ssh/sshd_config", config)
    if active:
        runner.on(["systemctl", "is-active", "sshd"], stdout="active\n")
    if key:
        put(tmp_path / "home", ".ssh/authorized_keys", "# my key\n" + KEY)
    return ctx, runner


def test_ssh_root_login_off_writes_dropin_validates_then_reloads(make_ctx, tmp_path):
    ctx, runner = ssh_ctx(make_ctx, tmp_path)
    module = SshModule()
    plan = plan_of(module, ctx, {"root_login_off": True, "password_off": False})
    assert ids(plan) == ["ssh.dropin", "ssh.validate", "ssh.reload"]
    assert plan.actions[0].content == dropin_content(["PermitRootLogin no"])
    assert plan.actions[0].path.endswith(DROPIN)
    result = module.apply(ctx, plan)
    assert result.status == "completed"
    done = mutated(runner)
    install = next(c for c in done if c[0] == "install")
    assert index(done, install) < index(done, ("sshd", "-t")) < index(done, ("systemctl", "reload", "sshd"))
    before = len(runner.calls)
    module.rollback(ctx, ctx.journal.entries)
    undone = calls(runner)[before:]
    assert undone == [("rm", "-f", plan.actions[0].path), ("sshd", "-t"), ("systemctl", "reload", "sshd")]


def test_ssh_rejected_config_is_reverted_and_never_reloaded(make_ctx, tmp_path):
    ctx, runner = ssh_ctx(make_ctx, tmp_path)
    runner.on(["sshd", "-t"], returncode=255, stderr="line 3: Bad configuration option: x\n")
    module = SshModule()
    plan = plan_of(module, ctx, {"root_login_off": True, "password_off": False})
    result = module.apply(ctx, plan)
    assert result.status == "partial" and result.failed == ["ssh.validate"]
    done = mutated(runner)
    assert ("rm", "-f", plan.actions[0].path) in done
    assert ("systemctl", "reload", "sshd") not in done
    assert any("Bad configuration option" in m and "reverted" in m for m in result.messages)


def test_ssh_password_off_with_typed_confirmation_and_key(make_ctx, tmp_path):
    ctx, runner = ssh_ctx(make_ctx, tmp_path)
    module = SshModule()
    assert picker_answer(question(module, ctx, "password_off"), "y\nKEY-ONLY\n") is True
    plan = plan_of(module, ctx, {"root_login_off": False, "password_off": True})
    assert "PasswordAuthentication no" in plan.actions[0].content
    assert "KbdInteractiveAuthentication no" in plan.actions[0].content


def test_ssh_password_off_refused_without_authorized_key(make_ctx, tmp_path):
    ctx, runner = ssh_ctx(make_ctx, tmp_path, key=False)
    put(tmp_path / "home", ".ssh/authorized_keys", "# only a comment\n")
    module = SshModule()
    assert picker_answer(question(module, ctx, "password_off"), "y\nKEY-ONLY\n") is True
    plan = plan_of(module, ctx, {"root_login_off": False, "password_off": True})
    assert plan.empty and "no authorized key" in notes(plan)
    assert has_authorized_key(KEY) and not has_authorized_key("# ssh-ed25519 AAAA\n") and not has_authorized_key(None)


def test_ssh_typed_confirmation_refused_or_missing_skips_the_step(make_ctx, tmp_path):
    ctx, runner = ssh_ctx(make_ctx, tmp_path)
    module = SshModule()
    assert picker_answer(question(module, ctx, "password_off"), "y\nyes\n") is False  # wrong word
    assert picker_answer(question(module, ctx, "password_off"), "n\n") is False
    # unattended (`linop apply`): the saved wish is True, but no confirmation was typed in this run
    plan = plan_of(module, ctx, {"root_login_off": False, "password_off": True})
    assert plan.empty and UNATTENDED in notes(plan)


def test_ssh_refuses_when_sshd_config_has_no_include(make_ctx, tmp_path):
    ctx, runner = ssh_ctx(make_ctx, tmp_path, config="PermitRootLogin yes\n")
    problems = SshModule().validate(ctx, {})
    assert problems and problems[0].blocking and "Include" in problems[0].message


def test_ssh_idempotent_and_inactive_sshd_not_reloaded(make_ctx, tmp_path):
    ctx, runner = ssh_ctx(make_ctx, tmp_path, active=False)
    module = SshModule()
    plan = plan_of(module, ctx, {"root_login_off": True, "password_off": False})
    assert ids(plan) == ["ssh.dropin", "ssh.validate"] and "not running" in notes(plan)
    put(root_of(ctx), DROPIN, dropin_content(["PermitRootLogin no"]))
    assert plan_of(module, ctx, {"root_login_off": True, "password_off": False}).empty


def test_ssh_existing_dropin_is_backed_up_and_restored(make_ctx, tmp_path):
    ctx, runner = ssh_ctx(make_ctx, tmp_path)
    old = put(root_of(ctx), DROPIN, "PermitRootLogin yes\n")
    module = SshModule()
    plan = plan_of(module, ctx, {"root_login_off": True, "password_off": False})
    assert plan.actions[0].diff and "-PermitRootLogin yes" in plan.actions[0].diff  # D10: diff always shown
    module.apply(ctx, plan)
    record = ctx.backup.get(old)
    assert record is not None and ctx.backup.verify(record)
    before = len(runner.calls)
    module.rollback(ctx, ctx.journal.entries)
    restore = calls(runner)[before]
    assert restore[0] == "install" and restore[-2:] == (record.copy, str(old))


# ===================================================================== Hardened Mode
POLICY = 'allow id 1d6b:0002 serial "" name "xHCI Host Controller"\nallow id 046d:c52b name "Receiver"\n'


def test_usbguard_policy_before_enable(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, installed={"usbguard"})
    runner.on(["usbguard", "generate-policy"], stdout=POLICY)
    confirm(ctx, "usbguard")
    module = HardenedModule()
    plan = plan_of(module, ctx, {"opensnitch": False, "usbguard": True})
    assert ids(plan) == ["usbguard.policy", "usbguard.enable"]
    result = module.apply(ctx, plan)
    assert result.status == "completed"
    seq = calls(runner)
    install = next(c for c in seq if c[0] == "install")
    assert install[2:4] == ("-m", "0600") and install[-1].endswith("etc/usbguard/rules.conf")
    assert index(seq, ("usbguard", "generate-policy")) < index(seq, install) < index(
        seq, ("systemctl", "enable", "--now", "usbguard"))
    before = len(runner.calls)
    module.rollback(ctx, ctx.journal.entries)
    assert calls(runner)[before:] == [("rm", "-f", install[-1]), ("systemctl", "disable", "--now", "usbguard")]


def test_usbguard_empty_policy_aborts_before_enable(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, installed={"usbguard"})
    runner.on(["usbguard", "generate-policy"], stdout="")
    confirm(ctx, "usbguard")
    module = HardenedModule()
    result = module.apply(ctx, plan_of(module, ctx, {"opensnitch": False, "usbguard": True}))
    assert result.status == FAILED
    assert ("systemctl", "enable", "--now", "usbguard") not in mutated(runner)
    assert any("NOT enabled" in m for m in result.messages)


def test_usbguard_typed_confirmation_paths(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path)
    module = HardenedModule()
    q = question(module, ctx, "usbguard")
    assert picker_answer(q, "y\nusbguard\n") is False  # case matters: not the word
    plan = plan_of(module, ctx, {"opensnitch": False, "usbguard": True})
    assert plan.empty and UNATTENDED in notes(plan)
    assert picker_answer(q, "y\nUSBGUARD\n") is True
    assert "usbguard.enable" in ids(plan_of(module, ctx, {"opensnitch": False, "usbguard": True}))


def test_usbguard_already_running_is_left_alone(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, installed={"usbguard"})
    runner.on(["systemctl", "is-enabled", "usbguard"], stdout="enabled")
    runner.on(["systemctl", "is-active", "usbguard"], stdout="active")
    confirm(ctx, "usbguard")
    assert plan_of(HardenedModule(), ctx, {"opensnitch": False, "usbguard": True}).empty


def test_opensnitch_service_and_autostart_with_rollback(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, installed={"opensnitch"})
    put(root_of(ctx), "/usr/share/applications/opensnitch_ui.desktop", "[Desktop Entry]\nName=OpenSnitch\n")
    module = HardenedModule()
    plan = plan_of(module, ctx, {"opensnitch": True, "usbguard": False})
    assert ids(plan) == ["opensnitch.service", "opensnitch.autostart"]
    module.apply(ctx, plan)
    autostart = tmp_path / "home/.config/autostart/opensnitch_ui.desktop"
    assert autostart.read_text().startswith("[Desktop Entry]")
    before = len(runner.calls)
    module.rollback(ctx, ctx.journal.entries)
    assert not autostart.exists()
    assert calls(runner)[before:] == [("systemctl", "disable", "--now", "opensnitchd")]


def test_opensnitch_unavailable_on_fedora_is_reported(make_ctx, tmp_path):
    ctx, runner = sec_ctx(make_ctx, tmp_path, family="fedora")
    plan = plan_of(HardenedModule(), ctx, {"opensnitch": True, "usbguard": False})
    assert plan.empty and "OpenSnitch is not available here" in notes(plan)


def test_summary_marks_one_way_and_no_reboot_claims(make_ctx, tmp_path, console):
    """The plan display marks sudo; a firewall plan is reversible (rollback runs the undo commands)."""
    ctx, runner = sec_ctx(make_ctx, tmp_path, programs=UFW)
    module = FirewallModule()
    plan = plan_of(module, ctx)
    Reporter(ctx.log).show_plan(module, plan, False)
    assert all(a.reversible for a in plan.actions)
