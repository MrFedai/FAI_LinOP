

import pytest

from fai_linop.debloat.protected import protected_set
from fai_linop.detect.distro import Distribution
from m9kit import m9_ctx


def test_bare_gnome_metapackage_is_protected_with_the_gnome_session():
    """v4.1.2 #10: the Arch ``gnome`` group / Debian ``gnome`` metapackage never enters a removal plan."""
    from fai_linop.debloat.protected import DESKTOP, ProtectedSet

    assert "gnome" in DESKTOP["gnome"]
    pset = ProtectedSet()
    pset.add(DESKTOP["gnome"], "active desktop (gnome)")
    assert pset.why("gnome") and pset.why("gnome-weather") is None


def test_gpu_driver_headers_and_ubuntu_desktop_always_protected():
    """Owner 2026-11-30: cleanup / debloat never remove the NVIDIA stack, kernel headers or the desktop metapackage,
    whatever session runs linop (SSH / TTY included)."""
    from fai_linop.debloat.protected import FAMILY, PREFIXES, ProtectedSet

    pset = ProtectedSet()
    for reason, names in FAMILY["debian"].items():
        pset.add(names, reason)
    for name in ("nvidia-driver-595-open", "libnvidia-gl-595", "linux-headers-7.0.0-44-generic",
                 "linux-modules-nvidia-595-open-generic-hwe-26.04", "ubuntu-drivers-common", "ubuntu-desktop",
                 "ubuntu-desktop-minimal", "task-gnome-desktop", "xserver-xorg-video-nvidia-595"):
        assert pset.why(name), name
    assert pset.why("gnome-weather") is None
    assert ("nvidia-", "GPU driver") in PREFIXES


# ------------------------------------------------------------------ v4.5.0 V11: metapackages on every desktop
FLAVOURS = {
    "arch": ("gnome", "plasma-meta", "kde-applications-meta", "xfce4"),
    "debian": ("gnome", "gnome-core", "kde-plasma-desktop", "kde-standard", "kde-full", "xfce4",
               "task-gnome-desktop", "task-kde-desktop"),
    "ubuntu": ("ubuntu-desktop", "ubuntu-desktop-minimal", "kubuntu-desktop", "xubuntu-desktop", "gnome",
               "kde-plasma-desktop", "xfce4"),
    "fedora": ("gnome", "plasma-meta", "xfce4"),
}


@pytest.mark.parametrize("desktop", ["gnome", "kde", "xfce", "hyprland", ""])
@pytest.mark.parametrize("family", sorted(FLAVOURS))
def test_metapackages_are_protected_whatever_the_desktop(make_ctx, tmp_path, family, desktop):
    ubuntu = family == "ubuntu"  # shares the Debian provider and package table (D4)
    ctx, _ = m9_ctx(make_ctx, tmp_path, family="debian" if ubuntu else family, desktop=desktop)
    if ubuntu:
        ctx.facts["system"].distribution = Distribution(id="ubuntu", family="debian")
    pset = protected_set(ctx)
    allowed, refused = pset.split(FLAVOURS[family])
    assert allowed == [] and set(refused) == set(FLAVOURS[family])


@pytest.mark.parametrize("desktop, kept", [("gnome", True), ("kde", False)])
def test_single_desktop_packages_stay_bound_to_the_active_desktop(make_ctx, tmp_path, desktop, kept):
    ctx, _ = m9_ctx(make_ctx, tmp_path, desktop=desktop)
    pset = protected_set(ctx)
    assert bool(pset.why("nautilus")) is kept
    assert bool(pset.why("dolphin")) is not kept
