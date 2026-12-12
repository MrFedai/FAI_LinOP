"""M7 catalog (APP-016), selection (the recommended preset, single apps, APP-018 queue) and custom list (APP-014). Pure data: no runner."""

from __future__ import annotations

import tomllib

import pytest

from fai_linop.apps.catalog import APP_KEYS, APPS_TOML, BASE, PACKAGE_GROUPS, PRESETS, RECOMMENDED, AppCatalog, \
    Selection, parse_custom_list, read_custom_list
from fai_linop.package.mapping import DISTROS, Catalog

D28_SIZES = {"base": 9, "essentials": 9, "media": 2, "cyber": 6, "remote": 1, "privacy": 1, "power": 3}  # D37
# owner 2026-12-11 (+ Timeshift 2026-12-12, K-1): the one preset, exactly these 9 apps
RECOMMENDED_APPS = {"google-chrome", "telegram-desktop", "libreoffice", "code", "vim", "btop", "fastfetch", "protonvpn",
                    "timeshift"}
CATEGORIES = ["Essential", "Internet & Communication", "Office & Notes", "Development", "Media", "System Tools",
              "Remote Access", "VPN & Privacy", "Virtualization", "Cybersecurity", "Gaming"]


@pytest.fixture(scope="module")
def catalog():
    return AppCatalog.load()


# ------------------------------------------------------------------ apps.toml validation
def test_apps_toml_is_valid(catalog):
    assert catalog.problems() == []


def test_the_eleven_categories_each_with_apps(catalog):
    """D37: the brief's 12 categories regrouped into 11 (Networking -> VPN & Privacy, Personal -> Internet)."""
    assert list(catalog.categories.values()) == CATEGORIES
    assert all(catalog.in_category(key) for key in catalog.categories)
    assert len(catalog.apps) == 93  # K-1: Timeshift; M8b: GameMode, MangoHud; D37: Ollama; V411 408: 16 security tools


def test_every_app_resolves_on_all_four_distros_or_is_unavailable_with_a_reason(catalog):
    assert DISTROS == ("arch", "debian", "ubuntu", "fedora")
    for app in catalog.apps.values():
        for distro in DISTROS:
            for r in catalog.resolve(app, distro):
                assert r.method in ("repo", "aur", "flatpak", "ppa", "copr", "unavailable"), (app.id, distro, r)
                if r.method == "unavailable":
                    assert r.reason, f"{app.id}.{distro}: unavailable needs a reason"
                else:
                    assert r.name, f"{app.id}.{distro}: empty name"


def test_apps_toml_holds_no_package_names():
    """One source of per-distro names (data/packages.toml): apps.toml only refers to logical ids."""
    data = tomllib.loads(APPS_TOML.read_text(encoding="utf-8"))
    for app_id, body in data["app"].items():
        assert set(body) <= APP_KEYS, app_id
        assert not set(body) & set(DISTROS), app_id


def test_the_presets_are_base_and_recommended(catalog):
    assert PRESETS == ("base", "recommended")
    assert set(catalog.preset(RECOMMENDED)) == RECOMMENDED_APPS
    assert {a.id for a in catalog.apps.values() if a.recommended} == RECOMMENDED_APPS


def test_package_groups_are_exactly_the_d28_groups(catalog):
    """The former presets stay package groups of data/packages.toml (reset targets, BlackArch overlap)."""
    for group in (BASE, *PACKAGE_GROUPS):
        apps = catalog.preset(group)
        assert len(apps) == D28_SIZES[group], group
        members = {pid for a in apps for pid in catalog.apps[a].packages if group in catalog.packages.packages[pid].groups}
        assert members == set(catalog.packages.group(group)), group


def test_optional_apps_are_outside_every_preset(catalog):
    assert all(a.optional == (not a.recommended and not a.locked) for a in catalog.apps.values())
    assert not {"rustdesk", "ollama", "neovim", "nmap", "anydesk", "firefox"} & set(catalog.preset(RECOMMENDED))
    assert all(catalog.apps[a].optional for a in ("rustdesk", "ollama", "neovim", "vlc"))
    assert all(a.locked for a in catalog.apps.values() if BASE in a.groups)


def test_services_are_declared_for_apps_015(catalog):
    assert catalog.apps["virt-manager"].services == ("libvirtd.service",)
    assert catalog.apps["virt-manager"].packages == ("virt-manager", "libvirt")
    assert catalog.apps["anydesk"].services == ("anydesk.service",)


def test_description_defaults_to_the_package_description(catalog):
    assert catalog.apps["nmap"].description == "Network scanner"
    assert catalog.apps["firefox"].description == "Web browser"


def test_problems_name_every_defect(tmp_path):
    bad = tmp_path / "apps.toml"
    bad.write_text(
        '[category]\nessential = "Essential"\nempty = "Empty"\n'
        '[app.google-chrome]\nname = "Chrome"\ncategory = "nowhere"\npackages = ["google-chrome"]\nrecommended = true\ncolor = 1\n'
        '[app.web]\nname = ""\ncategory = "essential"\npackages = ["vlc", "ghost", "google-chrome"]\nservices = ["x y"]\n'
        '[app.curl]\nname = "curl"\ncategory = "essential"\npackages = ["curl"]\nrecommended = true\n',
        encoding="utf-8")
    problems = "\n".join(AppCatalog.load(bad).problems())
    assert "google-chrome: unknown keys ['color']" in problems
    assert "google-chrome: unknown category 'nowhere'" in problems
    assert "curl: a base app is always installed, it cannot be recommended too" in problems
    assert "web: missing name" in problems
    assert "web: the first package must be the app id (got 'vlc')" in problems
    assert "web: package 'ghost' is not in data/packages.toml" in problems
    assert "web: package 'google-chrome' already belongs to app 'google-chrome'" in problems
    assert "web: invalid service unit 'x y'" in problems
    assert "group base: package 'git' belongs to no app" in problems
    assert "category empty: no apps" in problems


