"""D35 resolver (CFG-007…CFG-011, DSK-002): 4 distros × every requirements.toml row -> expected path."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from fai_linop.core.runner import FakeRunner
from fai_linop.package.mapping import DISTROS, Catalog
from fai_linop.require.resolver import (
    REQUIREMENTS_TOML,
    Requirement,
    RequirementTable,
    Resolver,
    SystemProbe,
    summary,
)

REPO = Path(__file__).resolve().parents[2]
CATALOG = Catalog.load()
TABLE = RequirementTable.load()
FONTS = {"sans": ["Noto Sans", "DejaVu Sans"], "monospace": ["JetBrains Mono", "Noto Sans Mono", "DejaVu Sans Mono"]}

N, F, B, U = "native", "flatpak", "fallback", "unsupported"
ALL_NATIVE = (N, N, N, N)
ALL_FALLBACK = (B, B, B, B)
ALL_UNSUPPORTED = (U, U, U, U)
ARCH_ONLY = (N, U, U, U)  # packaged on Arch only: Fedora's Hyprland is COPR-only (CI run 46255446750), no substitute

# columns: arch, debian, ubuntu, fedora
EXPECTED = {
    "gno.font.adwaita-sans": (B, B, N, B),  # fonts-adwaita verified on Ubuntu only; elsewhere fontconfig chain, reported
    "gno.font.jetbrains-mono": ALL_NATIVE,  # K-3 (2026-12-12): JetBrains Mono, packaged on all four
    "gno.gtk-theme.adw-gtk3-dark": (N, B, B, N),  # adw-gtk-theme / adw-gtk3-theme; Debian family: Adwaita dark
    "gno.icon-theme.adwaita": ALL_NATIVE,
    "gno.cursor.default": ALL_NATIVE,
    "gno.extension.clipboard-indicator": (N, U, U, U),  # AUR only; no download elsewhere (D35)
    "gno.app.wl-clipboard": ALL_NATIVE,
    "gno.app.nautilus": ALL_NATIVE,
    "gno.app.terminator": ALL_NATIVE,
    "gno.app.google-chrome": (N, F, F, F),  # AUR on Arch, Flathub elsewhere (D22)
    "gno.app.telegram-desktop": (N, F, F, F),  # Arch repo, Flathub elsewhere (v3.1.0 choice)
    "gno.path.wallpaper": ALL_FALLBACK,  # solid black (D18)
    "terminator.font.jetbrains-mono": ALL_NATIVE,
    "terminator.app.terminator": ALL_NATIVE,
    "hyprland.app.terminator": ALL_NATIVE,
    "hyprland.app.nautilus": ALL_NATIVE,
    "hyprland.app.wofi": ALL_NATIVE,
    "hyprland.app.google-chrome": (N, F, F, F),
    "hyprland.app.nm-applet": ALL_NATIVE,
    "hyprland.path.polkit-agent": (N, U, U, U),  # Arch path in hyprland.conf:46
    "hyprland.app.wpctl": ALL_UNSUPPORTED,  # wireplumber not mapped: reported
    "hyprland.app.brightnessctl": ALL_NATIVE,
    "hyprland.app.playerctl": ALL_UNSUPPORTED,  # not mapped: reported
    "hyprland.app.hyprlock": ARCH_ONLY,
    "hyprland.path.ax-shell": ALL_UNSUPPORTED,  # D24: installer deferred
    "hyprlock.app.hyprlock": ARCH_ONLY,
    "hyprlock.path.ax-shell-colors": ALL_FALLBACK,  # D18 #3 linop-colors.conf
    "hyprlock.font.iosevka-nerd": ALL_FALLBACK,
    "hyprlock.path.current-wall": ALL_FALLBACK,
    "hyprlock.path.face-icon": ALL_FALLBACK,
    "hypridle.app.hypridle": ARCH_ONLY,
    "hypridle.app.hyprlock": ARCH_ONLY,
    "hypridle.app.brightnessctl": ALL_NATIVE,
    "hypridle.app.hyprctl": ARCH_ONLY,
    "hypridle.app.loginctl": ALL_NATIVE,
    "hypridle.app.systemctl": ALL_NATIVE,
    "kitty.font.jetbrains-nerd": (N, B, B, B),  # ttf-jetbrains-mono-nerd on Arch only
    "zsh.font.nerd-glyphs": (N, B, B, B),
    "zsh.font.powerline": ALL_NATIVE,  # v4.1.2 #11: powerline-fonts / fonts-powerline
    "starship.font.nerd-glyphs": (N, B, B, B),  # M5: Starship presets with icons
}


def resolver(distro: str, **kw) -> Resolver:
    kw.setdefault("fonts", FONTS)
    return Resolver(distro, catalog=CATALOG, table=TABLE, **kw)


def test_table_is_consistent():
    assert TABLE.problems(CATALOG) == []


def test_every_row_has_an_expectation_and_back():
    assert set(EXPECTED) == {r.id for r in TABLE}


def test_inventory_section_3_is_covered():
    """docs/SOURCE_AUDIT.md §9 (inventory §3): every dotfile row has requirements."""
    dotfiles = {r.dotfile for r in TABLE}
    assert {"configs/gno.conf", "configs/terminator/config", "configs/hypr/hyprland.conf",
            "configs/hypr/hyprlock.conf", "configs/hypr/hypridle.conf"} <= dotfiles
    assert any(d.startswith("generated:kitty") for d in dotfiles)
    assert any(d.startswith("generated:zsh") for d in dotfiles)
    audit = (REPO / "docs" / "SOURCE_AUDIT.md").read_text(encoding="utf-8")
    section = audit.split("## 9. Configuration dependencies", 1)[1].split("## 10.", 1)[0]
    names = {r.name.casefold() for r in TABLE} | {r.package for r in TABLE}
    for needed in ("adwaita sans", "jetbrains mono", "adw-gtk3-dark", "clipboard-indicator@tudmotu.com", "nautilus",
                   "terminator", "google-chrome", "wofi", "nm-applet", "wpctl",  # power profile: removed 2026-12-11
                   "brightnessctl", "playerctl", "hyprlock", "iosevka nerd font", "~/.current.wall", ".face.icon",
                   "loginctl", "hyprctl", "systemctl", "jetbrainsmono nerd font"):
        assert needed in names, needed
    assert "Ax-Shell" in section and any("ax-shell" in r.name.casefold() for r in TABLE)


@pytest.mark.parametrize("distro", DISTROS)
def test_expected_path_per_distro(distro):
    col = DISTROS.index(distro)
    got = {r.requirement.id: r.path for r in resolver(distro).resolve_all()}
    want = {rid: paths[col] for rid, paths in EXPECTED.items()}
    assert got == want


def test_missing_mappings_are_reported_never_guessed():
    for distro in DISTROS:
        for r in resolver(distro).resolve_all():
            if r.requirement.package in TABLE.unmapped:
                assert r.missing_mapping and "not in data/packages.toml" in r.line
                assert r.path in ("fallback", "unsupported") and r.package is None
            else:
                assert not r.missing_mapping
    assert set(TABLE.unmapped) == {"font-iosevka-nerd", "wireplumber", "playerctl"}
    assert all(pid not in CATALOG for pid in TABLE.unmapped)


def test_package_names_come_from_the_mapping_table():
    r = resolver("fedora").resolve(TABLE.get("gno.gtk-theme.adw-gtk3-dark"))
    assert r.detail == "package adw-gtk3-theme"
    r = resolver("debian").resolve(TABLE.get("hyprland.app.nm-applet"))
    assert r.detail == "package network-manager-gnome"
    r = resolver("arch").resolve(TABLE.get("gno.extension.clipboard-indicator"))
    assert r.detail.startswith("AUR gnome-shell-extension-clipboard-indicator")
    r = resolver("ubuntu").resolve(TABLE.get("gno.app.google-chrome"))
    assert r.detail == "Flatpak com.google.Chrome" and "com.google.Chrome.desktop" in r.line


def test_font_fallback_uses_the_profile_order_without_the_requested_font():
    r = resolver("debian").resolve(TABLE.get("gno.font.adwaita-sans"))
    assert "Noto Sans → DejaVu Sans" in r.detail
    r = resolver("debian").resolve(TABLE.get("terminator.font.jetbrains-mono"))
    assert r.path == "native" and r.detail == "package fonts-jetbrains-mono"
    r = resolver("arch", fonts={"monospace": ["JetBrainsMono Nerd Font", "Hack"]}).resolve(
        TABLE.get("zsh.font.nerd-glyphs"))
    assert r.path == "native"
    r = resolver("fedora", fonts={"monospace": ["JetBrainsMono Nerd Font", "Hack"]}).resolve(
        TABLE.get("zsh.font.nerd-glyphs"))
    assert r.path == "fallback" and "Hack" in r.detail and "JetBrainsMono Nerd Font →" not in r.detail


def test_font_without_a_fallback_chain_is_unsupported_and_says_why():
    r = resolver("debian", fonts={}).resolve(TABLE.get("gno.font.adwaita-sans"))
    assert r.path == "unsupported" and "not verified" in r.line  # Debian: fonts-adwaita not verified (packages.toml)


def test_flatpak_only_where_it_makes_sense_and_when_allowed():
    off = resolver("debian", flatpak_fallback=False).resolve(TABLE.get("gno.app.google-chrome"))
    assert off.path == "unsupported" and "flatpak_fallback" in off.line
    font_req = Requirement("t.font", "configs/x", "x:1", "none", "font", "JetBrainsMono Nerd Font",
                           package="google-chrome", fallback="monospace")
    r = resolver("debian").resolve(font_req)  # a Flathub-only package never satisfies a font
    assert r.path == "fallback" and "Flatpak only" in r.line


def test_only_restricts_the_reference_to_distros_where_it_holds():
    for distro, path in zip(DISTROS, EXPECTED["hyprland.path.polkit-agent"]):
        r = resolver(distro).resolve(TABLE.get("hyprland.path.polkit-agent"))
        assert r.path == path
        if path == "unsupported":
            assert "byte-identical" in r.line


def test_every_resolution_has_a_summary_line_and_no_download_path():
    for distro in DISTROS:
        rows = resolver(distro).resolve_all()
        assert len(rows) == len(TABLE)
        for r in rows:
            assert r.line.startswith(f"{r.requirement.dotfile_name} · ") and r.detail
            text = r.line.replace("no external downloads", "")  # the D35 statement itself
            assert not re.search(r"https?://|curl|wget|download", text, re.I), r.line
        counts = summary(rows)
        assert sum(counts.values()) == len(TABLE)
    text = (REPO / "fai_linop" / "require" / "resolver.py").read_text() + REQUIREMENTS_TOML.read_text()
    assert not re.search(r"https?://|\bcurl\b|\bwget\b", text)


def test_for_family_uses_the_m2_family_and_m3_column():
    assert Resolver.for_family("debian", "ubuntu", catalog=CATALOG, table=TABLE).distro == "ubuntu"
    assert Resolver.for_family("debian", "debian", catalog=CATALOG, table=TABLE).distro == "debian"
    assert Resolver.for_family("arch", "endeavouros", catalog=CATALOG, table=TABLE).distro == "arch"
    with pytest.raises(ValueError):
        Resolver.for_family("gentoo", catalog=CATALOG, table=TABLE)
    with pytest.raises(ValueError):
        Resolver("mint", catalog=CATALOG, table=TABLE)


def test_unknown_requirement_keys_are_rejected(tmp_path):
    bad = tmp_path / "r.toml"
    bad.write_text('[[requirement]]\nid = "x"\ndotfile = "configs/a"\nref = "a"\ndesktop = "none"\n'
                   'kind = "app"\nname = "a"\ncommand = "a"\nurl = "https://example.org"\n')
    with pytest.raises(ValueError, match="unknown keys"):
        RequirementTable.load(bad)


def test_table_problems_catch_bad_rows():
    table = RequirementTable([
        Requirement("a", "configs/x", "x", "kde", "font", "F", package="nope"),
        Requirement("a", "x", "x", "none", "theme", "T", flatpak=True, only=("mint",)),
    ])
    found = "\n".join(table.problems(CATALOG))
    for text in ("duplicate id", "desktop 'kde'", "package 'nope'", "[fonts] chain", "kind 'theme'",
                 "dotfile must be", "Flatpak only makes sense", "unknown distro 'mint'", "'elsewhere' reason"):
        assert text in found, text


# ------------------------------------------------------------------ read-only presence probe
def test_probe_marks_present_items_read_only(tmp_path):
    home = tmp_path / "h"
    root = tmp_path / "root"
    (root / "usr/share/themes/adw-gtk3-dark").mkdir(parents=True)
    (home / ".local/share/gnome-shell/extensions/clipboard-indicator@tudmotu.com").mkdir(parents=True)
    home.mkdir(exist_ok=True)
    (home / ".current.wall").write_text("img")
    runner = FakeRunner(programs={"fc-list": "/usr/bin/fc-list", "terminator": "/usr/bin/terminator"})
    runner.on(["fc-list", ":", "family"], stdout="JetBrains Mono\nAdwaita Sans,Adwaita Sans Text\nDejaVu Sans\n")
    probe = SystemProbe(runner, home=home, root=root)
    res = {r.requirement.id: r for r in resolver("debian", probe=probe).resolve_all()}
    for rid in ("gno.font.jetbrains-mono", "gno.font.adwaita-sans", "terminator.font.jetbrains-mono",
                "gno.gtk-theme.adw-gtk3-dark", "gno.extension.clipboard-indicator", "hyprlock.path.current-wall",
                "gno.app.terminator"):
        assert res[rid].present is True, rid
        assert "already present" in res[rid].line
    assert res["hyprlock.font.iosevka-nerd"].present is False
    assert res["gno.app.nautilus"].present is False
    assert summary(res.values())["present"] == 9  # terminator is required by gno.conf, its config and hyprland.conf
    assert runner.executed_mutating == [] and len([c for c in runner.calls if c.argv[0] == "fc-list"]) == 1


# ------------------------------------------------------------------ `linop check` preview (SYS-019)
def _check(console, tmp_path, fixture, profile_text=""):
    from fai_linop.cli import main
    from fai_linop.core.state import Paths
    from sysroot import SysRoot

    sr = SysRoot(tmp_path / "root").os_release(fixture)
    if profile_text:
        paths = Paths.from_env()
        paths.config_dir.mkdir(parents=True, exist_ok=True)
        paths.default_profile.write_text(profile_text, encoding="utf-8")
    runner = FakeRunner()
    code = main(["check"], console=console, runner=runner, system="Linux", euid=1000, root=sr.path, env={})
    return code, console.file.getvalue(), runner


def test_check_previews_the_owner_dependencies_on_debian(console, tmp_path):
    owner = (REPO / "profiles" / "mrfedai.toml").read_text(encoding="utf-8")
    code, text, runner = _check(console, tmp_path, "debian-13", owner)
    assert code == 0 and "Configuration dependencies (debian mapping):" in text  # no code on the console (406)
    assert "gno.conf · font Adwaita Sans: fallback — fontconfig sans: Noto Sans → DejaVu Sans" in text
    assert "!   gno.conf · extension clipboard-indicator@tudmotu.com: unsupported" in text  # a warning, never silent
    assert "gno.conf · app google-chrome: Flatpak — Flatpak com.google.Chrome" in text
    assert "hyprland.conf" not in text  # D26: Hyprland is off in the owner profile
    assert "gno.conf · app nautilus" not in text  # native lines only with -v (D30)
    assert runner.executed_mutating == []


def test_check_preview_on_arch_and_unknown_linux(console, tmp_path):
    code, text, _ = _check(console, tmp_path, "arch")
    assert code == 0 and "Configuration dependencies (arch mapping):" in text
    assert "gno.conf · font Adwaita Sans: fallback" in text
    assert "terminator/config · font JetBrains Mono" not in text  # native (K-3): shown only with -v (D30)
    console.file.truncate(0)
    console.file.seek(0)
    code, text, _ = _check(console, tmp_path / "x", "unknown-opensuse")
    assert code == 0 and "Configuration dependencies: skipped" in text
