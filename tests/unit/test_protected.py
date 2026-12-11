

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
