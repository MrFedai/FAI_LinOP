"""Architecture rules enforced by scanning the source (CLAUDE.md "Architecture rules", milestone gate)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "fai_linop"
SOURCES = sorted(PACKAGE.rglob("*.py")) + [REPO / "main.py"]
RUNNER = PACKAGE / "core" / "runner.py"
FORBIDDEN_OS = {"system", "popen", "spawnl", "spawnlp", "spawnv", "spawnvp", "execv", "execvp", "execve",
                "execl", "execlp", "fork", "forkpty"}


def rel(path: Path) -> str:
    return str(path.relative_to(REPO))


def test_sources_found():
    assert RUNNER in SOURCES and len(SOURCES) > 10


@pytest.mark.parametrize("path", SOURCES, ids=rel)
def test_subprocess_only_in_core_runner(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module.split(".")[0]]
        if path != RUNNER:
            assert not {"subprocess", "pty", "asyncio"} & set(names), f"{rel(path)}:{node.lineno} imports {names}"
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
            assert node.attr not in FORBIDDEN_OS, f"{rel(path)}:{node.lineno} uses os.{node.attr}"
        if isinstance(node, ast.keyword) and node.arg == "shell":
            assert isinstance(node.value, ast.Constant) and node.value.value is False, f"{rel(path)} shell="


@pytest.mark.parametrize("path", SOURCES + [REPO / "setup.sh"], ids=rel)
def test_no_placeholders(path):
    text = path.read_text(encoding="utf-8")
    assert "NotImplementedError" not in text, rel(path)
    assert not re.search(r"\b(TODO|FIXME|XXX)\b", text), rel(path)


def test_core_imports_nothing_above_it():
    for path in sorted((PACKAGE / "core").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("fai_linop.ui", "fai_linop.cli")), f"{rel(path)} -> {node.module}"


def test_setup_sh_is_thin_bootstrap():
    """D1: install uv, sync the environment, exec linop. No package installs or system changes."""
    text = (REPO / "setup.sh").read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash") and "set -euo pipefail" in text
    assert 'exec "$uv_bin" run --quiet --project "$here" linop "$@"' in text
    for forbidden in ("pacman ", "apt-get ", "apt ", "dnf ", "sudo ", "curl ", "wget ", "| sh", "gsettings", "dconf"):
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(("#", "echo")))
        assert forbidden not in code, forbidden


def test_pyproject_entry_point_and_deps():
    import tomllib

    data = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    assert project["name"] == "fai-linop" and project["requires-python"] == ">=3.11"
    assert project["scripts"]["linop"] == "fai_linop.cli:main"
    deps = " ".join(project["dependencies"])
    assert "rich" in deps and "tomlkit" in deps
    assert any(d.startswith("pytest") for d in data["dependency-groups"]["dev"])
    assert (REPO / "uv.lock").exists(), "uv.lock must be committed (D5)"


def test_ci_workflow_runs_lint_and_unit():
    text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "lint:" in text and "unit:" in text
    assert "bash -n setup.sh" in text and "compileall" in text and "uv run pytest" in text
