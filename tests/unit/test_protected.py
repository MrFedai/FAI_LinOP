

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
