"""Profile schema, template and the owner profile (CFG-005, CFG-006, D9, D13, D18, D25, D26, D28)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from fai_linop.core.profile import (
    APP_GROUPS,
    IGNORED_KEYS,
    LEGACY_APP_GROUPS,
    PLANNED_MODULES,
    SCHEMA,
    Profile,
    validate_profile,
)
from fai_linop.core.registry import DEFERRED, default_registry
from fai_linop.package.mapping import GROUPS, Catalog

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "fai_linop" / "data" / "profile.template.toml"
OWNER = REPO / "profiles" / "mrfedai.toml"
PACKAGES = Catalog.load().packages


def load(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def problems(text: str, **kw) -> list[str]:
    return validate_profile(tomllib.loads(text), known_packages=PACKAGES, **kw)


# ------------------------------------------------------------------ valid profiles
def test_empty_profile_is_valid():
    assert problems("") == []


def test_full_valid_profile():
    text = """
[profile]
name = "x"
[modules]
"desktop.gnome" = true
"terminal.zsh" = false
[packages]
groups = ["base", "media"]
extra = ["btop"]
[apps]
browser = "firefox"
[display]
tie_break = "refresh"
[[display.monitors]]
vendor = "BOE"
product = 0x0BCA
serial = ""
x = 1920
y = -260
scale = 1.25
primary = true
[[shortcuts.binding]]
id = "launch-terminal"
keys = "Alt+Return"
command = "terminator"
[wallpaper]
mode = "file"
file = "~/Pictures/wallp/default.jpg"
options = "zoom"
["terminal.zsh"]
anything = "module answers are free-form (SYS-016)"
"""
    assert problems(text) == []


# ------------------------------------------------------------------ errors: path + expected
@pytest.mark.parametrize("text, expected", [
    ('[terminal]\nemulatr = "kitty"\n', "terminal.emulatr: unknown key (expected one of: emulator, kitty_theme, alacritty_theme)"),
    ('[colors]\nx = 1\n', "colors: unknown section"),
    ('[modules]\n"terminal.zhs" = true\n', "modules.terminal.zhs: unknown module id"),
    ('[display]\ntie_break = 3\n', "display.tie_break: expected a string, got integer 3"),
    ('[display]\ntie_break = "fast"\n', "display.tie_break: invalid value 'fast' (expected one of 'resolution', 'refresh')"),
    ('[packages]\ngroups = ["base", "gamez"]\n', "packages.groups[1]: invalid value 'gamez'"),
    ('[packages]\ngroups = "base"\n', "packages.groups: expected a list of strings, got string 'base'"),
    ('[packages]\nextra = ["google-chrome-stable"]\n', "packages.extra[0]: unknown package id 'google-chrome-stable'"),
    ('[shell]\nohmyzsh = "yes"\n', "shell.ohmyzsh: expected true or false, got string 'yes'"),
    ('[[display.monitors]]\nvendor = "SAM"\n', "display.monitors[0].product: missing required key (an integer)"),
    ('[[display.monitors]]\nvendor = "SAM"\nproduct = 1\nconnector = "eDP-1"\n',
     "display.monitors[0].connector: unknown key"),
    ('[[display.monitors]]\nvendor = "samsung"\nproduct = 1\n', "display.monitors[0].vendor: invalid value 'samsung'"),
    ('[[display.monitors]]\nvendor = "SAM"\nproduct = 1\nscale = 9.0\n', "display.monitors[0].scale: invalid value 9.0"),
    ('[[display.monitors]]\nvendor = "SAM"\nproduct = 1\nprimary = true\n'
     '[[display.monitors]]\nvendor = "BOE"\nproduct = 2\nprimary = true\n', "more than one primary monitor"),
    ('[[display.monitors]]\nvendor = "SAM"\nproduct = 1\n[[display.monitors]]\nvendor = "SAM"\nproduct = 1\n',
     "the same monitor identity is listed twice"),
    ('[[shortcuts.binding]]\nkeys = "Alt+Return"\n', "shortcuts.binding[0].id: missing required key"),
    ('[wallpaper]\nmode = "file"\n', "wallpaper.file: missing"),
    ('[wallpaper]\nmode = "random"\n', "wallpaper.mode: invalid value 'random'"),
    ('[display]\nmonitors = ["eDP-1"]\n', "display.monitors: expected an array of tables"),
    ('mode = "dark"\n', "top-level key 'mode' must be a table"),
])
def test_errors_name_the_path_and_the_expectation(text, expected):
    found = problems(text)
    assert any(expected in p for p in found), found


def test_registered_module_ids_are_accepted():
    text = '[modules]\n"demo.echo" = true\n'
    assert problems(text) and problems(text, known_modules=["demo.echo"]) == []


def test_package_ids_are_checked_only_with_the_catalog():
    data = {"apps": {"browser": "no-such-id"}}
    assert validate_profile(data) == []
    assert validate_profile(data, known_packages=PACKAGES)


def test_profile_validate_and_setting_defaults(tmp_path):
    path = tmp_path / "p.toml"
    path.write_text('[display]\ntie_break = "refresh"\n')
    profile = Profile.load(path)
    assert profile.validate() == []
    assert profile.setting("display", "tie_break") == "refresh"
    assert profile.setting("wallpaper", "mode") == "none"  # D18 default: solid black
    assert profile.setting("wallpaper", "repo") == "https://github.com/MrFedai/wallp"  # D25
    assert profile.setting("packages", "groups") == ["base"]
    with pytest.raises(KeyError):
        profile.setting("display", "connector")


def test_app_groups_are_base_and_recommended_former_presets_still_load():
    """Owner 2026-12-11: one preset; the former D28 presets are accepted (read, ignored) and stay package groups."""
    assert APP_GROUPS == ("base", "recommended")
    assert LEGACY_APP_GROUPS == ("essentials", "media", "cyber", "remote", "privacy", "power")
    assert {"base", *LEGACY_APP_GROUPS} <= set(GROUPS)
    old = {"packages": {"groups": ["base", "essentials", "media", "cyber"]}}
    assert validate_profile(old, known_packages=PACKAGES) == []
    assert validate_profile({"packages": {"groups": ["base", "nope"]}}, known_packages=PACKAGES)


def test_an_old_profile_with_the_ignored_orphans_key_loads_and_keeps_it(tmp_path):
    """D38 f: the key left the template; a profile that still has it is valid and a save does not drop it."""
    path = tmp_path / "p.toml"
    path.write_text('[cleanup]\norphans = true  # mine\ncache = "keep"\n')
    profile = Profile.load(path)
    assert profile.validate() == []
    profile.set("cleanup", "cache", "trim")
    profile.save()
    assert path.read_text() == '[cleanup]\norphans = true  # mine\ncache = "trim"\n'


# ------------------------------------------------------------------ template <-> schema
def test_template_is_valid_and_matches_the_defaults():
    data = load(TEMPLATE)
    assert validate_profile(data, known_packages=PACKAGES) == []
    assert set(data) == {"modules", *SCHEMA}
    for section, fields in SCHEMA.items():
        for key, spec in fields.items():
            if spec.kind == "table-array" or (section, key) in IGNORED_KEYS:
                assert key not in data[section]  # a commented example (no real monitor), or a key nobody reads
            else:
                assert data[section][key] == spec.default, f"{section}.{key}"


def test_template_documents_every_key_and_module_id():
    text = TEMPLATE.read_text(encoding="utf-8")
    for section, fields in SCHEMA.items():
        assert re.search(rf"^\[{section}\]", text, re.M), section
        for key, spec in fields.items():
            if (section, key) in IGNORED_KEYS:
                assert not re.search(rf"\b{key}\b", text), f"{section}.{key}"
                continue
            assert re.search(rf"^#?\s*{key} = ", text, re.M) or spec.kind == "table-array", f"{section}.{key}"
            if spec.kind == "table-array":
                assert f"[[{section}.{key}]]" in text
                for sub in spec.entry or {}:
                    assert re.search(rf"^#\s+{sub} = ", text, re.M), f"{section}.{key}.{sub}"
    for module_id in PLANNED_MODULES:
        assert module_id in text, module_id


def test_template_module_list_is_the_flow_plus_the_deferred_set():
    text = TEMPLATE.read_text(encoding="utf-8")
    block = text[text.index("# `linop apply` runs."):text.index("# A table named after a module id")]
    flow_part, deferred_part = block.split("# Deferred, read and ignored (D38 e):")
    ids = re.compile(r"\b[a-z]+\.[a-z_]+\b")
    registry = default_registry()
    deferred = set(DEFERRED)  # D38 e + h (security.tools, owner 2026-12-11)
    assert set(ids.findall(flow_part)) == {m.id for m in registry.modules()} - deferred
    assert set(ids.findall(deferred_part)) == deferred


def test_new_module_ids_are_accepted_without_known_modules(tmp_path):
    path = tmp_path / "p.toml"
    path.write_text('[modules]\n"debloat.review" = true\n"hardware.drivers" = true\n')
    assert Profile.load(path).validate() == []


# ------------------------------------------------------------------ owner profile (D26)
def test_owner_profile_is_valid():
    assert validate_profile(load(OWNER), known_packages=PACKAGES) == []


def test_owner_profile_follows_d26():
    data = load(OWNER)
    mods = data["modules"]
    on = {"desktop.gnome", "terminal.terminator", "terminal.zsh", "optimize.steps", "optimize.cleanup", "apps.install"}
    off = {"gaming.setup", "security.blackarch", "security.hardening", "desktop.hyprland"}
    assert all(mods[m] is True for m in on)
    assert all(mods[m] is False for m in off)
    assert data["packages"]["groups"] == ["base", "recommended"]  # D26 / owner 2026-12-11
    assert data["terminal"]["emulator"] == "terminator"
    assert data["shell"]["name"] == "zsh" and data["shell"]["ohmyzsh"] is True
    assert data["desktop"]["primary"] == "gnome" and data["theme"]["mode"] == "dark"
    assert data["display"]["tie_break"] == "resolution"  # D13 default
    assert data["wallpaper"]["mode"] == "none"  # D18: solid black
    assert data["wallpaper"]["repo"] == "https://github.com/MrFedai/wallp"  # D25
    assert data["security"]["items"] == [] and data["gaming"]["items"] == []


def test_owner_profile_has_no_hardware_assumptions():
    text = OWNER.read_text(encoding="utf-8")
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    assert not re.search(r"\b(e?DP|HDMI-A|DVI|VGA)-\d", code)  # never a connector name (D13)
    assert not re.search(r"\d{3,4}x\d{3,4}", code)  # never a mode: detected (D13)


# ------------------------------------------------------------------ round trip (tomlkit)
def test_owner_profile_round_trip_keeps_comments_and_order(tmp_path):
    path = tmp_path / "mrfedai.toml"
    original = OWNER.read_text(encoding="utf-8")
    path.write_text(original, encoding="utf-8")
    profile = Profile.load(path)
    profile.set("display", "tie_break", "refresh")
    profile.set("modules", "gaming.setup", True)
    assert profile.save()
    text = path.read_text(encoding="utf-8")
    comments = [line.strip() for line in original.splitlines() if line.strip().startswith("#")]
    assert all(c in text for c in comments)
    assert '"desktop.gnome" = true         # dark theme' in text
    order = [line for line in text.splitlines() if line.startswith("[")]
    assert order == [line for line in original.splitlines() if line.startswith("[")]
    again = Profile.load(path)
    assert again.validate(known_packages=PACKAGES) == []
    assert again.setting("display", "tie_break") == "refresh" and again.module_enabled("gaming.setup")
    # setting the same value back changes nothing else
    profile.set("display", "tie_break", "resolution")
    profile.set("modules", "gaming.setup", False)
    profile.save()
    assert path.read_text(encoding="utf-8") == original
