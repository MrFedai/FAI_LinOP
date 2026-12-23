"""V470 2 (owner 2026-12-23): graphics drivers are passive — nothing in the flow installs, asks about or switches one.

V28: a driver name in the owner's own lists (``packages.extra``, ``packages.custom_file``) is reported, never queued.
V29: graphics firmware that failed to load is reported, never installed; Wi-Fi / Bluetooth / audio rules stay.
Scan: every module of the flow, four distributions, an NVIDIA and a hybrid machine. FakeRunner + tmp_path only.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from fai_linop.apps.catalog import AppCatalog, parse_custom_list
from fai_linop.apps.install import AppsModule
from fai_linop.cli import main
from fai_linop.core.registry import default_registry
from fai_linop.debloat.protected import LOGIN_SHELL, PROCESSES
from fai_linop.debloat.protected import ROOT as DEBLOAT_ROOT
from fai_linop.detect.session import Session
from fai_linop.optimize.base import ROOT as OPTIMIZE_ROOT
from fai_linop.package.drivers import NOT_INSTALLED, DriverTable, MissingDriversModule, graphics_driver
from fai_linop.package.drivers import ROOT as DRIVERS_ROOT
from fai_linop.package.mapping import Catalog
from gamekit import AMD, INTEL, TURING, game_ctx, notes, offered, root_of, tokens
from helpers import output
from sysroot import SysRoot
from test_apps_module import profile
from test_missing_drivers import FIRMWARE_OK, INTEL_BT, LOG_BT_FAIL, LOG_OK, LSPCI, context, make_root, mutating
from test_package_manager import fake as package_fake

DISTROS = ["arch", "debian", "ubuntu", "fedora"]
MACHINES = {"nvidia": (TURING,), "hybrid-amd": (AMD, TURING), "hybrid-intel": (INTEL, TURING)}
GPU_LOG = LOG_OK + "".join(
    f"{driver} 0000:01:00.0: Direct firmware load for {path} failed with error -2\n"
    for driver, path in (("i915", "i915/adlp_dmc.bin"), ("amdgpu", "amdgpu/navi21_sos.bin"),
                         ("radeon", "radeon/tahiti_mc.bin"), ("nouveau", "nvidia/ad107/gsp/booter_load-535.113.01.bin")))
DRIVER_COMMANDS = re.compile(r"^(ubuntu-drivers|prime-select|nvidia-[a-z-]+|akmods|dkms|mokutil)$")
CATALOG = Catalog.load()
OWN_LIST = ["nvidia-open", "mesa", "xf86-video-amdgpu", "nvidia-driver-570", "ripgrep"]


def driver_tokens(plan) -> set[str]:
    """argv items that name a graphics driver or a driver tool (paths by their last part)."""
    catalog = CATALOG
    return {t for t in tokens(plan)
            if DRIVER_COMMANDS.match(t.rsplit("/", 1)[-1]) or graphics_driver(t, catalog)}


# ------------------------------------------------------------------ V28: what counts as a graphics driver
def test_graphics_driver_covers_the_gpu_group_its_native_names_and_the_protected_prefixes():
    catalog = Catalog.load()
    assert all(graphics_driver(pid, catalog) for pid in catalog.group("gpu"))
    for name in ("nvidia", "nvidia-driver-570", "nvidia-driver-570:amd64", "libnvidia-gl-570", "kmod-nvidia-open",
                 "xserver-xorg-video-nvidia-570", "libgl1-mesa-dri", "mesa-vulkan-drivers", "nvidia-580xx-dkms"):
        assert graphics_driver(name, catalog), name
    for name in ("firefox", "git", "vlc", "linux-firmware", "firmware-iwlwifi", "nvtop", "grub"):
        assert not graphics_driver(name, catalog), name


def test_no_app_of_the_catalog_is_or_pulls_a_graphics_driver():
    catalog = AppCatalog.load()
    assert not [(a.id, p) for a in catalog.apps.values() for p in a.packages if graphics_driver(p, catalog.packages)]


@pytest.mark.parametrize("distro", DISTROS)
def test_driver_names_in_the_own_lists_are_reported_and_never_queued(make_ctx, tmp_path, distro):
    custom = tmp_path / "pacs.txt"
    custom.write_text("\n".join(OWN_LIST) + "\n", encoding="utf-8")
    text = profile(["base"], extra=["nvidia-open", "nvidia-utils", "firefox"], custom=str(custom),
                   approved=["aur", "flathub", "multilib", "debian-non-free", "rpmfusion-nonfree"])
    ctx, runner = game_ctx(make_ctx, tmp_path / "m", distro=distro, profile=text)
    module = AppsModule()
    plan = module.plan(ctx, module.default_answers(ctx))
    assert driver_tokens(plan) == set()
    assert any("firefox" in t for t in tokens(plan))  # the other names are installed as before
    for name in ("nvidia-open", "nvidia-utils", "mesa", "xf86-video-amdgpu", "nvidia-driver-570"):
        assert plan.notes.count(f"{name}: {NOT_INSTALLED}") == 1, name
    assert "nvidia-driver-570 not in data/packages.toml" not in notes(plan)  # one line per name, no second story
    assert not [a for a in plan.actions if "non-free" in a.id or "nonfree" in a.id]  # no repository for a driver
    assert ctx.profile.dumps() == text  # the owner's line stays
    assert runner.executed_mutating == []


@pytest.mark.parametrize(("command", "everything_installed"), [
    (("plan",), True), (("plan",), False), (("apply", "--yes"), True)])
def test_the_line_is_on_the_screen_even_when_there_is_nothing_else_to_do(tmp_path, console, paths, command,
                                                                        everything_installed):
    text = profile(["base"], extra=["nvidia-open"], enabled=True)
    paths.default_profile.parent.mkdir(parents=True, exist_ok=True)
    paths.default_profile.write_text(text, encoding="utf-8")
    names = offered("ubuntu")
    runner = package_fake("debian", installed=names if everything_installed else (), offered=names,
                          programs={"sudo": "/usr/bin/sudo", "apt-get": "/usr/bin/apt-get"})
    root = SysRoot(tmp_path / "root").os_release("ubuntu-26.04").basics().path
    assert main(list(command), console=console, runner=runner, system="Linux", euid=1000, root=root, env={}) == 0
    screen = output(console)
    assert screen.count("nvidia-open: graphics drivers are not installed") == 1
    assert ("Nothing to do." in screen or "No changes planned." in screen) is everything_installed
    assert paths.default_profile.read_text(encoding="utf-8") == text


def test_a_custom_list_of_drivers_only_is_not_called_empty(tmp_path):
    out = parse_custom_list("nvidia-open\nnvidia-open\n", Catalog.load())
    assert (out.ids, out.names, out.drivers, out.notes) == ([], [], ["nvidia-open"], [])


# ------------------------------------------------------------------ V29: graphics firmware is reported only
@pytest.mark.parametrize("distro", DISTROS)
def test_graphics_firmware_failures_are_reported_and_nothing_is_offered(make_ctx, tmp_path, distro):
    ctx = context(make_ctx, tmp_path, distro, log=GPU_LOG)
    module = MissingDriversModule()
    reason = module.skip_reason(ctx)
    assert reason.startswith("nothing to install — ") and reason.count("reported, not installed") == 4
    plan = module.plan(ctx, {})
    assert plan.empty and len([n for n in plan.notes if n.endswith("reported, not installed)")]) == 4
    assert module.detect(ctx)["install"] == {} and mutating(ctx) == []


@pytest.mark.parametrize("distro", DISTROS)
def test_the_bluetooth_rule_still_installs_next_to_a_graphics_failure(make_ctx, tmp_path, distro):
    root = make_root(tmp_path, firmware=FIRMWARE_OK[:1])
    log = GPU_LOG + LOG_BT_FAIL.removeprefix(LOG_OK)
    ctx = context(make_ctx, tmp_path, distro, log=log, root=root)
    plan = MissingDriversModule().plan(ctx, {})
    [action] = plan.actions
    assert action.argv[-1] == INTEL_BT[distro] and INTEL_BT[distro] in action.details[0]
    assert "graphics" not in " ".join(action.details) and "GPU" not in " ".join(action.details)
    assert len([n for n in plan.notes if n.endswith("reported, not installed)")]) == 4


def test_only_the_graphics_rules_are_report_only():
    assert {r.id for r in DriverTable.load().rules if r.report_only} == {
        "intel-graphics", "amdgpu", "radeon", "nvidia-firmware"}


# ------------------------------------------------------------------ scan of the whole flow
def machine_ctx(make_ctx, tmp_path, distro, gpus, desktop):
    text = profile(["base", "recommended"], extra=OWN_LIST[:3], approved=["aur", "flathub", "multilib"])
    tools = {t: f"/usr/bin/{t}" for t in ("lspci", "lsusb", "journalctl", "ubuntu-drivers", "prime-select", "nvidia-smi",
                                           "gsettings", "dconf", "kwriteconfig6", "kreadconfig6", "xfconf-query",
                                           "systemctl", "timeshift")}
    ctx, runner = game_ctx(make_ctx, tmp_path, distro=distro, gpus=gpus, profile=text, programs=tools,
                           installed={"gnome-maps", "timeshift"}, nvidia_module="nvidia", nvidia_driver="570.86",
                           session=Session(desktop=desktop, session_type="wayland", display_server="wayland", dbus=True))
    ctx.facts["system"].hardware = SimpleNamespace(kernel="6.12.1", root_rotational=False)
    root = str(root_of(ctx))
    ctx.facts.update({DEBLOAT_ROOT: root, OPTIMIZE_ROOT: root, DRIVERS_ROOT: root, PROCESSES: [],
                      LOGIN_SHELL: "/bin/bash"})
    runner.on(["lspci", "-k", "-nn", "-D"], stdout=LSPCI)
    runner.on(["journalctl"], prefix=True, stdout=GPU_LOG)
    return ctx, runner


@pytest.mark.parametrize("machine", MACHINES)
@pytest.mark.parametrize("distro", DISTROS)
def test_no_module_of_the_flow_plans_a_graphics_driver(make_ctx, tmp_path, distro, machine):
    """D38: neither a package nor a tool of the driver stack in any plan; no question about graphics drivers."""
    planned, bad, asked = set(), {}, {}
    for desktop in ("gnome", "kde", "xfce"):
        ctx, runner = machine_ctx(make_ctx, tmp_path / desktop, distro, MACHINES[machine], desktop)
        for module in default_registry().modules():
            answers = module.default_answers(ctx)
            if module.skip_reason(ctx) or [p for p in module.validate(ctx, answers) if p.blocking]:
                continue
            asked.update({q.key: q.prompt for q in module.questions(ctx)
                          if re.search(r"nvidia|graphics|gpu", f"{q.key} {q.prompt}", re.I)})
            plan = module.plan(ctx, answers)
            planned.add(module.id)
            if found := driver_tokens(plan):
                bad[module.id] = found
        assert runner.executed_mutating == []
    assert bad == {} and asked == {}
    left = {m.id for m in default_registry().modules()} - planned
    # hardware.drivers offers nothing on this machine, desktop.generic serves unknown desktops, BlackArch is Arch only
    assert left <= {"hardware.drivers", "desktop.generic", "security.blackarch"}, left
