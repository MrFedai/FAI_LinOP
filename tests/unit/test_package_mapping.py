"""Mapping table (SYS-039, SYS-040, D28; M3 gate item 2): complete, explicit, never guessed."""

from __future__ import annotations

import tomllib

import pytest

from fai_linop.package.mapping import (
    D28_REMOVED,
    DISTROS,
    PACKAGES_TOML,
    Catalog,
    Package,
    column_for,
)

# D28 (docs/PACKAGE_REVIEW.md in v3.1.0, CLAUDE.md D28): logical names per group, as the owner approved them
D28 = {
    "base": "git curl wget unzip zip man-db man-pages ntfs-3g dosfstools",
    # D37 (owner 2026-11-29): a preset holds the recommended apps only; the rest stay in the catalog, unticked
    "essentials": "google-chrome telegram-desktop localsend libreoffice-fresh obsidian code neovim btop fastfetch",
    "media": "vlc obs-studio",
    "cyber": "nmap wireshark-qt sqlmap gobuster hydra hashcat",
    "remote": "rustdesk",
    "privacy": "proton-vpn-gtk-app",
    "power": "virt-manager qemu-desktop ollama",
    "recovery": "timeshift",
    "optimization": "ananicy-cpp",
}
# registry rows whose dependencies say "mapping: M3" name these packages (features.toml)
REGISTRY_NAMES = (
    "bc git base-devel reflector "  # SYS-044
    "terminator kitty alacritty gnome-terminal "  # TRM-007
    "font-jetbrains-nerd "  # TRM-020
    "arch-audit clamav rkhunter lynis firejail nethogs "  # SEC-001
    "steam gamemode lib32-gamemode "  # GAM-002
    "nvidia-utils lib32-nvidia-utils nvidia-settings "  # GAM-003
    "mesa lib32-mesa xf86-video-amdgpu vulkan-radeon vulkan-intel "  # GAM-004 / GAM-005
    "lutris heroic mangohud wine "  # GAM-009
    "gnome-tour gnome-weather gnome-maps gnome-contacts gnome-music epiphany "  # DBL-001
    "timeshift ananicy-cpp"  # REC-014, OPT-005
).split()


@pytest.fixture(scope="module")
def catalog():
    return Catalog.load()


def test_table_is_valid_toml_with_meta():
    data = tomllib.loads(PACKAGES_TOML.read_text(encoding="utf-8"))
    assert data["meta"]["distros"] == list(DISTROS)
    assert len(data["pkg"]) >= 133  # v3.1.0 had 133 entries; nothing dropped silently


def test_every_package_maps_all_four_distros_explicitly(catalog):
    assert catalog.problems() == []
    for pkg in catalog.packages.values():
        for distro in DISTROS:
            assert pkg.entry(distro) is not None, f"{pkg.id}: {distro}"
            r = catalog.resolve(pkg.id, distro)
            assert r.method in ("repo", "aur", "flatpak", "ppa", "copr", "unavailable"), (pkg.id, distro, r)
            if r.method == "unavailable":
                assert r.reason, f"{pkg.id}.{distro}: unavailable needs a reason"
            else:
                assert r.name, f"{pkg.id}.{distro}: empty name"


def test_d28_groups_exact(catalog):
    for group, names in D28.items():
        members = catalog.group(group)
        if group not in ("recovery", "optimization"):  # module-owned sets hold more than the D28 move
            assert len(members) == len(names.split()), group
        for name in names.split():  # D28 names are logical ids or the v2.5 name (libreoffice-fresh …)
            pkg = catalog.by_v25(name)
            assert pkg is not None and pkg.id in members, (group, name)
    assert sum(len(v.split()) for k, v in D28.items() if k not in ("recovery", "optimization")) == 31


def test_d28_removed_are_absent(catalog):
    for name in D28_REMOVED:
        assert name not in catalog and catalog.by_v25(name) is None


def test_registry_mapping_names_present(catalog):
    missing = [n for n in REGISTRY_NAMES if n not in catalog]
    assert missing == []


def test_aur_only_on_arch_ppa_only_ubuntu_copr_only_fedora(catalog):
    for pkg in catalog.packages.values():
        for distro in DISTROS:
            r = catalog.resolve(pkg.id, distro)
            if r.method == "aur":
                assert distro == "arch"
            if r.method == "ppa":
                assert distro == "ubuntu"
            if r.method == "copr":
                assert distro == "fedora"
            if r.repo == "multilib":
                assert distro == "arch"


def test_flatpak_ids_look_like_reverse_dns(catalog):
    for pkg in catalog.packages.values():
        ids = [pkg.flatpak] if pkg.flatpak else []
        ids += [catalog.resolve(pkg.id, d).name for d in DISTROS if catalog.resolve(pkg.id, d).method == "flatpak"]
        for app_id in ids:
            assert app_id.count(".") >= 2 and " " not in app_id, (pkg.id, app_id)


def test_unknown_id_is_reported_never_guessed(catalog):
    r = catalog.resolve("definitely-not-a-package", "arch")
    assert r.method == "unknown" and not r.installable and "never guessed" in r.reason
    with pytest.raises(ValueError):
        catalog.resolve("zsh", "gentoo")