# ------------------------------------------------------------------ selection
def test_selection_from_profile_presets_and_single_apps(catalog):
    sel = Selection.from_profile(catalog, ["recommended"], ["steam", "libvirt"])
    assert set(catalog.preset("base")) <= sel.apps  # base is always selected (D28)
    assert RECOMMENDED_APPS <= sel.apps
    assert "steam" in sel.apps and "nmap" not in sel.apps
    assert sel.loose == ["libvirt"]  # a logical id that is not an app stays a loose extra id


def test_former_preset_names_are_kept_and_ignored(catalog):
    """Owner 2026-12-11: an older profile's essentials / media / cyber … select nothing, stay in the file."""
    sel = Selection.from_profile(catalog, ["base", "essentials", "media", "cyber"], ["obsidian"])
    assert sel.apps == set(catalog.preset("base")) | {"obsidian"}
    assert sel.legacy == ["essentials", "media", "cyber"]
    assert sel.to_profile(catalog) == (["base", "essentials", "media", "cyber"], ["obsidian"])
    sel.set_preset(catalog, True)
    assert sel.to_profile(catalog) == (["base", "recommended", "essentials", "media", "cyber"], ["obsidian"])


def test_deselecting_one_app_turns_its_preset_into_single_apps(catalog):
    sel = Selection.from_profile(catalog, ["base", "recommended"], [])
    assert sel.toggle(catalog.apps["google-chrome"]) == "Google Chrome: deselected"
    groups, extra = sel.to_profile(catalog)
    assert groups == ["base"]
    assert set(extra) == RECOMMENDED_APPS - {"google-chrome"}
    again = Selection.from_profile(catalog, groups, extra)
    assert again.apps == sel.apps  # round trip through the profile


def test_base_apps_are_locked(catalog):
    sel = Selection.from_profile(catalog, ["base"], [])
    assert "always installed" in sel.toggle(catalog.apps["git"])
    sel.set_preset(catalog, False, BASE)
    assert "git" in sel.apps


def test_presets_toggle_and_report_their_state(catalog):
    sel = Selection.from_profile(catalog, ["base"], [])
    assert sel.preset_state(catalog) == "none"
    sel.toggle(catalog.apps["vim"])
    assert sel.preset_state(catalog) == "some"
    sel.set_preset(catalog, True)
    assert sel.preset_state(catalog) == "all"
    assert sel.to_profile(catalog) == (["base", "recommended"], [])
    base = {pid for a in catalog.preset(BASE) for pid in catalog.apps[a].packages}
    queued = {pid for a in RECOMMENDED_APPS for pid in catalog.apps[a].packages}
    assert set(sel.queue(catalog)) == base | queued  # recommended = exactly the 9 apps (+ base)
    sel.set_preset(catalog, False)
    assert sel.preset_state(catalog) == "none"


def test_a_preset_chosen_app_by_app_is_saved_as_the_preset(catalog):
    sel = Selection.from_profile(catalog, ["base"], [])
    for app_id in catalog.preset(RECOMMENDED):
        sel.toggle(catalog.apps[app_id])
    assert sel.to_profile(catalog) == (["base", "recommended"], [])


def test_queue_is_deduplicated_and_sorted(catalog):
    """APP-018 (v2.5 sort -u): a package selected twice (preset, single app, loose id) is queued once."""
    sel = Selection.from_profile(catalog, ["base"], ["git", "virt-manager", "libvirt", "cmake", "qemu"])
    queue = sel.queue(catalog)
    assert queue == sorted(set(queue))
    assert queue.count("git") == 1 and queue.count("libvirt") == 1
    assert {"virt-manager", "libvirt", "qemu", "cmake", "curl"} <= set(queue)


# ------------------------------------------------------------------ custom list (pacs.txt)
def test_custom_list_parsing():
    packages = Catalog.load()
    text = ("# my extra packages\n"
            "cmake   # the v2.5 example\n"
            "\n"
            "localsend-bin\n"
            "ripgrep\n"
            "two names\n"
            "rm;rf\n"
            "cmake\n")
    out = parse_custom_list(text, packages, source="pacs.txt")
    assert out.ids == ["cmake", "localsend"]
    assert out.names == ["ripgrep"]
    notes = "\n".join(out.notes)
    assert "pacs.txt: localsend-bin is the v2.5 name of localsend" in notes
    assert "pacs.txt line 6: one id per line, got 'two names' — skipped" in notes
    assert "pacs.txt line 7: 'rm;rf' is not a package id — skipped" in notes
    assert "ripgrep not in data/packages.toml — installed only by that exact name" in notes


def test_custom_file_path_is_relative_to_the_profile(tmp_path):
    packages = Catalog.load()
    (tmp_path / "pacs.txt").write_text("cmake\n", encoding="utf-8")
    out = read_custom_list("pacs.txt", packages, base_dir=tmp_path)
    assert out.path == tmp_path / "pacs.txt" and out.ids == ["cmake"]
    assert read_custom_list("", packages, base_dir=tmp_path).ids == []
    missing = read_custom_list("nope.txt", packages, base_dir=tmp_path)
    assert missing.ids == [] and "not found — skipped" in missing.notes[0]
    (tmp_path / "empty.txt").write_text("# only a comment\n", encoding="utf-8")
    assert "empty or holds only comments" in read_custom_list("empty.txt", packages, base_dir=tmp_path).notes[-1]
