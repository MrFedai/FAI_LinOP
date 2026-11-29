"""Brief §11 / PHASE 11 coverage (M11): every "Create automated tests for" item maps to existing unit tests.

The item list is read from docs/SPEC.md itself, so a new item in the brief fails here until it is mapped. Each
reference is ``file::function`` and must exist (AST scan, nothing is imported or run). Labels: these are UNIT
TESTED items (FakeRunner, tmp_path); container results are in docs/COMPATIBILITY_MATRIX.md.
"""

from __future__ import annotations

import ast
import re
from functools import cache
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SPEC = REPO / "docs" / "SPEC.md"
UNIT = REPO / "tests" / "unit"
GOLDEN = REPO / "tests" / "golden"

COVERAGE: dict[str, tuple[str, ...]] = {
    "Distribution detection": (
        "test_detect_distro.py::test_fixture_family_and_tier",
        "test_detect_distro.py::test_family_comes_from_id_like_not_from_the_name",
        "test_detect_distro.py::test_broken_file_is_unknown_not_a_crash",
        "test_detect_check.py::test_check_in_container",
    ),
    "Package mapping": (
        "test_package_mapping.py::test_every_package_maps_all_four_distros_explicitly",
        "test_package_mapping.py::test_unknown_id_is_reported_never_guessed",
        "test_package_mapping.py::test_since_uses_older_entry_for_older_releases",
        "test_verify_catalog.py::test_arch_rows",
    ),
    "Package manager interfaces": (
        "test_package_providers.py::test_select_provider_by_family",
        "test_package_providers.py::test_pacman_install_is_batched_and_skips_installed",
        "test_package_providers.py::test_apt_commands_noninteractive_with_sudo",
        "test_package_providers.py::test_dnf_installed_with_groups",
        "test_package_providers.py::test_flatpak_install_from_flathub_with_sudo",
        "test_package_providers.py::test_aur_install_runs_as_user_never_sudo",
    ),
    "Desktop detection": (
        "test_detect_session_virt.py::test_session",
        "test_detect_session_virt.py::test_session_details",
        "test_debloat.py::test_debloat_modules_need_no_desktop_session",
    ),
    "Hardware detection": (
        "test_detect_hardware.py::test_hardware_inventory",
        "test_detect_hardware.py::test_hybrid_intel_nvidia_with_drivers_and_lspci_names",
        "test_detect_hardware.py::test_minimal_system_reports_unknown",
        "test_detect_session_virt.py::test_container_marker_files_without_the_tool",
    ),
    "Font detection": (
        "test_fonts.py::test_inspector_lists_families_and_matches",
        "test_fonts.py::test_inspector_without_fontconfig_reports_nothing_installed",
        "test_fonts.py::test_missing_requested_font_falls_back_and_is_reported",
    ),
    "Configuration migration": (
        "test_dotfiles.py::test_first_deploy_creates_and_journals",
        "test_dotfiles.py::test_second_deploy_changes_nothing",
        "test_dotfiles.py::test_capture_reverses_generated_parts_and_keeps_owner_edits",
        "test_dotfiles.py::test_rendering_that_breaks_d18_is_refused",
        "test_m11_container.py::test_deployed_terminator_config_is_byte_identical",
    ),
    "Backup and restore": (
        "test_backup.py::test_backup_verifies_sha256_and_keeps_permissions",
        "test_backup.py::test_restore_puts_bytes_and_mode_back",
        "test_recovery.py::test_rollback_walks_modules_backwards_and_restores_files",
        "test_recovery.py::test_corrupt_backup_refuses_the_whole_rollback",
        "test_recovery.py::test_package_installs_are_never_claimed_rolled_back",
    ),
    "Keyboard shortcuts": (
        "test_shortcuts.py::test_every_gnome_reference_matches_gno_conf",
        "test_shortcuts.py::test_every_hyprland_reference_matches_hyprland_conf",
        "test_shortcuts.py::test_kde_and_xfce_round_trip",
        "test_shortcuts.py::test_setting_handler_journals_and_rollback_restores",
    ),
    "Monitor detection": (
        "test_detect_hardware.py::test_edid_identity_and_modes",
        "test_detect_hardware.py::test_monitors_by_identity_not_connector",
        "test_display.py::test_select_matches_by_identity_never_by_connector",
        "test_display.py::test_fallback_to_next_mode_when_a_mode_does_not_become_active",
    ),
    "Debloat safety": (
        "test_debloat.py::test_protected_package_is_never_in_a_removal_plan",
        "test_debloat.py::test_impact_reaching_a_protected_package_refuses_everything",
        "test_debloat.py::test_unknown_impact_refuses_the_removal",
        "test_package_safety.py::test_no_planned_command_is_forbidden",
    ),
    "Resume": (
        "test_recovery.py::test_killed_mid_step_resumes_at_that_step_and_skips_completed",
        "test_recovery.py::test_interrupted_between_modules_resumes_with_the_next_module",
        "test_recovery.py::test_failed_step_is_tried_again_on_resume",
        "test_recovery.py::test_linop_resume_without_interrupted_run",
    ),
    "Error handling": (
        "test_cli.py::test_usage_error_exit_code",
        "test_cli.py::test_invalid_profile_fails",
        "test_flow.py::test_partial_failure_exit_code",
        "test_flow.py::test_preflight_failure_stops_before_any_change",
        "test_runner.py::test_real_runner_timeout_and_missing_program",
        "test_detect_check.py::test_detector_crash_becomes_a_problem_line",
    ),
    "Application selection": (
        "test_apps_module.py::test_queue_deduplicates_presets_single_apps_and_the_custom_list",
        "test_apps_module.py::test_checklist_category_single_toggle_preset_and_approval",
        "test_apps_module.py::test_batch_flow_takes_the_selection_from_the_profile_without_asking",
        "test_apps_module.py::test_fedora_plan_leaves_out_unpackaged_apps_never_guesses",
    ),
}


def brief_items() -> list[str]:
    """The bullet list under "Create automated tests for:" in the brief's PHASE 11."""
    text = SPEC.read_text(encoding="utf-8")
    phase = text[text.index("## PHASE 11"):]
    block = phase[phase.index("Create automated tests for:"):]
    items: list[str] = []
    for line in block.splitlines()[1:]:
        if line.startswith("- "):
            items.append(line[2:].strip())
        elif items and line.strip():
            break
    return items


@cache
def functions_in(path: Path) -> frozenset[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return frozenset(n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name.startswith("test_"))


def test_brief_list_is_read():
    assert len(brief_items()) == 14


def test_every_brief_item_is_mapped():
    assert sorted(brief_items()) == sorted(COVERAGE)


@pytest.mark.parametrize("item", sorted(COVERAGE))
def test_item_references_existing_tests(item):
    refs = COVERAGE[item]
    assert len(refs) >= 3, f"{item}: at least three tests"
    for ref in refs:
        name, _, func = ref.partition("::")
        path = UNIT / name
        assert path.is_file(), f"{item}: {name} does not exist"
        assert func in functions_in(path), f"{item}: {ref} does not exist"


def test_unit_tests_never_need_the_real_system():
    """Brief §10: mocked commands only — no unit test file imports subprocess or sets LINOP_REAL_RUN."""
    for path in sorted(UNIT.glob("*.py")) + sorted(GOLDEN.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(import subprocess|from subprocess)", text, re.M), path.name
        assert not re.search(r"setenv\(\s*['\"]LINOP_REAL_RUN", text), path.name