def test_resolution_details(catalog):
    assert catalog.resolve("google-chrome", "arch").repo == "aur"
    assert catalog.resolve("google-chrome", "fedora").label == "Flatpak"
    steam = catalog.resolve("steam", "arch")
    assert (steam.method, steam.repo) == ("repo", "multilib")
    starship = catalog.resolve("starship", "fedora")
    assert (starship.method, starship.repo, starship.name, starship.label) == ("copr", "copr:atim/starship",
                                                                                "starship", "COPR atim/starship")
    tor = catalog.resolve("torbrowser-launcher", "debian")
    assert tor.repo == "debian-contrib"
    assert catalog.resolve("base-devel", "fedora").name == "@development-tools"
    assert catalog.resolve("metasploit", "debian").method == "unavailable"


def test_since_uses_older_entry_for_older_releases(catalog):
    assert catalog.resolve("fastfetch", "ubuntu", "26.04").method == "repo"
    assert catalog.resolve("fastfetch", "ubuntu").method == "repo"  # release unknown: table value
    old = catalog.resolve("fastfetch", "ubuntu", "24.04")
    assert old.method == "unavailable" and "24.04" in old.reason


def test_adwaita_fonts_only_from_ubuntu_26_04(catalog):
    # v4.1.2: fonts-adwaita is missing on Ubuntu 24.04 (CI verify_catalog was red for 12 pushes)
    old = catalog.resolve("adwaita-fonts", "ubuntu", "24.04")
    assert old.method == "unavailable" and "not packaged before Ubuntu 26.04" in old.reason
    new = catalog.resolve("adwaita-fonts", "ubuntu", "26.04")
    assert (new.method, new.name) == ("repo", "fonts-adwaita")


def test_since_without_older_is_unavailable_with_fallback():
    pkg = Package("x", {"description": "x", "flatpak": "org.x.X", "ubuntu": {"repo": "x", "since": "25.10"}})
    cat = Catalog({"x": pkg})
    r = cat.resolve("x", "ubuntu", "24.04")
    assert r.method == "unavailable" and r.fallback == "org.x.X" and "25.10" in r.reason


def test_by_v25_and_groups(catalog):
    assert catalog.by_v25("libreoffice-fresh").id == "libreoffice"
    assert catalog.by_v25("zsh").id == "zsh"
    assert "lutris" in catalog.group("gaming") and "lutris" not in catalog.group("gaming", include_optional=False)


def test_powerline_fonts_entry_has_four_columns(catalog):
    """v4.1.2 #11: the agnoster / powerlevel10k prompt glyphs come from the distribution's own package."""
    want = {"arch": "powerline-fonts", "debian": "fonts-powerline", "ubuntu": "fonts-powerline",
            "fedora": "powerline-fonts"}
    for distro, name in want.items():
        res = catalog.resolve("powerline-fonts", distro)
        assert res.method == "repo" and res.name == name, distro


@pytest.mark.parametrize(("family", "distro_id", "column"), [
    ("arch", None, "arch"), ("debian", "debian", "debian"), ("debian", "ubuntu", "ubuntu"),
    ("debian", None, "debian"), ("fedora", "fedora", "fedora"),
])
def test_column_for(family, distro_id, column):
    assert column_for(family, distro_id) == column


def test_column_for_unknown_family():
    with pytest.raises(ValueError):
        column_for("suse")


@pytest.mark.parametrize(("entry", "fragment"), [
    ({"aur": "x"}, "only valid on arch"),
    ({"repo": "x", "requires": "multilib"}, "does not exist on debian"),
    ({"repo": "x", "requires": "nope"}, "unknown required repository"),
    ({"repo": "x", "flatpak": "a.b.c"}, "exactly one method"),
    ({"unavailable": ""}, "needs a value"),
    ({"copr": "a/b"}, "only valid on fedora"),
    ({"repo": "x", "colour": "red"}, "unknown keys"),
    ({"repo": "x", "older": {"repo": "y"}}, "'older' needs 'since'"),
    ({"flatpak": "a.b.c", "requires": "multilib"}, "only valid with repo"),
    ("", "empty name"),
    (3, "must be a name or a table"),
])
def test_validator_catches_malformed_entries(entry, fragment):
    body = {"description": "x", "arch": "x", "debian": entry, "ubuntu": "x", "fedora": "x"}
    problems = Catalog({"x": Package("x", body)}).problems()
    assert any(fragment in p for p in problems), problems


def test_validator_catches_missing_distro_group_alternative_and_d28():
    cat = Catalog({
        "x": Package("x", {"description": "", "groups": ["nope"], "alternatives": ["ghost"], "arch": "x"}),
        "flameshot": Package("flameshot", {"description": "d", "arch": "f", "debian": "f", "ubuntu": "f",
                                           "fedora": "f"}),
    })
    text = "\n".join(cat.problems())
    for fragment in ("no mapping for debian", "unknown group", "alternative 'ghost'", "missing description",
                     "removed by D28"):
        assert fragment in text
