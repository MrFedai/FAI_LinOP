"""Profile load / save with comments kept (SYS-023, D9, D21)."""

from __future__ import annotations

import pytest

from fai_linop.core.errors import ProfileError
from fai_linop.core.profile import Profile

HAND_EDITED = """\
# Owner profile — hand edited
[modules]
"terminal.zsh" = true   # keep my shell
"gaming.steam" = false

[terminal]
# Terminator theme chosen in M5
theme = "dark"
"""


def test_roundtrip_keeps_comments_and_order(tmp_path):
    path = tmp_path / "profile.toml"
    path.write_text(HAND_EDITED)
    profile = Profile.load(path)
    assert profile.module_enabled("terminal.zsh") and not profile.module_enabled("gaming.steam")
    assert profile.get("terminal", "theme") == "dark"
    profile.set("terminal", "theme", "solarized")
    profile.set("zsh", "theme", "agnoster")
    profile.set("modules", "desktop.gnome", True)
    assert profile.save()
    text = path.read_text()
    assert "# Owner profile — hand edited" in text
    assert "# keep my shell" in text and "# Terminator theme chosen in M5" in text
    assert text.index("[modules]") < text.index("[terminal]") < text.index("[zsh]")
    again = Profile.load(path)
    assert again.get("terminal", "theme") == "solarized"
    assert again.get("zsh", "theme") == "agnoster"
    assert again.module_enabled("desktop.gnome")


def test_unchanged_profile_is_not_rewritten(tmp_path):
    path = tmp_path / "p.toml"
    path.write_text(HAND_EDITED)
    profile = Profile.load(path)
    profile.set("terminal", "theme", "dark")  # same value
    assert not profile.save()


def test_dry_run_never_writes(tmp_path):
    path = tmp_path / "p.toml"
    profile = Profile.load(path)
    profile.set("modules", "x", True)
    assert not profile.save(dry_run=True) and not path.exists()


def test_missing_profile_is_empty_and_created_on_save(tmp_path):
    path = tmp_path / "cfg" / "profile.toml"
    profile = Profile.load(path)
    assert not profile.exists and profile.data == {}
    profile.set("modules", "terminal.zsh", True)
    profile.save()
    assert Profile.load(path).module_enabled("terminal.zsh")


def test_invalid_toml_is_a_profile_error(tmp_path):
    path = tmp_path / "p.toml"
    path.write_text("[modules\n")
    with pytest.raises(ProfileError):
        Profile.load(path)


def test_validate_shape(tmp_path):
    path = tmp_path / "p.toml"
    path.write_text('name = "x"\n[modules]\nzsh = "yes"\n')
    problems = Profile.load(path).validate()
    assert any("top-level key 'name'" in p for p in problems)
    assert any("zsh must be true or false" in p for p in problems)
