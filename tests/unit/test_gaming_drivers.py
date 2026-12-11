"""gaming.drivers (GAM-001, GAM-003…005, GAM-008, GAM-010): 4 distros × NVIDIA / AMD / Intel, hybrid, NVIDIA open vs
legacy by generation, no driver step without a yes given in this run, optional / external sources as separate
approved steps, modeset check + drop-in + initramfs per distro, report, no desktop dependency, dry run, idempotency.
FakeRunner + tmp_path only: no real package, GPU or file of the system is touched."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from fai_linop.core.state import COMPLETED
from fai_linop.detect.distro import Distribution
from fai_linop.gaming.base import ENABLED_REPOS, UNATTENDED, approve
from fai_linop.gaming.drivers import DriversModule
from fai_linop.gaming.modeset import DROPIN, DROPIN_CONTENT, check_modeset
from gamekit import (
    AMD,
    DEBIAN_SOURCES,
    INTEL,
    KEPLER,
    PASCAL,
    TURING,
    VENDOR_GPU,
    answers,
    game_ctx,
    ids,
    mutated,
    notes,
    put,
    root_of,
    tokens,
    yes,
)

UBUNTU_DRIVERS = {"ubuntu-drivers": "/usr/bin/ubuntu-drivers"}
SETUP = {
    "arch": ({}, ("multilib",)),
    "debian": ({"sources": DEBIAN_SOURCES}, ("debian-non-free",)),
    "ubuntu": ({"programs": UBUNTU_DRIVERS}, ()),
    "fedora": ({"version": "41"}, ("rpmfusion-nonfree",)),
}
EXPECTED = {
    ("arch", "nvidia"): {"nvidia-open", "nvidia-utils", "lib32-nvidia-utils", "nvidia-settings"},
    ("arch", "amd"): {"mesa", "lib32-mesa", "vulkan-radeon", "lib32-vulkan-radeon", "xf86-video-amdgpu"},
    ("arch", "intel"): {"mesa", "lib32-mesa", "vulkan-intel", "lib32-vulkan-intel"},
    ("debian", "nvidia"): {"nvidia-driver", "firmware-misc-nonfree", "linux-headers-amd64"},
    ("debian", "amd"): {"libgl1-mesa-dri", "mesa-vulkan-drivers", "xserver-xorg-video-amdgpu"},
    ("debian", "intel"): {"libgl1-mesa-dri", "mesa-vulkan-drivers"},
    ("ubuntu", "nvidia"): {"ubuntu-drivers-common", "ubuntu-drivers", "install"},
    ("ubuntu", "amd"): {"libgl1-mesa-dri", "mesa-vulkan-drivers", "xserver-xorg-video-amdgpu"},
    ("ubuntu", "intel"): {"libgl1-mesa-dri", "mesa-vulkan-drivers"},
    ("fedora", "nvidia"): {"akmod-nvidia", "xorg-x11-drv-nvidia-cuda"},
    ("fedora", "amd"): {"mesa-dri-drivers", "mesa-vulkan-drivers", "xorg-x11-drv-amdgpu"},
    ("fedora", "intel"): {"mesa-dri-drivers", "mesa-vulkan-drivers"},
}
ARCH_ONLY = {"nvidia-open", "nvidia-open-dkms", "nvidia-utils", "lib32-nvidia-utils", "lib32-mesa", "vulkan-radeon",
             "vulkan-intel", "nvidia-settings"}
PROPRIETARY = {"nvidia-driver", "akmod-nvidia", "nvidia-open", "nvidia-utils", "ubuntu-drivers"}


def module_and_ctx(make_ctx, tmp_path, distro="arch", **kw):
    ctx, runner = game_ctx(make_ctx, tmp_path, distro=distro, **kw)
    module = DriversModule()
    ctx.facts[module.id] = module.detect(ctx)
    return module, ctx, runner


def keys(module, ctx) -> list[str]:
    return [q.key for q in module.questions(ctx)]


# ----------------------------------------------------------------------------------------- matrix
@pytest.mark.parametrize("vendor", ["nvidia", "amd", "intel"])
@pytest.mark.parametrize("distro", ["arch", "debian", "ubuntu", "fedora"])
def test_distro_vendor_matrix(make_ctx, tmp_path, distro, vendor):
    kw, sources = SETUP[distro]
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, distro, gpus=(VENDOR_GPU[vendor],), **kw)
    asked = keys(module, ctx)
    assert asked[0] == vendor  # the driver step has its own yes
    needed = [s for s in sources if s in asked]
    yes(ctx, vendor, *needed)
    plan = module.plan(ctx, answers(vendor, *needed))
    got = tokens(plan)
    assert EXPECTED[(distro, vendor)] <= got, got
    if distro != "arch":
        assert not got & ARCH_ONLY  # never assume an Arch package name elsewhere (brief phase 8)
    if vendor != "nvidia":
        assert not got & PROPRIETARY  # AMD / Intel: nothing proprietary
    assert "will do: " in notes(plan) and "never done: bootloader" in notes(plan)
    package_ids = [a.id for a in plan.actions if a.kind == "package"]
    assert package_ids and all(i.startswith(f"{vendor}.") for i in package_ids)


def test_fedora_nvidia_enables_rpm_fusion_free_then_nonfree_before_the_driver(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, "fedora", version="41")
    assert keys(module, ctx)[:2] == ["nvidia", "rpmfusion-nonfree"]
    yes(ctx, "nvidia", "rpmfusion-nonfree")
    order = ids(module.plan(ctx, answers("nvidia", "rpmfusion-nonfree")))
    assert order.index("repo.rpmfusion-free") < order.index("repo.rpmfusion-nonfree") < order.index("nvidia.dnf.install")


def test_ubuntu_reads_the_recommendation_and_installs_it_with_ubuntu_drivers(make_ctx, tmp_path):
    module, ctx, runner = module_and_ctx(make_ctx, tmp_path, "ubuntu", programs=UBUNTU_DRIVERS)
    report = "\n".join(ctx.facts[module.id]["report"])
    assert "recommended: nvidia-driver-570-open" in report
    yes(ctx, "nvidia")
    plan = module.plan(ctx, answers("nvidia"))
    step = next(a for a in plan.actions if a.id == "nvidia.ubuntu-drivers")
    assert step.argv == ("ubuntu-drivers", "install") and step.sudo and step.needs_reboot and not step.reversible
    assert ("ubuntu-drivers", "devices") in [c.argv for c in runner.calls if not c.mutating]


def test_ubuntu_recommended_driver_already_installed_is_not_reinstalled(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, "ubuntu", programs=UBUNTU_DRIVERS,
                                    installed=("nvidia-driver-570-open",))
    assert "nvidia" not in keys(module, ctx)
    assert "nvidia-driver-570-open is installed" in notes(module.plan(ctx, {}))


# ----------------------------------------------------------------------------------------- hybrid
def test_hybrid_intel_nvidia_gets_one_step_and_one_yes_per_vendor(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, gpus=(INTEL, TURING))
    assert keys(module, ctx)[:3] == ["intel", "nvidia", "multilib"]
    report = "\n".join(ctx.facts[module.id]["report"])
    assert "Hybrid graphics (Intel + NVIDIA)" in report and "PRIME" in report
    yes(ctx, "intel", "nvidia", "multilib")
    plan = module.plan(ctx, answers("intel", "nvidia", "multilib"))
    order = ids(plan)
    assert order.count("repo.multilib") == 1 and order.count("repo.multilib-sync") == 1
    assert order.index("repo.multilib-sync") < order.index("intel.pacman.install") < order.index("nvidia.pacman.install")
    assert {"vulkan-intel", "nvidia-open"} <= tokens(plan)


def test_hybrid_only_the_approved_vendor_is_planned(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, gpus=(INTEL, TURING), multilib=True)
    yes(ctx, "intel")
    approve(ctx, "nvidia", False)
    plan = module.plan(ctx, answers("intel", nvidia=False))
    assert "nvidia-open" not in tokens(plan) and "vulkan-intel" in tokens(plan)
    assert "will not do: NVIDIA driver nvidia-open (open kernel modules, Turing and newer): not approved" in notes(plan)


# ----------------------------------------------------------------------------------------- NVIDIA generations
def test_turing_on_a_non_stock_kernel_uses_dkms(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, kernel="6.6.63-1-lts", multilib=True)
    yes(ctx, "nvidia")
    plan = module.plan(ctx, answers("nvidia"))
    assert "nvidia-open-dkms" in tokens(plan) and "nvidia-open" not in tokens(plan)
    assert "headers package of your kernel" in notes(plan)
    assert all(a.needs_reboot for a in plan.actions if a.kind == "package")


def test_pascal_uses_the_aur_legacy_branch_only_with_the_aur_yes(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, gpus=(PASCAL,), multilib=True)
    assert keys(module, ctx)[:2] == ["nvidia", "aur"]  # the AUR is asked even though it is a separate source
    yes(ctx, "nvidia")
    refused = module.plan(ctx, answers("nvidia"))
    assert refused.empty and "Arch User Repository" in notes(refused) and "not approved" in notes(refused)
    yes(ctx, "aur")
    plan = module.plan(ctx, answers("nvidia", "aur"))
    assert {"nvidia-580xx-dkms", "nvidia-580xx-utils", "lib32-nvidia-580xx-utils"} <= tokens(plan)
    assert "nvidia-open" not in tokens(plan)
    aur_steps = [a for a in plan.actions if ".aur." in a.id or a.id.startswith("aur.")]
    assert aur_steps and all(a.review is not None for a in aur_steps)  # K-201: PKGBUILD review asked by the flow


@pytest.mark.parametrize("distro", ["arch", "debian", "fedora"])
def test_kepler_gets_no_proprietary_driver(make_ctx, tmp_path, distro):
    kw, _ = SETUP[distro]
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, distro, gpus=(KEPLER,), **kw)
    assert "nvidia" not in keys(module, ctx)
    plan = module.plan(ctx, {})
    assert plan.empty and "Kepler or older" in notes(plan) and "nouveau" in notes(plan)


def test_nvidia_already_in_use_keeps_its_module_and_only_adds_32_bit_userspace(make_ctx, tmp_path):
    gpu = replace(TURING, driver="nvidia")
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, gpus=(gpu,), nvidia_module="open", nvidia_driver="570.86",
                                    installed=("nvidia-utils",), multilib=True)
    report = "\n".join(ctx.facts[module.id]["report"])
    assert "NVIDIA kernel module loaded: open 570.86" in report
    yes(ctx, "nvidia")
    plan = module.plan(ctx, answers("nvidia"))
    assert "lib32-nvidia-utils" in tokens(plan) and "nvidia-open" not in tokens(plan)
    assert "kernel module is left as it is" in notes(plan)


@pytest.mark.parametrize("distro", ["debian", "fedora"])
def test_nvidia_in_use_elsewhere_plans_nothing(make_ctx, tmp_path, distro):
    kw, _ = SETUP[distro]
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, distro, gpus=(replace(TURING, driver="nvidia"),),
                                    nvidia_module="proprietary", nvidia_driver="550.1", **kw)
    assert "nvidia" not in keys(module, ctx)
    assert "already in use" in notes(module.plan(ctx, {}))


# ----------------------------------------------------------------------------------------- approval
def test_no_driver_step_without_a_yes_given_in_this_run(make_ctx, tmp_path):
    """Non-interactive: the saved wish is not an approval — the step is skipped with the reason."""
    profile = '["gaming.drivers"]\nnvidia = true\nmultilib = true\nmodeset = true\n'
    module, ctx, runner = module_and_ctx(make_ctx, tmp_path, profile=profile)
    saved = module.default_answers(ctx)
    assert saved["nvidia"] is True
    plan = module.plan(ctx, saved)
    assert plan.empty and UNATTENDED in notes(plan)
    assert not mutated(runner) and not mutated(runner, executed=False)


def test_explicit_no_is_reported(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, gpus=(AMD,))
    approve(ctx, "amd", False)
    plan = module.plan(ctx, {"amd": False})
    assert plan.empty and "not approved (answered no)" in notes(plan)


def test_approval_question_records_the_yes_for_this_run_only(make_ctx, tmp_path):
    from gamekit import drive

    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, gpus=(AMD,))
    question = module.questions(ctx)[0]
    assert question.key == "amd" and question.default is False
    assert drive(question.picker, "y\n", False) is True
    plan = module.plan(ctx, {"amd": True})
    assert "vulkan-radeon" in tokens(plan)


def test_arch_multilib_is_a_separate_step(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path)
    assert keys(module, ctx)[:2] == ["nvidia", "multilib"]
    yes(ctx, "nvidia")
    approve(ctx, "multilib", False)
    plan = module.plan(ctx, answers("nvidia", multilib=False))
    assert "lib32-nvidia-utils" not in tokens(plan) and "nvidia-open" in tokens(plan)
    assert not [i for i in ids(plan) if i.startswith("repo.")]
    assert "lib32-nvidia-utils (multilib)" in notes(plan)
    yes(ctx, "multilib")
    plan = module.plan(ctx, answers("nvidia", "multilib"))
    multilib = next(a for a in plan.actions if a.id == "repo.multilib")
    assert multilib.diff and "+[multilib]" in multilib.diff and "lib32-nvidia-utils" in tokens(plan)


def test_fedora_rpm_fusion_is_a_separate_step(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, "fedora", version="41")
    yes(ctx, "nvidia")
    plan = module.plan(ctx, answers("nvidia"))
    assert "akmod-nvidia" not in tokens(plan) and not [i for i in ids(plan) if i.startswith("repo.")]
    assert "akmod-nvidia (rpmfusion-nonfree)" in notes(plan)


def test_debian_non_free_is_a_separate_step(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, "debian", sources=DEBIAN_SOURCES)
    assert keys(module, ctx)[:2] == ["nvidia", "debian-non-free"]
    yes(ctx, "nvidia")
    approve(ctx, "debian-non-free", False)
    plan = module.plan(ctx, answers("nvidia", **{"debian-non-free": False}))
    assert plan.empty and "Debian 'non-free' component not approved" in notes(plan)


def test_debian_without_contrib_non_free_reports_the_manual_step(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, "debian",
                                    sources="deb http://deb.debian.org/debian trixie main\n")
    assert "nvidia" not in keys(module, ctx) and "debian-non-free" not in keys(module, ctx)
    text = notes(module.plan(ctx, {}))
    assert "contrib and non-free" in text and "does not edit apt sources" in text


# ----------------------------------------------------------------------------------------- modeset
@pytest.mark.parametrize(("files", "state"), [
    ({"/sys/module/nvidia_drm/parameters/modeset": "Y\n"}, "enabled"),
    ({"/sys/module/nvidia_drm/parameters/modeset": "N\n"}, "missing"),
    ({"/sys/module/nvidia_drm/parameters/modeset": "N\n", "/proc/cmdline": "root=/dev/sda2 nvidia_drm.modeset=1\n"},
     "configured"),
    ({"/etc/modprobe.d/nvidia.conf": "options nvidia-drm modeset=1 fbdev=1\n"}, "configured"),
    ({"/usr/lib/modprobe.d/nvidia-kms.conf": "options nvidia_drm modeset=0\n"}, "missing"),
    ({}, "unknown"),
    # 560+: the parameter file is root-only, the driver defaults to modeset=1 -> nothing to change (owner 2026-11-30)
    ({"/sys/module/nvidia/version": "595.99.02\n"}, "default"),
    ({"/sys/module/nvidia/version": "550.120\n"}, "unknown"),
    ({"/sys/module/nvidia/version": "595.99.02\n", "/etc/modprobe.d/x.conf": "options nvidia_drm modeset=0\n"},
     "missing"),
])
def test_modeset_check_is_read_only(tmp_path, files, state):
    for rel, text in files.items():
        put(tmp_path, rel, text)
    assert check_modeset(tmp_path).state == state


@pytest.mark.parametrize(("distro", "tool", "argv"), [
    ("arch", "mkinitcpio", ("mkinitcpio", "-P")),
    ("debian", "update-initramfs", ("update-initramfs", "-u", "-k", "all")),
    ("ubuntu", "update-initramfs", ("update-initramfs", "-u", "-k", "all")),
    ("fedora", "dracut", ("dracut", "--force", "--regenerate-all")),
])
def test_modeset_drop_in_and_initramfs_command_per_distro(make_ctx, tmp_path, distro, tool, argv):
    kw, sources = SETUP[distro]
    kw = dict(kw)
    kw["programs"] = {**kw.get("programs", {}), tool: f"/usr/bin/{tool}"}
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, distro, **kw)
    put(root_of(ctx), "/sys/module/nvidia_drm/parameters/modeset", "N\n")
    ctx.facts[module.id] = module.detect(ctx)
    assert "modeset" in keys(module, ctx)
    yes(ctx, "nvidia", "modeset", *sources)
    plan = module.plan(ctx, answers("nvidia", "modeset", *sources))
    dropin = next(a for a in plan.actions if a.id == "modeset.dropin")
    rebuild = next(a for a in plan.actions if a.id == "modeset.initramfs")
    assert dropin.path == str(root_of(ctx) / DROPIN.lstrip("/")) and dropin.content == DROPIN_CONTENT
    assert "+options nvidia_drm modeset=1" in dropin.diff
    assert rebuild.argv == argv and rebuild.sudo and rebuild.needs_reboot and rebuild.undo == (argv,)
    assert ids(plan).index("modeset.dropin") < ids(plan).index("modeset.initramfs")


def test_modeset_without_a_known_initramfs_tool_gives_a_manual_note(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, multilib=True)
    put(root_of(ctx), "/sys/module/nvidia_drm/parameters/modeset", "N\n")
    yes(ctx, "nvidia", "modeset")
    plan = module.plan(ctx, answers("nvidia", "modeset"))
    assert not [i for i in ids(plan) if i.startswith("modeset.")]
    assert "no known initramfs tool" in notes(plan) and "bootloader" in notes(plan)


def test_modeset_enabled_or_irrelevant_plans_nothing(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, multilib=True, programs={"mkinitcpio": "/usr/bin/mkinitcpio"})
    approve(ctx, "nvidia", False)
    yes(ctx, "modeset")
    plan = module.plan(ctx, answers("modeset", nvidia=False))  # unknown state, NVIDIA driver neither used nor planned
    assert "modeset.dropin" not in ids(plan) and "only relevant once the NVIDIA driver is in use" in notes(plan)
    put(root_of(ctx), "/sys/module/nvidia_drm/parameters/modeset", "Y\n")
    ctx.facts[module.id] = module.detect(ctx)
    assert "modeset" not in keys(module, ctx)
    assert "nvidia_drm.modeset: enabled, nothing to change" in notes(module.plan(ctx, {}))


def test_modeset_apply_and_rollback_remove_the_drop_in_and_rebuild(make_ctx, tmp_path):
    module, ctx, runner = module_and_ctx(make_ctx, tmp_path, multilib=True, programs={"mkinitcpio": "/usr/bin/mkinitcpio"},
                                         installed=("nvidia-open", "nvidia-utils", "lib32-nvidia-utils",
                                                    "nvidia-settings"))
    put(root_of(ctx), "/sys/module/nvidia_drm/parameters/modeset", "N\n")
    ctx.facts[module.id] = module.detect(ctx)
    yes(ctx, "nvidia", "modeset")
    plan = module.plan(ctx, answers("nvidia", "modeset"))
    assert ids(plan) == ["modeset.dropin", "modeset.initramfs"]  # packages already installed (idempotent)
    result = module.apply(ctx, plan)
    assert result.status == COMPLETED and result.needs_reboot
    target = str(root_of(ctx) / DROPIN.lstrip("/"))
    done = mutated(runner)
    assert done[-1] == ("mkinitcpio", "-P") and done[-2][:4] == ("install", "-D", "-m", "0644")
    assert done[-2][-1] == target
    before = len(done)
    back = module.rollback(ctx, ctx.journal.entries)
    assert back.status == COMPLETED
    undo = mutated(runner)[before:]
    assert undo == [("rm", "-f", target), ("mkinitcpio", "-P")]


# ----------------------------------------------------------------------------------------- report
def test_compatibility_report_before_install(make_ctx, tmp_path):
    ctx, _ = game_ctx(make_ctx, tmp_path)
    put(root_of(ctx), "/usr/share/vulkan/icd.d/nvidia_icd.json", "{}")
    put(root_of(ctx), "/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c",
        b"\x06\x00\x00\x00\x01")
    module = DriversModule()
    facts = module.detect(ctx)
    text = "\n".join(facts["report"])
    assert "GPU: NVIDIA GeForce RTX 3070 (nouveau) — recommended: nvidia-open (open kernel modules)" in text
    assert "[multilib] not enabled — enabled only with your yes" in text
    assert "Arch [multilib] repository" in text and "added only with your yes" in text
    assert "Vulkan drivers (ICD): nvidia_icd.json" in text
    assert "Secure Boot: enabled" in text and "MOK" in text
    assert "nvidia_drm.modeset: unknown" in text
    assert "Session: none (tty) — gaming setup does not depend on a desktop (D12)" in text
    assert facts["secure_boot"] == "enabled"
    yes(ctx, "nvidia", "multilib")
    assert "Secure Boot is enabled: sign the NVIDIA module" in notes(module.plan(ctx, answers("nvidia", "multilib")))
    nvidia_q = next(q for q in module.questions(ctx) if q.key == "nvidia")  # owner 2026-11-30: warn before the yes
    assert "Secure Boot is ON" in nvidia_q.detail and "Enroll MOK" in nvidia_q.detail
    assert nvidia_q.prompt == "Install the NVIDIA graphics driver?"


def test_report_on_fedora_names_rpm_fusion_and_32_bit(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, "fedora", version="41", gpus=(AMD, TURING))
    text = "\n".join(ctx.facts[module.id]["report"])
    assert "External / optional source needed: RPM Fusion nonfree" in text
    assert ".i686" in text and "Vulkan drivers (ICD): none found" in text and "Secure Boot: not in use" in text


def test_no_gpu_means_no_driver_step(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, gpus=())
    assert keys(module, ctx) == []
    plan = module.plan(ctx, {})
    assert plan.empty and "no NVIDIA / AMD / Intel GPU detected" in notes(plan)
    assert "GPU: none detected" in "\n".join(ctx.facts[module.id]["report"])


def test_gpus_are_read_from_sys_when_the_run_has_no_detection(make_ctx, tmp_path):
    ctx, _ = game_ctx(make_ctx, tmp_path)
    ctx.facts["system"] = SimpleNamespace(distribution=Distribution(id="arch", family="arch"))
    dev = "/sys/bus/pci/devices/0000:03:00.0"
    for name, value in (("class", "0x030000"), ("vendor", "0x1002"), ("device", "0x73bf")):
        put(root_of(ctx), f"{dev}/{name}", value + "\n")
    module = DriversModule()
    facts = module.detect(ctx)
    assert any("Mesa + RADV" in line for line in facts["report"])
    assert "Session: not detected" in "\n".join(facts["report"])
    assert keys(module, ctx)[0] == "amd"


# ----------------------------------------------------------------------------------------- D12, dry run, idempotency
def test_gaming_never_imports_a_desktop_or_display_module():
    package = Path(__file__).resolve().parents[2] / "fai_linop" / "gaming"
    for path in sorted(package.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("fai_linop.desktop", "fai_linop.display")), path.name


def test_dry_run_changes_nothing(make_ctx, tmp_path):
    module, ctx, runner = module_and_ctx(make_ctx, tmp_path, dry_run=True, programs={"mkinitcpio": "/usr/bin/mkinitcpio"})
    put(root_of(ctx), "/sys/module/nvidia_drm/parameters/modeset", "N\n")
    ctx.facts[module.id] = module.detect(ctx)
    yes(ctx, "nvidia", "multilib", "modeset")
    plan = module.plan(ctx, answers("nvidia", "multilib", "modeset"))
    conf = ctx.facts["package_manager"].repos.pacman_conf
    before = conf.read_text()
    result = module.apply(ctx, plan)
    assert result.status == COMPLETED
    assert mutated(runner) == [] and mutated(runner, executed=False)
    assert conf.read_text() == before and not (root_of(ctx) / DROPIN.lstrip("/")).exists()
    assert not ctx.facts.get(ENABLED_REPOS)


def test_dry_run_through_the_flow_is_completed_not_partial(make_ctx, tmp_path):
    """v4.0.1 1.3: verify() queries packages a dry run never installed; the flow does not verify a dry run."""
    from fai_linop.core.flow import StagedFlow

    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, dry_run=True)
    yes(ctx, "nvidia", "multilib")
    plan = module.plan(ctx, answers("nvidia", "multilib"))
    assert [c for c in module.verify(ctx, plan) if not c.ok]  # the unguarded check would fail here
    result = StagedFlow(ctx, None, None)._apply(module, plan)  # type: ignore[arg-type]
    assert result.status == COMPLETED and not any("verify failed" in m for m in result.messages)


def test_idempotent_re_run_plans_nothing(make_ctx, tmp_path):
    names = ("nvidia-open", "nvidia-utils", "lib32-nvidia-utils", "nvidia-settings")
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path, installed=names, multilib=True)
    put(root_of(ctx), "/sys/module/nvidia_drm/parameters/modeset", "Y\n")
    ctx.facts[module.id] = module.detect(ctx)
    assert keys(module, ctx) == ["nvidia"]
    yes(ctx, "nvidia")
    plan = module.plan(ctx, answers("nvidia"))
    assert plan.empty and "already installed" in notes(plan) and "will do: nothing" in notes(plan)


def test_multilib_enabled_by_one_gaming_module_is_not_planned_again(make_ctx, tmp_path):
    module, ctx, _ = module_and_ctx(make_ctx, tmp_path)
    ctx.facts[ENABLED_REPOS] = {"multilib"}
    yes(ctx, "nvidia", "multilib")
    plan = module.plan(ctx, answers("nvidia", "multilib"))
    assert not [i for i in ids(plan) if i.startswith("repo.")] and "lib32-nvidia-utils" in tokens(plan)
